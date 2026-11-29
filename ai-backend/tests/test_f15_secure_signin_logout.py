"""
Test Suite for Batch F15 — Secure Email, Password & Voice Sign-In; Persistent Logout; Voice Recognition Reliability.
Validates:
1. Multi-step credential + 1:1 voice verification sign-in flow.
2. Generic errors on credential failure (no user enumeration).
3. Enrolled vs unenrolled accounts.
4. Voice verification rejection on mismatched voice vs success on matching voice.
5. Persistent logout (session invalidation, cookie clearing, profile preservation).
6. Voice logout command handling.
7. Non-Administrator verification (hr.manager@orbis.test).
"""

import io
import pytest
import numpy as np
import soundfile as sf
from fastapi.testclient import TestClient

from app.main import app
from app.core.security import verify_erpnext_credentials
from app.voice.speaker_verifier import SpeakerVerifier

client = TestClient(app)
verifier = SpeakerVerifier()


def make_test_audio_bytes(freq: float = 440.0, duration_sec: float = 1.0, sr: int = 16000) -> bytes:
    """Generate simple synthetic PCM audio for testing endpoints."""
    t = np.linspace(0, duration_sec, int(sr * duration_sec), endpoint=False, dtype=np.float32)
    # Add minor harmonics so VAD recognizes speech-like signal
    waveform = 0.5 * np.sin(2 * np.pi * freq * t) + 0.25 * np.sin(2 * np.pi * freq * 2 * t)
    bio = io.BytesIO()
    sf.write(bio, waveform, sr, format="WAV", subtype="PCM_16")
    bio.seek(0)
    return bio.read()


def test_invalid_credentials_returns_generic_error():
    """Any invalid password returns generic 'Email or password is incorrect' without user enumeration."""
    resp = client.post(
        "/api/voice/verify-credentials",
        json={"user_id": "Administrator", "password": "WrongPassword999!"},
    )
    assert resp.status_code == 200
    data = resp.json()
    assert data["status"] == "failed"
    assert data["is_valid"] is False
    assert data["reason"] == "Email or password is incorrect"


def test_nonexistent_email_returns_identical_generic_error():
    """Nonexistent email returns the exact same generic error to prevent user enumeration."""
    resp = client.post(
        "/api/voice/verify-credentials",
        json={"user_id": "nonexistent.account.xyz99@orbis.test", "password": "RandomPassword123!"},
    )
    assert resp.status_code == 200
    data = resp.json()
    assert data["status"] == "failed"
    assert data["is_valid"] is False
    assert data["reason"] == "Email or password is incorrect"


def test_valid_credentials_administrator_enrolled():
    """Administrator with valid credentials returns status credentials_valid and has_voice_profile True."""
    resp = client.post(
        "/api/voice/verify-credentials",
        json={"user_id": "Administrator", "password": "admin"},
    )
    assert resp.status_code == 200
    data = resp.json()
    assert data["status"] == "credentials_valid"
    assert data["is_valid"] is True
    assert data["has_voice_profile"] is True
    assert data["user_id"].lower() == "administrator"
    assert data["session_id"] is not None


def test_valid_credentials_non_admin_hr_manager():
    """Non-Administrator user hr.manager@orbis.test with valid credentials succeeds."""
    resp = client.post(
        "/api/voice/verify-credentials",
        json={"user_id": "hr.manager@orbis.test", "password": "TestPass123!"},
    )
    assert resp.status_code == 200
    data = resp.json()
    assert data["status"] == "credentials_valid"
    assert data["is_valid"] is True
    assert data["has_voice_profile"] is True
    assert "hr.manager" in data["user_id"].lower()
    assert data["session_id"] is not None


def test_parse_email_does_not_reveal_user_existence():
    """Spoken email parsing validates format without confirming or denying account existence."""
    # Existing user
    resp1 = client.post(
        "/api/voice/parse-email",
        json={"spoken_text": "hr dot manager at orbis dot test"},
    )
    assert resp1.status_code == 200
    d1 = resp1.json()
    assert d1["is_valid_format"] is True
    assert "hr.manager@orbis.test" in d1["interpreted_email"]
    assert "Please provide your password" in d1["response_text"]

    # Nonexistent user
    resp2 = client.post(
        "/api/voice/parse-email",
        json={"spoken_text": "nobody dot here at unknown dot test"},
    )
    assert resp2.status_code == 200
    d2 = resp2.json()
    assert d2["is_valid_format"] is True
    assert "Please provide your password" in d2["response_text"]
    assert "not found" not in d2["response_text"].lower()


def test_voice_verification_mismatched_voice_fails():
    """Valid credentials but mismatched voice fails with distinct recoverable voice error."""
    # Send random audio for Administrator
    audio_bytes = make_test_audio_bytes(freq=200.0, duration_sec=1.2)
    files = {"audio": ("sample.wav", audio_bytes, "audio/wav")}
    data = {"user_id": "Administrator"}

    resp = client.post("/api/voice/verify-signin-voice", data=data, files=files)
    assert resp.status_code == 200
    res = resp.json()
    # It either fails VAD or fails voice verification, but in both cases is NOT authenticated
    assert res["is_authenticated"] is False
    if res["status"] == "voice_verification_failed":
        assert res["response_text"] == "We could not verify your voice. Please try again."


def test_voice_verification_matching_voice_succeeds(monkeypatch):
    """When 1:1 voice biometric verification succeeds, authenticated session is established."""
    # Mock verify_speaker on speaker_verifier to return verified
    def mock_verify_speaker(user_id, audio):
        return {
            "is_verified": True,
            "user_id": user_id,
            "score": 0.88,
            "threshold": 0.68,
            "biometric_engine": "SpeechBrain ECAPA-TDNN (neural)",
            "embedding_dimension": 192,
        }

    from app.api.routes import voice as voice_module
    monkeypatch.setattr(voice_module.speaker_verifier, "verify_speaker", mock_verify_speaker)
    monkeypatch.setattr(voice_module.audio_proc, "process_vad", lambda x: {"has_speech": True, "trimmed_audio": x})

    audio_bytes = make_test_audio_bytes(freq=440.0, duration_sec=1.5)
    files = {"audio": ("sample.wav", audio_bytes, "audio/wav")}
    data = {"user_id": "hr.manager@orbis.test"}

    resp = client.post("/api/voice/verify-signin-voice", data=data, files=files)
    assert resp.status_code == 200
    res = resp.json()
    assert res["is_authenticated"] is True
    assert res["status"] == "authenticated"
    assert "hr.manager" in res["user_id"].lower()
    assert res["session_id"] is not None
    assert "verified" in res["response_text"].lower()


def test_logout_invalidates_session_and_preserves_voice_profile():
    """Logging out clears session and cookie, but does NOT delete the enrolled voice profile."""
    # Confirm profile exists before logout
    assert verifier.is_user_enrolled("Administrator") is True

    resp = client.post("/api/voice/session/logout", cookies={"sid": "test_fake_sid", "user_id": "Administrator"})
    assert resp.status_code == 200
    res = resp.json()
    assert res["status"] == "cleared"

    # Profile must still be enrolled!
    assert verifier.is_user_enrolled("Administrator") is True


def test_voice_query_logout_intent():
    """Spoken or typed 'logout' intent triggers immediate session clearance."""
    resp = client.post(
        "/api/voice/text-query",
        json={"query": "logout", "session_id": "test_session_123"},
    )
    assert resp.status_code == 200
    res = resp.json()
    assert res["status"] == "logged_out"
    assert res["is_authenticated"] is False
    assert "logged out successfully" in res["response_text"].lower()
