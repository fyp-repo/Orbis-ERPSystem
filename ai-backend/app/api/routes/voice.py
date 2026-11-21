"""
OrbisERP AI Layer — Voice Pipeline REST Endpoints
=================================================
Provides complete end-to-end processing:
Wake Word -> VAD -> STT -> Speaker Verification -> Intent Routing -> ERPNext API -> TTS.
"""

from fastapi import APIRouter, UploadFile, File, Form, HTTPException, Request, status
from pydantic import BaseModel
from typing import Optional, List
import io
import re

from app.core.config import settings
from app.core.security import (
    verify_erpnext_credentials,
    verify_erpnext_session,
    normalize_spoken_email,
    check_erpnext_user_exists,
    get_user_department_summary,
    resolve_active_user_session,
)
from app.voice.audio_processor import AudioProcessor
from app.voice.stt_engine import STTEngine
from app.voice.speaker_verifier import SpeakerVerifier
from app.voice.intent_router import IntentRouter
from app.voice.tts_engine import TTSEngine
from app.ai.task_reports import build_task_report

router = APIRouter(prefix="/voice", tags=["Voice Pipeline"])

# Singleton instances for CPU efficiency
audio_proc = AudioProcessor(vad_mode=2)
stt_engine = STTEngine(model_size="base.en")
speaker_verifier = SpeakerVerifier()
intent_router = IntentRouter()
tts_engine = TTSEngine()


def _check_for_multiple_enrolled_speakers(audio, vad_result):
    """Return segment match evidence; short or uncertain fragments are not guessed."""
    matches = []
    for segment in vad_result.get("speech_segments", []):
        start, end = int(segment.get("start", 0)), int(segment.get("end", 0))
        chunk = audio[max(0, start):min(len(audio), end)]
        if len(chunk) < 16000:  # Short fragments are not reliable for ECAPA.
            continue
        result = speaker_verifier.identify_speaker(chunk)
        matches.append({
            "user_id": result.get("user_id") or result.get("candidate_user"),
            "identified": bool(result.get("is_identified")),
            "ambiguous": bool(result.get("is_ambiguous")),
            "score": result.get("score", 0.0),
            "duration_seconds": round(len(chunk) / 16000, 2),
        })
    return matches


def _verified_current_session(session_id: Optional[str], request: Request):
    """Accept only the active Frappe cookie/session and reject cross-account tokens."""
    cookie_sid = request.cookies.get("sid")
    supplied_sid = (session_id or "").strip() or None
    cookie_info = verify_erpnext_session(cookie_sid) if cookie_sid else None
    supplied_info = verify_erpnext_session(supplied_sid) if supplied_sid else None

    if cookie_sid and (not cookie_info or not cookie_info.get("is_authenticated")):
        raise HTTPException(status_code=401, detail="Your current ERP session has expired. Please sign in again.")
    if supplied_sid and (not supplied_info or not supplied_info.get("is_authenticated")):
        raise HTTPException(status_code=401, detail="Your ERP session is invalid. Please sign in again.")
    if cookie_info and supplied_info and cookie_info["user"].casefold() != supplied_info["user"].casefold():
        raise HTTPException(status_code=401, detail="The voice session does not match the currently logged-in ERP account.")

    active_sid = cookie_sid.strip() if cookie_info else supplied_sid
    session_info = cookie_info or supplied_info
    if not active_sid or not session_info:
        raise HTTPException(status_code=401, detail="Please sign in to your ERP account before using voice commands.")

    account = check_erpnext_user_exists(session_info["user"])
    if not account.get("exists") or not account.get("is_enabled"):
        raise HTTPException(status_code=401, detail="This ERP account is disabled or unavailable.")
    session_info["user"] = account.get("canonical_user_id") or session_info["user"]
    return active_sid, session_info


def _same_erp_user(first: str, second: str) -> bool:
    def canonical(user):
        info = check_erpnext_user_exists(user)
        return (info.get("canonical_user_id") or user or "").strip().casefold()
    return bool(first and second and canonical(first) == canonical(second))


class TextQueryRequest(BaseModel):
    query: str
    session_id: Optional[str] = None  # Frappe session cookie (sid)


class ParseEmailRequest(BaseModel):
    spoken_text: str


class VerifyCredentialsRequest(BaseModel):
    user_id: str
    password: str


@router.post("/detect-wake-word", summary="Local Wake-Word Detection on Audio Chunk")
async def detect_wake_word(audio: UploadFile = File(...)):
    """
    Analyzes an audio slice from client microphone to spot the wake word 'Orbis'.
    Runs 100% locally via faster-whisper without external network dependencies.
    """
    raw_bytes = await audio.read()
    if not raw_bytes:
        return {"wake_word_detected": False, "transcript": ""}

    try:
        audio_float32, _ = audio_proc.load_audio(raw_bytes)
        stt_result = stt_engine.transcribe(audio_float32)
        has_wake = stt_result["has_wake_word"]
        if has_wake:
            msg = "Hello! I am listening. Please wait while I verify your voice."
            tts = await tts_engine.synthesize(msg)
            return {
                "wake_word_detected": True,
                "status": "wake_detected",
                "transcript": stt_result["text"],
                "clean_query": stt_result["clean_query"],
                "response_text": msg,
                "audio_base64": tts["audio_base64"],
                "audio_format": tts["audio_format"],
            }
        return {
            "wake_word_detected": False,
            "transcript": stt_result["text"],
            "clean_query": stt_result["clean_query"],
        }
    except Exception as e:
        return {"wake_word_detected": False, "error": str(e), "transcript": ""}


@router.get("/wake-acknowledgment", summary="Get Wake-Word Detection Acknowledgment Audio")
async def get_wake_acknowledgment():
    """
    Returns synthesized acknowledgment audio when wake word 'Orbis' is detected.
    Plays: 'Hello! I am listening. Please wait while I verify your voice.'
    """
    msg = "Hello! I am listening. Please wait while I verify your voice."
    try:
        tts = await tts_engine.synthesize(msg)
        return {
            "status": "wake_detected",
            "response_text": msg,
            "audio_base64": tts["audio_base64"],
            "audio_format": tts["audio_format"],
        }
    except Exception as e:
        return {
            "status": "wake_detected",
            "response_text": msg,
            "audio_base64": None,
            "audio_format": "audio/mp3",
            "error": str(e),
        }


@router.post("/authenticate-voice", summary="Automatic Voice Biometric Authentication")
async def authenticate_voice(
    request: Request,
    audio: Optional[UploadFile] = File(None),
    file: Optional[UploadFile] = File(None),
    session_id: Optional[str] = Form(None),
):
    """
    Extracts 192-dim ECAPA-TDNN embedding from voice sample, matches against voice_profiles.db.
    If authenticated: returns full user info, department, roles, authorized modules, and welcomes user.
    If unauthenticated: prompts to enroll and returns enrollment directive.
    """
    upload = audio or file
    if upload is None:
        raise HTTPException(status_code=422, detail="Missing voice sample")

    audio_bytes = await upload.read()
    if not audio_bytes:
        raise HTTPException(status_code=400, detail="Empty audio upload")

    try:
        audio_float32, _ = audio_proc.load_audio(audio_bytes)
    except Exception as e:
        raise HTTPException(status_code=400, detail=f"Audio decoding error: {e}")

    # Silero VAD trim
    vad_res = audio_proc.process_vad(audio_float32)
    if not vad_res["has_speech"] or (vad_res["trimmed_audio"] is not None and len(vad_res["trimmed_audio"]) < 1600):
        no_speech_msg = "No speech detected. Please speak clearly into your microphone."
        tts = await tts_engine.synthesize(no_speech_msg)
        return {
            "status": "no_speech",
            "is_authenticated": False,
            "response_text": no_speech_msg,
            "audio_base64": tts["audio_base64"],
            "audio_format": tts["audio_format"],
            "speaker": {
                "is_identified": False,
                "score": 0.0,
                "threshold": speaker_verifier.threshold,
            },
        }

    trimmed_audio = vad_res["trimmed_audio"] if vad_res["has_speech"] else audio_float32

    # ECAPA-TDNN Identification
    speaker_res = speaker_verifier.identify_speaker(trimmed_audio)
    enrolled_users = speaker_verifier.list_enrolled_users()

    if speaker_res.get("is_ambiguous"):
        ambig_msg = "Multiple speaker profiles closely matched your voice. Additional verification is required. Access denied."
        tts = await tts_engine.synthesize("Voice match is ambiguous. Access to ERPNext is denied.")
        return {
            "status": "ambiguous_speaker",
            "is_authenticated": False,
            "score": speaker_res.get("score", 0.0),
            "threshold": speaker_res.get("threshold", settings.orbis_voice_similarity_threshold),
            "margin": speaker_res.get("margin", 0.0),
            "top_matches": speaker_res.get("top_matches", []),
            "ambiguous_candidates": speaker_res.get("ambiguous_candidates", []),
            "response_text": ambig_msg,
            "audio_base64": tts["audio_base64"],
            "audio_format": tts["audio_format"],
            "speaker": speaker_res,
        }

    if not enrolled_users or not speaker_res.get("is_identified"):
        unauth_msg = "I could not verify your voice. Let's register your account first."
        tts = await tts_engine.synthesize(unauth_msg)
        return {
            "status": "unverified_speaker",
            "is_authenticated": False,
            "score": speaker_res.get("score", 0.0),
            "threshold": speaker_res.get("threshold", settings.orbis_voice_similarity_threshold),
            "response_text": unauth_msg,
            "audio_base64": tts["audio_base64"],
            "audio_format": tts["audio_format"],
            "speaker": speaker_res,
        }

    authenticated_user = speaker_res["user_id"]

    # Verify user exists and is active in ERPNext
    account = check_erpnext_user_exists(authenticated_user)
    if not account.get("exists") or not account.get("is_enabled"):
        message = "Your ERPNext account is disabled or unavailable. Access denied."
        tts = await tts_engine.synthesize(message)
        return {
            "status": "unauthorized_speaker",
            "is_authenticated": False,
            "response_text": message,
            "audio_base64": tts["audio_base64"],
            "audio_format": tts["audio_format"],
        }
    canonical_user = account.get("canonical_user_id") or authenticated_user

    # Multi-speaker contamination check
    speaker_segments = _check_for_multiple_enrolled_speakers(audio_float32, vad_res)
    mixed_speakers = any(
        item.get("ambiguous") or (item.get("identified") and not _same_erp_user(item.get("user_id"), authenticated_user))
        for item in speaker_segments
    )
    if mixed_speakers:
        message = "More than one speaker was detected. Please try again when only your voice is speaking."
        tts = await tts_engine.synthesize(message)
        return {
            "status": "mixed_speaker",
            "is_authenticated": False,
            "response_text": message,
            "speaker_segments": speaker_segments,
            "audio_base64": tts["audio_base64"],
            "audio_format": tts["audio_format"],
        }

    # Resolve or restore authentic Frappe session for this verified user
    cookie_sid = request.cookies.get("sid")
    supplied_sid = (session_id or "").strip() or None
    client_sid = supplied_sid or cookie_sid
    active_sid = resolve_active_user_session(canonical_user, client_sid=client_sid)
    if not active_sid:
        message = "Could not establish an authentic ERPNext session for your voice profile."
        tts = await tts_engine.synthesize(message)
        return {
            "status": "session_unavailable",
            "is_authenticated": False,
            "response_text": message,
            "audio_base64": tts["audio_base64"],
            "audio_format": tts["audio_format"],
        }

    speaker_verifier.update_user_session(canonical_user, active_sid)
    dept_summary = get_user_department_summary(canonical_user, session_id=active_sid)

    welcome_msg = f"Welcome back, {dept_summary['full_name']}! Your voice has been verified for {dept_summary['department']}. How can I help you today?"
    tts = await tts_engine.synthesize(welcome_msg)

    return {
        "status": "authenticated",
        "is_authenticated": True,
        "user_id": canonical_user,
        "username": dept_summary.get("username", canonical_user),
        "employee_id": dept_summary.get("employee_id"),
        "canonical_user_id": dept_summary["canonical_user_id"],
        "full_name": dept_summary["full_name"],
        "department": dept_summary["department"],
        "roles": dept_summary["roles"],
        "authorized_modules": dept_summary["authorized_modules"],
        "available_operations": dept_summary["available_operations"],
        "session_id": active_sid,
        "score": speaker_res["score"],
        "threshold": speaker_res["threshold"],
        "response_text": welcome_msg,
        "audio_base64": tts["audio_base64"],
        "audio_format": tts["audio_format"],
        "speaker": speaker_res,
    }


@router.post("/dictate-email", summary="Voice Email Dictation from Audio Stream")
async def dictate_email(audio: UploadFile = File(...)):
    """
    Processes audio of a user speaking their email address (e.g. 'ayesha dot tahir at gmail dot com').
    Transcribes locally with faster-whisper, normalizes symbols, checks ERPNext account existence,
    and synthesizes a female voice confirmation audio.
    """
    raw_bytes = await audio.read()
    if not raw_bytes:
        raise HTTPException(status_code=400, detail="Empty audio buffer")

    audio_float32, _ = audio_proc.load_audio(raw_bytes)
    stt_res = stt_engine.transcribe(audio_float32)
    raw_spoken = stt_res["text"]

    normalized_email = normalize_spoken_email(raw_spoken)
    is_valid_format = bool(re.match(r"^[^@\s]+@[^@\s]+\.[^@\s]+$", normalized_email))

    user_info = check_erpnext_user_exists(normalized_email) if is_valid_format else {"exists": False, "is_enabled": False, "full_name": None}

    if is_valid_format and user_info["exists"] and user_info["is_enabled"]:
        spoken_msg = f"I understood your email as {normalized_email}. Is this email address correct?"
    elif is_valid_format and user_info["exists"] and not user_info["is_enabled"]:
        spoken_msg = f"The account for {normalized_email} is currently disabled in ERPNext. Please contact your system administrator."
    elif is_valid_format and not user_info["exists"]:
        spoken_msg = f"The email {normalized_email} was not found in ERPNext. Please check the spelling or register first."
    else:
        spoken_msg = f"I heard '{raw_spoken}'. Please clearly dictate your registered email, for example, user dot name at company dot com."

    tts = await tts_engine.synthesize(spoken_msg)
    return {
        "status": "success",
        "raw_transcript": raw_spoken,
        "interpreted_email": normalized_email,
        "is_valid_format": is_valid_format,
        "user_exists": user_info["exists"],
        "is_enabled": user_info["is_enabled"],
        "full_name": user_info.get("full_name"),
        "response_text": spoken_msg,
        "audio_base64": tts["audio_base64"],
        "audio_format": tts["audio_format"],
    }


@router.post("/parse-email", summary="Parse and Validate Spoken Email Text")
async def parse_email_endpoint(req: ParseEmailRequest):
    """
    Parses spoken email dictation text, validates format, checks ERPNext existence,
    and returns female TTS confirmation audio.
    """
    raw_email = normalize_spoken_email(req.spoken_text)
    is_valid_format = bool(re.match(r"^[^@\s]+@[^@\s]+\.[^@\s]+$", raw_email))
    user_info = check_erpnext_user_exists(raw_email) if is_valid_format else {"exists": False, "is_enabled": False, "full_name": None}

    if is_valid_format and user_info["exists"] and user_info["is_enabled"]:
        spoken_msg = f"I understood your email as {raw_email}. Is this email address correct?"
    elif is_valid_format and user_info["exists"] and not user_info["is_enabled"]:
        spoken_msg = f"The account for {raw_email} is currently disabled in ERPNext. Please contact your system administrator."
    elif is_valid_format and not user_info["exists"]:
        spoken_msg = f"The email {raw_email} was not found in ERPNext. Please confirm your registered account."
    else:
        spoken_msg = f"I could not clearly understand the email from '{req.spoken_text}'. Please state your email clearly."

    tts = await tts_engine.synthesize(spoken_msg)
    return {
        "status": "success",
        "interpreted_email": raw_email,
        "is_valid_format": is_valid_format,
        "user_exists": user_info["exists"],
        "is_enabled": user_info["is_enabled"],
        "full_name": user_info.get("full_name"),
        "response_text": spoken_msg,
        "audio_base64": tts["audio_base64"],
        "audio_format": tts["audio_format"],
    }


@router.post("/verify-credentials", summary="Secure Server-Side Credential Verification")
async def verify_credentials_endpoint(req: VerifyCredentialsRequest):
    """
    Verifies user credentials directly against Frappe without storing the password.
    Returns authentic Frappe session ID (sid) for session establishment and voice enrollment.
    """
    auth_check = verify_erpnext_credentials(req.user_id, req.password)
    if not auth_check["is_valid"]:
        error_msg = auth_check.get("reason", "Invalid ERPNext username or password")
        tts = await tts_engine.synthesize(error_msg)
        return {
            "status": "failed",
            "is_valid": False,
            "reason": error_msg,
            "response_text": error_msg,
            "audio_base64": tts["audio_base64"],
            "audio_format": tts["audio_format"],
        }

    target_user_id = auth_check.get("user_id", req.user_id)
    dept_sum = get_user_department_summary(target_user_id)
    if auth_check.get("session_id"):
        speaker_verifier.update_user_session(target_user_id, auth_check["session_id"])

    success_msg = f"Credentials verified for {auth_check['full_name']}. Please record five separate voice samples to complete enrollment."
    tts = await tts_engine.synthesize(success_msg)
    return {
        "status": "success",
        "is_valid": True,
        "user_id": target_user_id,
        "full_name": auth_check["full_name"],
        "department": dept_sum.get("department"),
        "roles": dept_sum.get("roles"),
        "authorized_modules": dept_sum.get("authorized_modules"),
        "available_operations": dept_sum.get("available_operations"),
        "session_id": auth_check.get("session_id"),
        "response_text": success_msg,
        "audio_base64": tts["audio_base64"],
        "audio_format": tts["audio_format"],
    }


@router.post("/enroll", summary="First-Time Voice Enrollment with ERPNext Verification (5 Samples)")
async def enroll_voice(
    user_id: str = Form(...),
    password: Optional[str] = Form(None),
    session_id: Optional[str] = Form(None),
    sample1: UploadFile = File(...),
    sample2: UploadFile = File(...),
    sample3: UploadFile = File(...),
    sample4: UploadFile = File(...),
    sample5: UploadFile = File(...),
):
    """
    Enrolls a speaker voiceprint associated strictly with an existing, enabled ERPNext user.
    Uses SpeechBrain ECAPA-TDNN to extract 192-dimensional embeddings from up to 5 samples.
    Fails closed if ECAPA-TDNN is offline.
    """
    if not speaker_verifier.model_loaded:
        raise HTTPException(
            status_code=500,
            detail=f"Biometric engine offline: {speaker_verifier.model_load_error}",
        )

    # Enrollment must be bound to proof of control of this ERPNext account.
    if password:
        auth_check = verify_erpnext_credentials(user_id, password)
        if not auth_check["is_valid"]:
            raise HTTPException(
                status_code=status.HTTP_401_UNAUTHORIZED,
                detail=auth_check["reason"],
            )
        full_name = auth_check["full_name"]
        target_user_id = auth_check.get("user_id", user_id)
        enrollment_sid = auth_check.get("session_id")
        if not enrollment_sid:
            raise HTTPException(
                status_code=status.HTTP_401_UNAUTHORIZED,
                detail="ERPNext did not issue a valid session. Please sign in again.",
            )
    else:
        user_info = check_erpnext_user_exists(user_id)
        if not user_info["exists"] or not user_info["is_enabled"]:
            raise HTTPException(
                status_code=status.HTTP_401_UNAUTHORIZED,
                detail="User account does not exist or is disabled in ERPNext.",
            )
        full_name = user_info["full_name"]
        target_user_id = user_info.get("canonical_user_id", user_id)
        session_info = verify_erpnext_session(session_id)
        if (
            not session_info["is_authenticated"]
            or session_info["user"].strip().lower() != target_user_id.strip().lower()
        ):
            raise HTTPException(
                status_code=status.HTTP_401_UNAUTHORIZED,
                detail="A valid ERPNext session for this account is required to enroll a voice profile.",
            )
        enrollment_sid = session_id

    # 2. Decode and Validate Audio Samples (up to 5)
    upload_list = [sample1, sample2, sample3, sample4, sample5]

    processed_samples = []
    for i, file_obj in enumerate(upload_list):
        raw_bytes = await file_obj.read()
        if not raw_bytes:
            raise HTTPException(status_code=400, detail=f"Voice sample {i+1} is empty")
        try:
            audio_f32, _ = audio_proc.load_audio(raw_bytes)
        except Exception as e:
            raise HTTPException(status_code=400, detail=f"Sample {i+1} decoding failed: {e}")

        # Quality check
        quality = audio_proc.calculate_quality(audio_f32)
        if not quality["is_valid"]:
            raise HTTPException(
                status_code=400,
                detail=f"Sample {i+1} failed quality check: {quality['reason']}",
            )

        # Silero VAD trim
        vad_res = audio_proc.process_vad(audio_f32)
        trimmed = vad_res["trimmed_audio"] if vad_res["has_speech"] else audio_f32
        processed_samples.append(trimmed)

    # 3. Enroll in SQLite using SpeechBrain ECAPA-TDNN
    try:
        enrollment_result = speaker_verifier.enroll_speaker(target_user_id, processed_samples, session_id=enrollment_sid)
    except Exception as e:
        raise HTTPException(
            status_code=500,
            detail=f"ECAPA-TDNN enrollment failed: {e}",
        )

    welcome_msg = "Your account and voice have been successfully registered. Next time, simply say Orbis and I will recognize you automatically."
    tts = await tts_engine.synthesize(welcome_msg)
    dept_sum = get_user_department_summary(target_user_id)

    return {
        "status": "success",
        "user_id": target_user_id,
        "input_user": user_id,
        "full_name": full_name,
        "department": dept_sum.get("department"),
        "roles": dept_sum.get("roles"),
        "authorized_modules": dept_sum.get("authorized_modules"),
        "available_operations": dept_sum.get("available_operations"),
        "session_id": enrollment_sid,
        "samples_enrolled": len(processed_samples),
        "consistency_score": enrollment_result["consistency_score"],
        "threshold": enrollment_result["similarity_threshold"],
        "embedding_dimension": enrollment_result["embedding_dimension"],
        "biometric_engine": enrollment_result["biometric_engine"],
        "welcome_message": welcome_msg,
        "audio_base64": tts["audio_base64"],
        "audio_format": tts["audio_format"],
    }


@router.get("/session-info", summary="Retrieve Authenticated User Session Info & Department")
async def get_session_info(request: Request, session_id: Optional[str] = None):
    """
    Validates active Frappe session cookie or session_id query param.
    Returns authenticated user information, primary department, assigned roles,
    authorized operations, and whether a persistent voice biometric profile exists.
    """
    try:
        sid, sess_check = _verified_current_session(session_id, request)
    except HTTPException:
        return {"is_authenticated": False, "user_id": "Guest", "department": "Unauthenticated"}

    user_id = sess_check["user"]
    dept_summary = get_user_department_summary(user_id, session_id=sid)
    enrolled_users = [u.lower() for u in speaker_verifier.list_enrolled_users()]
    canonical = dept_summary["canonical_user_id"]
    has_profile = bool(user_id.lower() in enrolled_users or canonical.lower() in enrolled_users)

    return {
        "is_authenticated": True,
        "user_id": user_id,
        "canonical_user_id": canonical,
        "username": canonical,
        "employee_id": dept_summary.get("employee_id"),
        "full_name": dept_summary["full_name"],
        "department": dept_summary["department"],
        "roles": dept_summary["roles"],
        "authorized_modules": dept_summary["authorized_modules"],
        "available_operations": dept_summary["available_operations"],
        "has_voice_profile": has_profile,
        "session_id": sid,
    }


@router.post("/process", summary="Process Audio Stream / Utterance")
async def process_voice(
    request: Request,
    audio: Optional[UploadFile] = File(None),
    file: Optional[UploadFile] = File(None),
    session_id: Optional[str] = Form(None),
    manual_trigger: bool = Form(False),
    wake_word_verified: bool = Form(False),
):
    """
    Executes full Orbis Voice Pipeline:
    1. Audio format decoding & 16kHz resampling
    2. Silero neural Voice Activity Detection (VAD)
    3. faster-whisper STT & Wake-word spotter
    4. SpeechBrain ECAPA-TDNN Speaker Biometric Verification
    5. Intent Parsing & RBAC-enforced ERPNext execution
    6. TTS Response synthesis (text & female audio returned separately)
    """
    upload = audio or file
    if upload is None:
        raise HTTPException(
            status_code=422,
            detail="Missing audio payload. Please provide audio in 'audio' or 'file' form-data field.",
        )

    audio_bytes = await upload.read()
    if not audio_bytes:
        raise HTTPException(status_code=400, detail="Empty audio upload")

    # 1. Decode & Resample to 16kHz float32
    try:
        audio_float32, sr = audio_proc.load_audio(audio_bytes)
    except Exception as e:
        raise HTTPException(status_code=400, detail=f"Audio decoding error: {e}")

    # 2. VAD - Voice Activity Detection
    vad_result = audio_proc.process_vad(audio_float32)
    if not vad_result["has_speech"]:
        tts = await tts_engine.synthesize("No speech detected.")
        return {
            "status": "no_speech",
            "transcript": "",
            "response_text": "No speech detected. Please speak clearly into your microphone.",
            "audio_base64": tts["audio_base64"],
            "audio_format": tts["audio_format"],
        }

    trimmed_audio = vad_result["trimmed_audio"]

    # Verify the registered voice and active ERP login before speech-to-text.
    speaker_result = speaker_verifier.identify_speaker(trimmed_audio)
    enrolled_users = speaker_verifier.list_enrolled_users()

    # If no voice profiles are enrolled yet, guide user to first-time enrollment
    if not enrolled_users:
        spoken = "Welcome to Orbis. No voice profiles are enrolled yet. Please complete first-time enrollment to connect your ERPNext account."
        tts = await tts_engine.synthesize(spoken)
        return {
            "status": "enrollment_required",
            "transcript": "",
            "response_text": spoken,
            "audio_base64": tts["audio_base64"],
            "audio_format": tts["audio_format"],
            "speaker": speaker_result,
        }

    # If multiple close profiles detected
    if speaker_result.get("is_ambiguous"):
        spoken = "Multiple speaker profiles closely matched your voice. Additional verification is required. Access denied."
        tts = await tts_engine.synthesize("Voice match is ambiguous. Access to ERPNext is denied.")
        return {
            "status": "ambiguous_speaker",
            "is_authenticated": False,
            "transcript": "",
            "response_text": spoken,
            "score": speaker_result.get("score", 0.0),
            "threshold": speaker_result.get("threshold", settings.orbis_voice_similarity_threshold),
            "margin": speaker_result.get("margin", 0.0),
            "top_matches": speaker_result.get("top_matches", []),
            "ambiguous_candidates": speaker_result.get("ambiguous_candidates", []),
            "audio_base64": tts["audio_base64"],
            "audio_format": tts["audio_format"],
            "speaker": speaker_result,
        }

    authenticated_user = speaker_result.get("user_id") if speaker_result.get("is_identified") else None

    # An ERPNext session alone cannot substitute for a confident speaker match.
    if not authenticated_user:
        spoken = "I couldn't verify your voice. Please try again."
        tts = await tts_engine.synthesize(spoken)
        return {
            "status": "unverified_speaker",
            "is_authenticated": False,
            "transcript": "",
            "response_text": spoken,
            "audio_base64": tts["audio_base64"],
            "audio_format": tts["audio_format"],
            "speaker": speaker_result,
        }

    # Verify user exists and is active in ERPNext
    account = check_erpnext_user_exists(authenticated_user)
    if not account.get("exists") or not account.get("is_enabled"):
        spoken = "This ERP account is disabled or unavailable."
        tts = await tts_engine.synthesize(spoken)
        return {
            "status": "unauthorized_speaker",
            "is_authenticated": False,
            "transcript": "",
            "response_text": spoken,
            "audio_base64": tts["audio_base64"],
            "audio_format": tts["audio_format"],
        }
    canonical_user = account.get("canonical_user_id") or authenticated_user

    # Resolve authentic Frappe session for this verified employee
    cookie_sid = request.cookies.get("sid")
    supplied_sid = (session_id or "").strip() or None
    client_sid = supplied_sid or cookie_sid
    active_sid = resolve_active_user_session(canonical_user, client_sid=client_sid)
    if not active_sid:
        spoken = "Your ERPNext session could not be established. Please try again."
        tts = await tts_engine.synthesize(spoken)
        return {
            "status": "session_unavailable",
            "is_authenticated": False,
            "transcript": "",
            "response_text": spoken,
            "audio_base64": tts["audio_base64"],
            "audio_format": tts["audio_format"],
        }

    speaker_segments = _check_for_multiple_enrolled_speakers(audio_float32, vad_result)
    mixed_speakers = any(
        item.get("ambiguous") or (item.get("identified") and not _same_erp_user(item.get("user_id"), canonical_user))
        for item in speaker_segments
    )
    if mixed_speakers:
        spoken = "More than one speaker was detected. Please try again when only your voice is speaking."
        tts = await tts_engine.synthesize(spoken)
        return {"status": "mixed_speaker", "is_authenticated": False, "transcript": "",
                "response_text": spoken, "speaker_segments": speaker_segments,
                "audio_base64": tts["audio_base64"], "audio_format": tts["audio_format"]}

    speaker_verifier.update_user_session(canonical_user, active_sid)

    # Only now may command speech be transcribed. Wake-word detection in the
    # browser is only a trigger; the server rechecks speaker and ERP identity.
    stt_result = stt_engine.transcribe(trimmed_audio)
    full_text = stt_result["text"]
    clean_query = stt_result["clean_query"]
    has_wake_word = stt_result["has_wake_word"]
    if not manual_trigger and not wake_word_verified and not has_wake_word:
        return {"status": "wake_word_required", "transcript": "",
                "response_text": "Please say 'Orbis' to activate the assistant.",
                "audio_base64": "", "audio_format": "audio/wav"}
    if not clean_query:
        spoken = "I heard the wake word, but not a request. Please tell me what you need."
        tts = await tts_engine.synthesize(spoken)
        return {"status": "no_command", "transcript": full_text, "response_text": spoken,
                "audio_base64": tts["audio_base64"], "audio_format": tts["audio_format"]}

    dept_sum = get_user_department_summary(canonical_user, session_id=active_sid)

    # 5. Intent Processing & ERPNext REST Execution (Authenticated & RBAC Checked)
    execution_result = intent_router.process_query(clean_query, canonical_user, session_id=active_sid)
    response_text = execution_result["response_text"]
    is_rbac_restricted = execution_result.get("data", {}).get("error") == "RBAC_RESTRICTED"
    exec_status = "permission_denied" if is_rbac_restricted else "success"

    # 6. Text-to-Speech Synthesis
    tts_result = await tts_engine.synthesize(response_text)

    return {
        "status": exec_status,
        "transcript": full_text,
        "clean_query": clean_query,
        "authenticated_user": canonical_user,
        "username": dept_sum.get("username", authenticated_user),
        "employee_id": dept_sum.get("employee_id"),
        "canonical_user_id": dept_sum.get("canonical_user_id"),
        "full_name": dept_sum.get("full_name"),
        "department": dept_sum.get("department"),
        "roles": dept_sum.get("roles"),
        "authorized_modules": dept_sum.get("authorized_modules"),
        "available_operations": dept_sum.get("available_operations"),
        "session_id": active_sid,
        "speaker": speaker_result,
        "speaker_segments": speaker_segments,
        "intent": execution_result["intent"],
        "erp_data": execution_result.get("data"),
        "task_report": build_task_report(user_id=authenticated_user, query=clean_query, execution={**execution_result, "response_text": response_text}),
        "response_text": response_text,
        "audio_base64": tts_result["audio_base64"],
        "audio_format": tts_result["audio_format"],
        "tts_engine": tts_result["engine"],
    }


@router.post("/session/logout", summary="Clear the active user's cached voice session")
async def clear_voice_session(request: Request):
    sid, session_info = _verified_current_session(None, request)
    speaker_verifier.clear_user_session(session_info["user"], sid)
    return {"status": "cleared", "user_id": session_info["user"]}


@router.post("/text-query", summary="Execute Text Query (Portal Input Bar)")
async def execute_text_query(req: TextQueryRequest, request: Request):
    """
    Handles text queries submitted through the portal's bottom input bar.
    Strictly verifies identity via ERPNext session (Frappe sid).
    Never trusts client-supplied user IDs without cryptographic session validation.
    Applies RBAC checks and returns both text and speech audio.
    """
    # Frappe marks the session cookie HttpOnly, so Desk cannot always include
    # it in JSON. Accept the signed cookie from the credentialed CORS request.
    session_id, session_info = _verified_current_session(req.session_id, request)
    authenticated_user = session_info["user"]
    dept_summary = get_user_department_summary(authenticated_user, session_id=session_id)

    execution = intent_router.process_query(req.query, authenticated_user, session_id=session_id)
    response_text = execution["response_text"]
    tts = await tts_engine.synthesize(response_text)

    return {
        "status": "success",
        "query": req.query,
        "user_id": authenticated_user,
        "username": dept_summary.get("username", authenticated_user),
        "employee_id": dept_summary.get("employee_id"),
        "full_name": dept_summary.get("full_name"),
        "department": dept_summary.get("department"),
        "roles": dept_summary.get("roles"),
        "authorized_modules": dept_summary.get("authorized_modules"),
        "available_operations": dept_summary.get("available_operations"),
        "is_authenticated": session_info["is_authenticated"],
        "intent": execution["intent"],
        "data": execution.get("data"),
        "task_report": build_task_report(user_id=authenticated_user, query=req.query, execution={**execution, "response_text": response_text}),
        "response_text": response_text,
        "audio_base64": tts["audio_base64"],
        "audio_format": tts["audio_format"],
        "tts_engine": tts["engine"],
    }


def _require_voice_admin(session_id: Optional[str]) -> str:
    session_info = verify_erpnext_session(session_id)
    if not session_info.get("is_authenticated"):
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="A valid ERPNext session is required.")
    roles = session_info.get("roles") or []
    user = session_info.get("user")
    if user != "Administrator" and "System Manager" not in roles:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="System Manager permission is required.")
    return user


@router.get("/admin/voice-profiles", summary="List voice enrollment metadata (System Manager)")
async def admin_voice_profiles(request: Request):
    actor = _require_voice_admin(request.cookies.get("sid"))
    return {"profiles": speaker_verifier.list_profile_metadata(), "requested_by": actor}


@router.delete("/admin/voice-profiles/{user_id}", summary="De-enroll a voice profile (System Manager)")
async def admin_de_enroll_voice(user_id: str, request: Request):
    actor = _require_voice_admin(request.cookies.get("sid"))
    if not speaker_verifier.de_enroll_profile(user_id, actor):
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="No active voice profile exists for that user.")
    return {"status": "de_enrolled", "user_id": user_id, "message": "Voice biometrics and stored voice session were removed. ERPNext account and business records were preserved."}


@router.get("/admin/voice-profile-audit", summary="Review voice profile audit history (System Manager)")
async def admin_voice_profile_audit(request: Request, limit: int = 100):
    actor = _require_voice_admin(request.cookies.get("sid"))
    return {"audit": speaker_verifier.list_profile_audit(limit), "requested_by": actor}


@router.get("/status", summary="Voice Pipeline Diagnostic Status")
async def voice_status():
    """Returns exact diagnostic status of all functional layers (ECAPA, VAD, STT, TTS, Enrolled, DSPy)."""
    enrolled = speaker_verifier.list_enrolled_users()
    from app.ai.dspy_config import DSPyConfigManager
    return {
        "pipeline_status": "operational",
        "reasoning_engine": "LangGraph workflow + DSPy 3.4.1 reasoning + LangChain structured ERP tools",
        "long_term_memory": "Mem0 per-user explicit preferences (local Qdrant; ERP records and credentials excluded)",
        "speaker_isolation": "Stationary-noise spectral gate + browser noise suppression + conservative ECAPA segment cross-check; best effort",
        "llm_provider_mode": settings.llm_provider,
        "active_llm_provider": DSPyConfigManager.active_provider(),
        "groq_model": settings.groq_model,
        "ollama_model": settings.ollama_model,
        "wake_word": "Orbis",
        "wake_word_engine": "faster-whisper local audio chunk spotter + client phonetic accelerator",
        "vad_engine": audio_proc.vad_engine,
        "vad_endpoint_silence_seconds": settings.vad_endpoint_silence_seconds,
        "stt_engine": "faster-whisper (CPU int8)",
        "biometric_engine": speaker_verifier.biometric_engine,
        "model_loaded": speaker_verifier.model_loaded,
        "model_name": speaker_verifier.model_name,
        "embedding_dimension": speaker_verifier.embedding_dimension,
        "device": speaker_verifier.device,
        "model_load_error": speaker_verifier.model_load_error,
        "similarity_threshold": speaker_verifier.threshold,
        "enrolled_users_count": len(enrolled),
        "enrolled_users": enrolled,
        "tts_engine": f"Edge TTS ({tts_engine.voice}) [cloud-assisted Microsoft Neural]",
    }
