"""
OrbisERP AI Layer — Voice Pipeline REST Endpoints
=================================================
Provides complete end-to-end processing:
Wake Word -> VAD -> STT -> Speaker Verification -> Intent Routing -> ERPNext API -> TTS.
"""

from fastapi import APIRouter, UploadFile, File, Form, HTTPException, Request, Response, status
from fastapi.responses import JSONResponse
from pydantic import BaseModel
from typing import Optional, List, Dict, Any
import io
import json
import logging
import re

logger = logging.getLogger(__name__)

from app.core.config import settings
from app.core.security import (
    verify_erpnext_credentials,
    verify_erpnext_session,
    logout_erpnext_session,
    normalize_spoken_email,
    check_erpnext_user_exists,
    get_user_department_summary,
    resolve_active_user_session,
    issue_biometric_grant,
    verify_and_consume_biometric_grant,
)
from app.voice.audio_processor import AudioProcessor
from app.voice.stt_engine import STTEngine
from app.voice.speaker_verifier import SpeakerVerifier
from app.voice.intent_router import IntentRouter
from app.voice.tts_engine import TTSEngine
from app.ai.task_reports import build_task_report
from app.ai.session_coordinator import session_coordinator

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
    """Accept only verified Frappe sessions and strictly reject cross-account or unauthenticated tokens."""
    cookie_sid = request.cookies.get("sid")
    supplied_sid = (session_id or "").strip() or None
    cookie_info = verify_erpnext_session(cookie_sid) if cookie_sid else None
    supplied_info = verify_erpnext_session(supplied_sid) if supplied_sid else None

    # Cross-account protection: if both are authenticated and point to different ERP users, reject immediately
    if cookie_info and cookie_info.get("is_authenticated") and supplied_info and supplied_info.get("is_authenticated"):
        if cookie_info["user"].casefold() != supplied_info["user"].casefold():
            logger.warning(
                "Session verification failed: cookie user '%s' does not match supplied session user '%s'.",
                cookie_info["user"],
                supplied_info["user"],
            )
            raise HTTPException(
                status_code=401,
                detail="The voice session does not match the currently logged-in ERP account.",
            )

    # Determine active verified session: prefer authenticated cookie, fallback to authenticated supplied_sid
    active_sid = None
    session_info = None

    if cookie_info and cookie_info.get("is_authenticated"):
        active_sid = cookie_sid.strip()
        session_info = cookie_info
    elif supplied_info and supplied_info.get("is_authenticated"):
        active_sid = supplied_sid
        session_info = supplied_info
    else:
        logger.warning(
            "Session verification failed: no valid authenticated ERP session found (cookie_valid=%s, supplied_valid=%s).",
            bool(cookie_info and cookie_info.get("is_authenticated")),
            bool(supplied_info and supplied_info.get("is_authenticated")),
        )
        if cookie_sid or supplied_sid:
            raise HTTPException(
                status_code=401,
                detail="Your ERP session has expired or is invalid. Please sign in again.",
            )
        raise HTTPException(
            status_code=401,
            detail="Please sign in to your ERP account before using voice commands.",
        )

    account = check_erpnext_user_exists(session_info["user"])
    if not account.get("exists") or not account.get("is_enabled"):
        logger.warning("Session verification failed: ERP user '%s' does not exist or is disabled.", session_info["user"])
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
    biometric_token: Optional[str] = None  # Server-signed, single-use biometric grant token
    form_submission: Optional[Dict[str, Any]] = None  # Interactive form submission data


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


class SynthesizePromptRequest(BaseModel):
    prompt: str


@router.post("/synthesize-prompt", summary="Synthesize prompt audio")
async def synthesize_prompt_endpoint(req: SynthesizePromptRequest):
    """
    Synthesizes TTS audio for a brief prompt without logging sensitive inputs.
    """
    prompt = (req.prompt or "").strip()
    if not prompt:
        raise HTTPException(status_code=400, detail="Empty prompt")
    tts = await tts_engine.synthesize(prompt)
    return {
        "status": "success",
        "audio_base64": tts["audio_base64"],
        "audio_format": tts["audio_format"],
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

    auth_display_name = dept_summary.get("full_name") or dept_summary.get("username") or canonical_user
    welcome_msg = f"Your voice has been successfully verified and you are signed in as {auth_display_name}. How can I help you today?"
    tts = await tts_engine.synthesize(welcome_msg)
    grant_token = issue_biometric_grant(canonical_user, active_sid)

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
        "biometric_grant": grant_token,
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
    Transcribes locally with faster-whisper, normalizes symbols, and validates format.
    Does NOT reveal whether an account exists prior to authentication.
    """
    raw_bytes = await audio.read()
    if not raw_bytes:
        raise HTTPException(status_code=400, detail="Empty audio buffer")

    audio_float32, _ = audio_proc.load_audio(raw_bytes)
    
    # Silero VAD check - strictly gate on speech
    vad_res = audio_proc.process_vad(audio_float32)
    if not vad_res["has_speech"] or (vad_res["trimmed_audio"] is not None and len(vad_res["trimmed_audio"]) < 1600):
        return {
            "status": "no_speech",
            "message": "No speech detected",
            "raw_transcript": "",
            "interpreted_email": "",
            "is_valid_format": False,
        }

    trimmed = vad_res["trimmed_audio"] if vad_res["has_speech"] else audio_float32
    # Credential recognition must not inherit the ERP domain prompt: that context can
    # bias silence or unrelated speech toward plausible account-like text.
    stt_res = stt_engine.transcribe(trimmed, credential_mode=True)
    raw_spoken = stt_res["text"].strip()

    normalized_email = normalize_spoken_email(raw_spoken)
    is_valid_format = bool(re.match(r"^[^@\s]+@[^@\s]+\.[^@\s]+$", normalized_email))

    spoken_msg = ""
    tts_audio_base64 = None
    tts_audio_format = "audio/mp3"

    if is_valid_format and normalized_email:
        spoken_msg = f"Email entered as {normalized_email}."
        try:
            tts = await tts_engine.synthesize(spoken_msg)
            tts_audio_base64 = tts["audio_base64"]
            tts_audio_format = tts["audio_format"]
        except Exception:
            pass

    return {
        "status": "success",
        "raw_transcript": raw_spoken,
        "interpreted_email": normalized_email,
        "is_valid_format": is_valid_format,
        "response_text": spoken_msg,
        "audio_base64": tts_audio_base64,
        "audio_format": tts_audio_format,
    }


@router.post("/parse-email", summary="Parse and Validate Spoken Email Text")
async def parse_email_endpoint(req: ParseEmailRequest):
    """
    Parses spoken email dictation text, validates format,
    and returns female TTS confirmation without revealing account existence.
    """
    raw_email = normalize_spoken_email(req.spoken_text)
    is_valid_format = bool(re.match(r"^[^@\s]+@[^@\s]+\.[^@\s]+$", raw_email))

    if is_valid_format:
        spoken_msg = f"I understood your email as {raw_email}. Please provide your password."
    else:
        spoken_msg = f"I could not clearly understand the email from '{req.spoken_text}'. Please state your email clearly."

    tts = await tts_engine.synthesize(spoken_msg)
    return {
        "status": "success",
        "interpreted_email": raw_email,
        "is_valid_format": is_valid_format,
        "response_text": spoken_msg,
        "audio_base64": tts["audio_base64"],
        "audio_format": tts["audio_format"],
    }


PHONETIC_ALPHABET = {
    "alpha": "a", "bravo": "b", "charlie": "c", "delta": "d", "echo": "e",
    "foxtrot": "f", "golf": "g", "hotel": "h", "india": "i", "juliet": "j",
    "kilo": "k", "lima": "l", "mike": "m", "november": "n", "oscar": "o",
    "papa": "p", "quebec": "q", "romeo": "r", "sierra": "s", "tango": "t",
    "uniform": "u", "victor": "v", "whiskey": "w", "x-ray": "x", "yankee": "y", "zulu": "z"
}

DIGIT_WORDS = {
    "zero": "0", "one": "1", "two": "2", "three": "3", "four": "4",
    "five": "5", "six": "6", "seven": "7", "eight": "8", "nine": "9"
}

SYMBOL_WORDS = {
    "dot": ".", "period": ".", "point": ".",
    "at": "@", "at sign": "@", "at the rate": "@", "at the rate of": "@",
    "underscore": "_", "under score": "_",
    "hyphen": "-", "dash": "-", "minus": "-",
    "exclamation": "!", "exclamation mark": "!", "bang": "!",
    "hash": "#", "pound": "#",
    "dollar": "$", "percent": "%", "ampersand": "&", "asterisk": "*", "star": "*",
    "plus": "+", "question mark": "?", "question": "?"
}

def parse_character_sequence(raw_text: str, mode: str = "email", current_value: str = ""):
    cleaned = raw_text.strip().rstrip(".")
    lower_text = cleaned.lower()

    # 1. Natural correction commands
    if re.search(r"\b(repeat that character|repeat character|repeat the character|what was that character|repeat)\b", lower_text):
        last_char = current_value[-1] if current_value else ""
        return {
            "status": "command",
            "command": "repeat",
            "last_char": last_char,
            "response_text": f"The last character was {last_char}." if last_char else "No characters entered yet."
        }
    if re.search(r"\b(correct the email|correct email|clear email|start email again|restart email)\b", lower_text):
        return {
            "status": "command",
            "command": "correct_email",
            "updated_value": "",
            "response_text": "Email cleared. Please say your email address, one character at a time."
        }
    if re.search(r"\b(start the password again|start password again|clear password|correct password|restart password)\b", lower_text):
        return {
            "status": "command",
            "command": "start_password_again",
            "updated_value": "",
            "response_text": "Password cleared. Please say your password, one character at a time."
        }
    if re.search(r"\b(backspace|delete that|delete last character|remove character|undo)\b", lower_text):
        new_val = current_value[:-1] if current_value else ""
        return {
            "status": "command",
            "command": "backspace",
            "updated_value": new_val,
            "response_text": "Removed last character."
        }
    if re.search(r"\b(confirm|confirm email|yes that is right|looks good|that is correct|done)\b", lower_text):
        return {
            "status": "command",
            "command": "confirm",
            "updated_value": current_value,
            "response_text": "Email confirmed."
        }

    # 2. Tokenize and map characters
    working_text = cleaned
    for sym_word, sym in SYMBOL_WORDS.items():
        working_text = re.sub(rf"\b{re.escape(sym_word)}\b", f" {sym} ", working_text, flags=re.IGNORECASE)

    tokens = working_text.split()
    chars = []
    capital_next = False
    for token in tokens:
        low = token.lower()
        if low in ["capital", "uppercase", "upper"]:
            capital_next = True
            continue
        if token in SYMBOL_WORDS.values():
            chars.append(token)
            capital_next = False
        elif low in PHONETIC_ALPHABET:
            ch = PHONETIC_ALPHABET[low]
            chars.append(ch.upper() if capital_next else ch)
            capital_next = False
        elif low in DIGIT_WORDS:
            chars.append(DIGIT_WORDS[low])
            capital_next = False
        elif len(token) == 1:
            ch = token.upper() if capital_next else token
            chars.append(ch)
            capital_next = False
        else:
            # Word token: in character-by-character mode, treat letters of word directly
            for i, ch in enumerate(token):
                if ch.isalnum() or ch in "@._-!#$%&*+?":
                    if i == 0 and capital_next:
                        chars.append(ch.upper())
                    else:
                        chars.append(ch)
            capital_next = False

    recognized_str = "".join(chars)
    if mode == "email":
        recognized_str = recognized_str.lower()
    updated = (current_value or "") + recognized_str

    readback = ""
    if mode == "email" and "@" in updated and "." in updated:
        readback = f"Email entered as {updated}. Please say confirm, or correct the email."

    return {
        "status": "success",
        "command": "append",
        "recognized": recognized_str,
        "updated_value": updated,
        "readback": readback
    }


@router.post("/dictate-credential-character", summary="Sequential Character-by-Character Credential Dictation")
async def dictate_credential_character(
    audio: UploadFile = File(...),
    mode: str = Form("email"),
    current_value: Optional[str] = Form(""),
):
    """
    Listens for spoken characters or correction commands for email or password.
    Never exposes passwords in audio TTS, response logs, or spoken responses.
    """
    raw_bytes = await audio.read()
    if not raw_bytes:
        raise HTTPException(status_code=400, detail="Empty audio buffer")

    audio_float32, _ = audio_proc.load_audio(raw_bytes)
    
    # Silero VAD check - prevent noise hallucination
    vad_res = audio_proc.process_vad(audio_float32)
    if not vad_res["has_speech"] or (vad_res["trimmed_audio"] is not None and len(vad_res["trimmed_audio"]) < 1600):
        return {
            "status": "no_speech",
            "command": "none",
            "recognized": "",
            "updated_value": current_value or "",
            "readback": "",
            "response_text": "",
            "audio_base64": None,
            "audio_format": "audio/mp3",
        }

    trimmed = vad_res["trimmed_audio"] if vad_res["has_speech"] else audio_float32
    stt_res = stt_engine.transcribe(trimmed, credential_mode=True)
    raw_spoken = (stt_res.get("text") or "").strip()

    parsed = parse_character_sequence(raw_spoken, mode=mode, current_value=current_value or "")

    tts_audio_base64 = None
    tts_audio_format = "audio/mp3"

    # Only speak aloud for email confirmation or correction prompts, NEVER for password
    if mode == "email":
        if parsed.get("readback"):
            tts = await tts_engine.synthesize(parsed["readback"])
            tts_audio_base64 = tts["audio_base64"]
        elif parsed.get("command") in ["repeat", "correct_email", "confirm"] and parsed.get("response_text"):
            tts = await tts_engine.synthesize(parsed["response_text"])
            tts_audio_base64 = tts["audio_base64"]
    elif mode == "password":
        # For password, only synthesize generic guidance without repeating the password
        if parsed.get("command") == "start_password_again":
            tts = await tts_engine.synthesize("Password cleared. Please say your password, one character at a time.")
            tts_audio_base64 = tts["audio_base64"]
        elif parsed.get("command") == "backspace":
            tts = await tts_engine.synthesize("Removed last character.")
            tts_audio_base64 = tts["audio_base64"]

    return {
        "status": parsed["status"],
        "command": parsed.get("command"),
        "recognized": parsed.get("recognized", ""),
        "updated_value": parsed.get("updated_value", current_value),
        "readback": parsed.get("readback", "") if mode == "email" else "",
        "response_text": parsed.get("response_text", "") if mode == "email" else "[Password updated securely]",
        "audio_base64": tts_audio_base64,
        "audio_format": tts_audio_format,
    }


@router.post("/dictate-password", summary="Voice Password Dictation")
async def dictate_password(audio: UploadFile = File(...)):
    """
    Transcribes spoken password locally with faster-whisper.
    Does NOT log or speak the password to protect sensitive credentials.
    """
    raw_bytes = await audio.read()
    if not raw_bytes:
        raise HTTPException(status_code=400, detail="Empty audio buffer")

    audio_float32, _ = audio_proc.load_audio(raw_bytes)
    
    # Silero VAD check - strictly gate on speech
    vad_res = audio_proc.process_vad(audio_float32)
    if not vad_res["has_speech"] or (vad_res["trimmed_audio"] is not None and len(vad_res["trimmed_audio"]) < 1600):
        return {
            "status": "no_speech",
            "message": "No speech detected",
            "password": "",
        }

    trimmed = vad_res["trimmed_audio"] if vad_res["has_speech"] else audio_float32
    stt_res = stt_engine.transcribe(trimmed, credential_mode=True)
    pwd_raw = (stt_res.get("text") or "").strip()
    # Strip conversational prefixes if any
    pwd_clean = re.sub(r"^(my password is|password is|it is|it's|the password is)\s*", "", pwd_raw, flags=re.IGNORECASE)
    pwd_clean = pwd_clean.strip("\"'").rstrip(".")
    for sym_word, sym in SYMBOL_WORDS.items():
        pwd_clean = re.sub(rf"\b{re.escape(sym_word)}\b", sym, pwd_clean, flags=re.IGNORECASE)
    pwd_clean = pwd_clean.replace(" ", "")

    return {
        "status": "success",
        "password": pwd_clean,
    }


@router.post("/confirm-credentials-intent", summary="Detect Confirmation or Modification Intent from Audio")
async def confirm_credentials_intent(audio: UploadFile = File(...)):
    """
    Analyzes user response to the credentials confirmation prompt:
    - 'yes', 'sign in', 'confirm', 'theek hai', 'haan', 'sahi hai' -> intent: 'confirm'
    - 'no', 'nahi', 'change', 'modify', 'galat', 'wrong' -> intent: 'change'
    - 'email', 'change email' -> intent: 'email'
    - 'password', 'change password' -> intent: 'password'
    """
    raw_bytes = await audio.read()
    if not raw_bytes:
        raise HTTPException(status_code=400, detail="Empty audio buffer")

    audio_float32, _ = audio_proc.load_audio(raw_bytes)
    vad_res = audio_proc.process_vad(audio_float32)
    if not vad_res["has_speech"] or (vad_res["trimmed_audio"] is not None and len(vad_res["trimmed_audio"]) < 1600):
        return {
            "status": "no_speech",
            "intent": "none",
            "raw_text": "",
        }

    trimmed = vad_res["trimmed_audio"] if vad_res["has_speech"] else audio_float32
    stt_res = stt_engine.transcribe(trimmed)
    raw_spoken = (stt_res.get("text") or "").strip().lower()

    intent = "unknown"
    if re.search(r"\b(change email|email change|email address|email|mail)\b", raw_spoken) and not re.search(r"\b(password|pass)\b", raw_spoken):
        intent = "email"
    elif re.search(r"\b(change password|password change|password|pass)\b", raw_spoken) and not re.search(r"\b(email|mail)\b", raw_spoken):
        intent = "password"
    elif re.search(r"\b(yes|yeah|yep|theek|thik|theek hai|thik hai|fake high|thick hai|haan|han|sign in|signing|confirm|proceed|sahi|sahi hai|ok|okay|sure|correct|done|all good)\b", raw_spoken) and not re.search(r"\b(no|nahi|nah|now he|change|modify|galat|wrong)\b", raw_spoken):
        intent = "confirm"
    elif re.search(r"\b(no|nahi|nah|now he|change|modify|galat|wrong|incorrect|different|alter|na)\b", raw_spoken):
        intent = "change"

    return {
        "status": "success",
        "intent": intent,
        "raw_text": raw_spoken,
    }


@router.post("/verify-credentials", summary="Secure Server-Side Credential Verification")
async def verify_credentials_endpoint(req: VerifyCredentialsRequest):
    """
    Verifies user credentials directly against Frappe without storing or logging the password.
    Returns generic 'Email or password is incorrect' on failure (no user enumeration).
    Identifies whether the account has an enrolled voice profile.
    """
    auth_check = verify_erpnext_credentials(req.user_id, req.password)
    if not auth_check["is_valid"]:
        error_msg = "Email or password is incorrect"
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
    has_voice_profile = speaker_verifier.is_user_enrolled(target_user_id)
    sid = auth_check.get("session_id")
    full_name = auth_check.get("full_name") or target_user_id
    dept_sum = get_user_department_summary(target_user_id)

    if not has_voice_profile:
        msg = "Voice enrollment is required for your account. Please complete voice enrollment."
        tts = await tts_engine.synthesize(msg)
        return {
            "status": "enrollment_required",
            "is_valid": True,
            "has_voice_profile": False,
            "user_id": target_user_id,
            "full_name": full_name,
            "session_id": sid,
            "department": dept_sum.get("department"),
            "roles": dept_sum.get("roles"),
            "authorized_modules": dept_sum.get("authorized_modules"),
            "available_operations": dept_sum.get("available_operations"),
            "reason": msg,
            "response_text": msg,
            "audio_base64": tts["audio_base64"],
            "audio_format": tts["audio_format"],
        }

    msg = "Credentials verified. Please verify your voice to sign in."
    tts = await tts_engine.synthesize(msg)
    return {
        "status": "credentials_valid",
        "is_valid": True,
        "has_voice_profile": True,
        "user_id": target_user_id,
        "full_name": full_name,
        "session_id": sid,
        "department": dept_sum.get("department"),
        "roles": dept_sum.get("roles"),
        "authorized_modules": dept_sum.get("authorized_modules"),
        "available_operations": dept_sum.get("available_operations"),
        "reason": msg,
        "response_text": msg,
        "audio_base64": tts["audio_base64"],
        "audio_format": tts["audio_format"],
    }


@router.post("/verify-signin-voice", summary="1:1 Voice Biometric Sign-In Verification")
async def verify_signin_voice(
    request: Request,
    response: Response,
    user_id: str = Form(...),
    session_id: Optional[str] = Form(None),
    audio: UploadFile = File(...),
):
    """
    Performs strict 1:1 voice biometric verification against the enrolled profile
    of the pre-authenticated user. Only on success is the authenticated session established.
    """
    clean_user = user_id.strip()
    if not clean_user:
        raise HTTPException(status_code=422, detail="Missing user_id for voice verification")

    audio_bytes = await audio.read()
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
                "is_verified": False,
                "score": 0.0,
                "threshold": speaker_verifier.threshold,
            },
        }

    trimmed_audio = vad_res["trimmed_audio"] if vad_res["has_speech"] else audio_float32

    # 1:1 Voice Biometric Verification
    verify_res = speaker_verifier.verify_speaker(clean_user, trimmed_audio)

    if verify_res.get("not_enrolled"):
        not_enrolled_msg = "Voice enrollment is required for your account. Please complete voice enrollment."
        tts = await tts_engine.synthesize(not_enrolled_msg)
        return {
            "status": "enrollment_required",
            "is_authenticated": False,
            "response_text": not_enrolled_msg,
            "audio_base64": tts["audio_base64"],
            "audio_format": tts["audio_format"],
            "speaker": verify_res,
        }

    if not verify_res.get("is_verified"):
        unauth_msg = "We could not verify your voice. Please try again."
        tts = await tts_engine.synthesize(unauth_msg)
        return {
            "status": "voice_verification_failed",
            "is_authenticated": False,
            "score": verify_res.get("score", 0.0),
            "threshold": verify_res.get("threshold", settings.orbis_voice_similarity_threshold),
            "response_text": unauth_msg,
            "audio_base64": tts["audio_base64"],
            "audio_format": tts["audio_format"],
            "speaker": verify_res,
        }

    # Resolve active Frappe session for this verified user
    client_sid = (session_id or "").strip() or request.cookies.get("sid")
    active_sid = resolve_active_user_session(clean_user, client_sid=client_sid)
    if not active_sid:
        fail_msg = "Could not establish an authentic ERPNext session for your voice profile."
        tts = await tts_engine.synthesize(fail_msg)
        return {
            "status": "session_unavailable",
            "is_authenticated": False,
            "response_text": fail_msg,
            "audio_base64": tts["audio_base64"],
            "audio_format": tts["audio_format"],
            "speaker": verify_res,
        }

    speaker_verifier.update_user_session(clean_user, active_sid)
    dept_summary = get_user_department_summary(clean_user, session_id=active_sid)
    auth_display_name = dept_summary.get("full_name") or dept_summary.get("username") or clean_user
    welcome_msg = f"Your voice has been successfully verified and you are signed in as {auth_display_name}. How can I help you today?"
    tts = await tts_engine.synthesize(welcome_msg)
    grant_token = issue_biometric_grant(clean_user, active_sid)

    response.set_cookie(key="sid", value=active_sid, httponly=False, samesite="lax", path="/")
    response.set_cookie(key="user_id", value=clean_user, httponly=False, samesite="lax", path="/")

    return {
        "status": "authenticated",
        "is_authenticated": True,
        "user_id": clean_user,
        "username": dept_summary.get("username", clean_user),
        "employee_id": dept_summary.get("employee_id"),
        "canonical_user_id": dept_summary["canonical_user_id"],
        "full_name": dept_summary["full_name"],
        "department": dept_summary["department"],
        "roles": dept_summary["roles"],
        "authorized_modules": dept_summary["authorized_modules"],
        "available_operations": dept_summary["available_operations"],
        "session_id": active_sid,
        "biometric_grant": grant_token,
        "score": verify_res["score"],
        "threshold": verify_res["threshold"],
        "response_text": welcome_msg,
        "audio_base64": tts["audio_base64"],
        "audio_format": tts["audio_format"],
        "speaker": verify_res,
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

    # Part C Enforcement: Reject mismatched speaker and active ERPNext session
    if client_sid:
        client_info = verify_erpnext_session(client_sid)
        if client_info.get("is_authenticated"):
            client_user = client_info.get("user")
            if client_user and not _same_erp_user(client_user, canonical_user):
                spoken = f"Voice biometric identity ('{canonical_user}') does not match active ERP session ('{client_user}'). Access denied."
                tts = await tts_engine.synthesize("Voice identity does not match current ERP session. Access denied.")
                return {
                    "status": "mismatched_speaker",
                    "is_authenticated": False,
                    "transcript": "",
                    "response_text": spoken,
                    "audio_base64": tts["audio_base64"],
                    "audio_format": tts["audio_format"],
                }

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

    # Fast Deterministic Intent Pre-check for Voice Authentication & Sign-in
    clean_lower = clean_query.lower()
    logout_phrases = (
        "log out", "logout", "sign out", "signout", "log me out", "sign me out", "disconnect"
    )
    if any(p == clean_lower or clean_lower.startswith(p) or f" {p}" in clean_lower for p in logout_phrases):
        if active_sid:
            logout_erpnext_session(active_sid)
        speaker_verifier.clear_user_session(canonical_user, active_sid)
        try:
            from app.ai.conversation_manager import conversation_manager
            session_ctx = conversation_manager.get_or_create_session(active_sid, canonical_user)
            session_ctx.clear_active_draft()
        except Exception:
            pass
        spoken = "You have been logged out successfully."
        tts_result = await tts_engine.synthesize(spoken)
        resp = JSONResponse({
            "status": "logged_out",
            "transcript": full_text,
            "clean_query": clean_query,
            "intent": "logout",
            "is_authenticated": False,
            "response_text": spoken,
            "audio_base64": tts_result["audio_base64"],
            "audio_format": tts_result["audio_format"],
        })
        resp.delete_cookie(key="sid", path="/")
        resp.delete_cookie(key="user_id", path="/")
        return resp

    voice_auth_phrases = (
        "authenticate my voice", "voice login", "sign in with voice", "sign in with my voice",
        "voice sign in", "verify my voice", "voice authentication", "login with voice",
        "login with my voice", "am i signed in", "is my voice verified", "sign me in with voice",
        "sign me in with my voice", "voice verification", "authenticate voice", "voice sign-in",
        "voice log in", "voice verify"
    )
    if any(p in clean_lower for p in voice_auth_phrases):
        auth_name = dept_sum.get("full_name") or dept_sum.get("username") or canonical_user
        spoken = f"Your voice has been successfully verified and you are signed in as {auth_name}. How can I help you today?"
        tts_result = await tts_engine.synthesize(spoken)
        return {
            "status": "success",
            "transcript": full_text,
            "clean_query": clean_query,
            "authenticated_user": canonical_user,
            "username": dept_sum.get("username", authenticated_user),
            "employee_id": dept_sum.get("employee_id"),
            "canonical_user_id": dept_sum.get("canonical_user_id"),
            "full_name": auth_name,
            "department": dept_sum.get("department"),
            "roles": dept_sum.get("roles"),
            "authorized_modules": dept_sum.get("authorized_modules"),
            "available_operations": dept_sum.get("available_operations"),
            "session_id": active_sid,
            "biometric_grant": issue_biometric_grant(canonical_user, active_sid),
            "speaker": speaker_result,
            "speaker_segments": speaker_segments,
            "intent": "voice_authentication_verified",
            "response_text": spoken,
            "audio_base64": tts_result["audio_base64"],
            "audio_format": tts_result["audio_format"],
            "tts_engine": tts_result["engine"],
            "is_authenticated": True,
        }

    # 5. Intent Processing & ERPNext REST Execution (Authenticated & RBAC Checked)
    coord_token = session_coordinator.try_acquire(active_sid, canonical_user)
    if not coord_token:
        return JSONResponse(
            status_code=status.HTTP_409_CONFLICT,
            content={
                "status": "busy",
                "response_text": "Your previous command is still being processed. Please wait for it to complete.",
                "is_authenticated": True,
                "user_id": canonical_user,
                "transcript": full_text,
                "clean_query": clean_query,
                "audio_base64": "",
                "audio_format": "audio/wav",
            },
        )

    execution_result = await session_coordinator.run_in_threadpool_acquired(
        active_sid,
        canonical_user,
        coord_token,
        intent_router.process_query,
        clean_query,
        canonical_user,
        session_id=active_sid,
    )
    # Defensively normalize execution_result to guard against None, malformed outputs, or exceptions
    exec_dict = execution_result if isinstance(execution_result, dict) else {}
    exec_data = exec_dict.get("data")
    if not isinstance(exec_data, dict):
        exec_data = {}
    is_rbac_restricted = exec_data.get("error") == "RBAC_RESTRICTED"
    exec_status = "permission_denied" if is_rbac_restricted else (exec_dict.get("status") or "success")
    response_text = exec_dict.get("response_text") or "I could not complete your request at this time."
    intent_val = exec_dict.get("intent") or "unknown"

    # 6. Text-to-Speech Synthesis
    if intent_val == "stop_speaking":
        tts_result = {"audio_base64": "", "audio_format": "audio/wav", "engine": "none"}
    else:
        tts_result = await tts_engine.synthesize(response_text)

    task_exec = dict(exec_dict)
    task_exec["response_text"] = response_text
    task_exec["intent"] = intent_val
    task_exec["data"] = exec_dict.get("data")
    task_report = build_task_report(user_id=authenticated_user, query=clean_query, execution=task_exec)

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
        "biometric_grant": issue_biometric_grant(canonical_user, active_sid),
        "speaker": speaker_result,
        "speaker_segments": speaker_segments,
        "intent": intent_val,
        "erp_data": exec_dict.get("data"),
        "confirmation_required": bool(exec_dict.get("confirmation_required", False)),
        "pending_operation": exec_dict.get("pending_operation"),
        "form_required": bool(exec_dict.get("form_required", False)),
        "form_data": exec_dict.get("form_data"),
        "selection_required": bool(exec_dict.get("selection_required", False)),
        "selection_data": exec_dict.get("selection_data"),
        "task_report": task_report,
        "response_text": response_text,
        "audio_base64": tts_result["audio_base64"],
        "audio_format": tts_result["audio_format"],
        "tts_engine": tts_result["engine"],
    }


@router.post("/session/logout", summary="Clear the active user's cached voice session")
async def clear_voice_session(request: Request, response: Response):
    user_id = None
    sid = None
    try:
        sid, session_info = _verified_current_session(None, request)
        user_id = session_info.get("user")
    except Exception:
        sid = request.cookies.get("sid")
        user_id = request.cookies.get("user_id")

    if sid:
        logout_erpnext_session(sid)
    if user_id:
        speaker_verifier.clear_user_session(user_id, sid)
    if sid:
        try:
            from app.ai.conversation_manager import conversation_manager
            session_ctx = conversation_manager.get_or_create_session(sid, user_id or "Guest")
            session_ctx.clear_active_draft()
        except Exception:
            pass

    response.delete_cookie(key="sid", path="/")
    response.delete_cookie(key="user_id", path="/")
    return {"status": "cleared", "user_id": user_id or "Guest", "message": "Successfully logged out"}


@router.post("/text-query", summary="Execute Text Query (Portal Input Bar)")
async def execute_text_query(req: TextQueryRequest, request: Request):
    """
    Handles text queries submitted through the portal's bottom input bar.
    Strictly verifies identity via ERPNext session (Frappe sid).
    Never trusts client-supplied user IDs without cryptographic session validation.
    Applies RBAC checks and returns both text and speech audio.
    """
    # Check for direct logout command from text query before session assertion if unauthenticated or authenticated
    query_lower = (req.query or "").strip().lower()
    logout_phrases = ("log out", "logout", "sign out", "signout", "log me out", "sign me out", "disconnect")
    if any(p == query_lower or query_lower.startswith(p) or f" {p}" in query_lower for p in logout_phrases):
        sid = None
        user = "Guest"
        try:
            sid, session_info = _verified_current_session(req.session_id, request)
            user = session_info.get("user", "Guest")
        except Exception:
            sid = req.session_id or request.cookies.get("sid")

        if sid:
            logout_erpnext_session(sid)
        if user and user != "Guest":
            speaker_verifier.clear_user_session(user, sid)
        if sid:
            try:
                from app.ai.conversation_manager import conversation_manager
                session_ctx = conversation_manager.get_or_create_session(sid, user)
                session_ctx.clear_active_draft()
            except Exception:
                pass

        spoken = "You have been logged out successfully."
        tts_result = await tts_engine.synthesize(spoken)
        resp = JSONResponse({
            "status": "logged_out",
            "is_authenticated": False,
            "response_text": spoken,
            "audio_base64": tts_result["audio_base64"],
            "audio_format": tts_result["audio_format"],
        })
        resp.delete_cookie(key="sid", path="/")
        resp.delete_cookie(key="user_id", path="/")
        return resp

    # Frappe marks the session cookie HttpOnly, so Desk cannot always include
    # it in JSON. Accept the signed cookie from the credentialed CORS request.
    session_id, session_info = _verified_current_session(req.session_id, request)
    authenticated_user = session_info["user"]

    # Biometric Authorization: If client supplied a biometric token, verify and consume it
    raw_bio = (req.biometric_token or "").strip()
    if raw_bio and raw_bio.lower() not in ("null", "undefined", "none"):
        try:
            verify_and_consume_biometric_grant(
                raw_bio,
                expected_user=authenticated_user,
                expected_session_id=session_id,
            )
        except (ValueError, RuntimeError) as e:
            from app.ai.conversation_manager import conversation_manager
            session_ctx = conversation_manager.get_or_create_session(session_id, authenticated_user)
            if session_ctx.get_active_draft():
                logger.warning(
                    "Bypassing consumed/stale biometric token error for '%s' during active CRUD draft: %s",
                    authenticated_user,
                    e,
                )
            else:
                raise HTTPException(
                    status_code=status.HTTP_403_FORBIDDEN,
                    detail=f"Biometric authorization failed: {e}",
                )

    dept_summary = get_user_department_summary(authenticated_user, session_id=session_id)

    coord_token = session_coordinator.try_acquire(session_id, authenticated_user)
    if not coord_token:
        return JSONResponse(
            status_code=status.HTTP_409_CONFLICT,
            content={
                "status": "busy",
                "response_text": "Your previous command is still being processed. Please wait for it to complete.",
                "is_authenticated": True,
                "user_id": authenticated_user,
                "query": req.query,
                "audio_base64": "",
                "audio_format": "audio/wav",
            },
        )

    effective_query = json.dumps(req.form_submission) if req.form_submission else req.query
    execution = await session_coordinator.run_in_threadpool_acquired(
        session_id,
        authenticated_user,
        coord_token,
        intent_router.process_query,
        effective_query,
        authenticated_user,
        session_id=session_id,
    )
    # Defensively normalize execution to guard against None, malformed outputs, or exceptions
    exec_dict = execution if isinstance(execution, dict) else {}
    exec_data = exec_dict.get("data")
    if not isinstance(exec_data, dict):
        exec_data = {}
    is_rbac_restricted = exec_data.get("error") == "RBAC_RESTRICTED"
    exec_status = "permission_denied" if is_rbac_restricted else (exec_dict.get("status") or "success")
    response_text = exec_dict.get("response_text") or "I could not complete your request at this time."
    intent_val = exec_dict.get("intent") or "unknown"

    if intent_val == "stop_speaking":
        tts = {"audio_base64": "", "audio_format": "audio/wav", "engine": "none"}
    else:
        tts = await tts_engine.synthesize(response_text)

    task_exec = dict(exec_dict)
    task_exec["response_text"] = response_text
    task_exec["intent"] = intent_val
    task_exec["data"] = exec_dict.get("data")
    task_report = build_task_report(user_id=authenticated_user, query=req.query, execution=task_exec)

    from app.ai.conversation_manager import conversation_manager
    session_ctx = conversation_manager.get_or_create_session(session_id, authenticated_user)
    current_active_draft = session_ctx.get_active_draft()

    return {
        "status": exec_status,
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
        "intent": intent_val,
        "data": exec_dict.get("data"),
        "confirmation_required": bool(exec_dict.get("confirmation_required", False)),
        "pending_operation": exec_dict.get("pending_operation"),
        "form_required": bool(exec_dict.get("form_required", False)),
        "form_data": exec_dict.get("form_data"),
        "active_draft": current_active_draft,
        "selection_required": bool(exec_dict.get("selection_required", False)),
        "selection_data": exec_dict.get("selection_data"),
        "task_report": task_report,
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
