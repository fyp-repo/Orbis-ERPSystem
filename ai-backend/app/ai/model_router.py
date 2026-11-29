"""
OrbisERP Model Router Module
============================
Routes DSPy inference requests through OpenRouter, Groq, and Ollama backends.
Enforces:
1. Strict model priority:
   - 1. OpenRouter Primary: moonshotai/kimi-k2.6:free
   - 2. OpenRouter Fallback: meta-llama/llama-3.3-70b-instruct:free
   - 3. OpenRouter Tertiary: google/gemma-3-27b-it:free (optional)
   - 4. Groq Primary: llama-3.3-70b-versatile
   - 5. Groq Secondary: llama-3.1-8b-instant
   - 6. Local Ollama: llama3.2:1b
   - 7. Deterministic safe fallback
2. Strictly no Qwen, no GPT-OSS, no unapproved or paid models.
3. In 'auto' mode: attempts OpenRouter -> Groq -> Ollama.
4. Per-model circuit breaker to avoid repeated timeouts on failing models.
5. Standalone connectivity testing independent of DSPy JSON parsing.
6. Safe runtime logging without exposing API keys or secrets.
"""

import time
import urllib.request
import urllib.error
import json
import logging
from typing import Any, Callable, Dict, Optional, Tuple
import dspy
from app.core.config import settings
from app.ai.dspy_config import (
    DSPyConfigManager,
    APPROVED_OPENROUTER_MODELS,
    APPROVED_GROQ_MODELS,
    APPROVED_OLLAMA_MODELS,
)

logger = logging.getLogger("orbis.ai.model_router")


def _cleanup_lm_history(lm: Optional[dspy.LM], keep_last: int = 5):
    """Prunes DSPy LM internal history to prevent memory growth and inspection bloat."""
    if lm is not None and hasattr(lm, "history") and isinstance(lm.history, list):
        if len(lm.history) > keep_last:
            lm.history = lm.history[-keep_last:]


def check_prediction_truncated(prediction: Any) -> bool:
    """Detects if prediction fields exhibit signs of structural truncation (e.g. unclosed JSON or finish_reason=length)."""
    if prediction is None:
        return False
    # Check finish_reason on underlying response if present
    resp = getattr(prediction, "_response", None) or getattr(prediction, "response", None)
    if isinstance(resp, dict):
        choices = resp.get("choices")
        if isinstance(choices, list) and choices:
            if choices[0].get("finish_reason") == "length":
                return True
    elif hasattr(resp, "choices"):
        try:
            if resp.choices and getattr(resp.choices[0], "finish_reason", None) == "length":
                return True
        except Exception:
            pass

    for attr in ("data_json", "filters_json", "fields_json", "arguments_json"):
        val = getattr(prediction, attr, None)
        if isinstance(val, str) and val.strip():
            val_strip = val.strip()
            if (val_strip.startswith("{") and not val_strip.endswith("}")) or (
                val_strip.startswith("[") and not val_strip.endswith("]")
            ):
                return True
            quote_count = val_strip.count('"') - val_strip.count(r'\"')
            if quote_count % 2 != 0:
                return True
    return False


class ReasoningServiceUnavailableError(Exception):
    """Raised when all configured LLM reasoning providers fail."""
    pass


def log_ai_runtime_configuration():
    """Safely logs active AI model hierarchy and provider status without exposing secrets."""
    has_or_key = bool(settings.openrouter_api_key and len(settings.openrouter_api_key.strip()) > 5)
    has_groq_key = bool(settings.groq_api_key and len(settings.groq_api_key.strip()) > 5)
    logger.info(
        "[AI Runtime Configuration] Mode: '%s' | "
        "OpenRouter: [Primary='%s', Fallback='%s', Key=%s] | "
        "Groq: [Primary='%s', Secondary='%s', Key=%s] | "
        "Ollama: [Model='%s']",
        settings.llm_provider,
        settings.openrouter_model,
        settings.openrouter_fallback_model,
        "CONFIGURED" if has_or_key else "NOT CONFIGURED",
        settings.groq_model,
        settings.groq_secondary_model,
        "CONFIGURED" if has_groq_key else "NOT CONFIGURED",
        settings.ollama_model,
    )


def test_openrouter_connectivity(model_name: Optional[str] = None) -> Dict[str, Any]:
    """
    Tests OpenRouter API connectivity and model accessibility independently of DSPy JSON parsing.
    Distinguishes:
    - 401/403: Authentication Failure
    - 404: Model Not Found or Inaccessible for account
    - 429: Rate Limit Exceeded
    - Network / Connection Error
    NEVER logs or exposes API keys or secrets.
    """
    if not settings.openrouter_api_key:
        return {
            "status": "unconfigured",
            "accessible": False,
            "error_type": "MISSING_API_KEY",
            "message": "OPENROUTER_API_KEY is not configured.",
        }

    target_model = model_name or settings.openrouter_model
    url = f"{settings.openrouter_base_url.rstrip('/')}/models"
    headers = {
        "Authorization": f"Bearer {settings.openrouter_api_key}",
        "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) OrbisERP/1.0",
    }

    try:
        req = urllib.request.Request(url, headers=headers)
        with urllib.request.urlopen(req, timeout=5) as resp:
            data = json.loads(resp.read().decode("utf-8"))
            available_models = [m.get("id") for m in data.get("data", [])]
            is_model_present = target_model in available_models
            return {
                "status": "connected",
                "accessible": is_model_present,
                "target_model": target_model,
                "model_available_for_account": is_model_present,
                "error_type": None if is_model_present else "MODEL_NOT_FOUND",
                "message": (
                    f"OpenRouter API reachable. Model '{target_model}' is available."
                    if is_model_present
                    else f"OpenRouter API reachable, but '{target_model}' is not accessible on this account."
                ),
            }
    except urllib.error.HTTPError as e:
        status_code = e.code
        err_type = "HTTP_ERROR"
        if status_code in (401, 403):
            err_type = "AUTHENTICATION_FAILED"
        elif status_code == 404:
            err_type = "MODEL_NOT_FOUND"
        elif status_code == 429:
            err_type = "RATE_LIMITED"
        logger.warning(
            "[test_openrouter_connectivity] OpenRouter HTTP error %d (%s) for model '%s'",
            status_code,
            err_type,
            target_model,
        )
        return {
            "status": "error",
            "accessible": False,
            "http_status": status_code,
            "error_type": err_type,
            "message": f"OpenRouter HTTP {status_code} ({err_type}).",
        }
    except Exception as e:
        logger.warning(
            "[test_openrouter_connectivity] OpenRouter network failure for model '%s': %s",
            target_model,
            e,
        )
        return {
            "status": "error",
            "accessible": False,
            "error_type": "NETWORK_FAILURE",
            "message": f"Network error contacting OpenRouter API: {e}",
        }


def test_groq_connectivity(model_name: Optional[str] = None) -> Dict[str, Any]:
    """
    Tests Groq API connectivity and model accessibility independently of DSPy JSON parsing.
    Distinguishes:
    - 401/403: Authentication or Permission Failure
    - 404: Model Not Found or Inaccessible for account
    - 429: Rate Limit Exceeded
    - Network / Connection Error
    NEVER logs or exposes API keys or secrets.
    """
    if not settings.groq_api_key:
        return {
            "status": "unconfigured",
            "accessible": False,
            "error_type": "MISSING_API_KEY",
            "message": "GROQ_API_KEY is not configured.",
        }

    target_model = model_name or settings.groq_model
    url = "https://api.groq.com/openai/v1/models"
    headers = {
        "Authorization": f"Bearer {settings.groq_api_key}",
        "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) OrbisERP/1.0",
    }

    try:
        req = urllib.request.Request(url, headers=headers)
        with urllib.request.urlopen(req, timeout=5) as resp:
            data = json.loads(resp.read().decode("utf-8"))
            available_models = [m.get("id") for m in data.get("data", [])]
            is_model_present = target_model in available_models
            return {
                "status": "connected",
                "accessible": is_model_present,
                "target_model": target_model,
                "model_available_for_account": is_model_present,
                "error_type": None if is_model_present else "MODEL_NOT_FOUND",
                "message": (
                    f"Groq API reachable. Model '{target_model}' is available."
                    if is_model_present
                    else f"Groq API reachable, but '{target_model}' is not accessible on this account."
                ),
            }
    except urllib.error.HTTPError as e:
        status_code = e.code
        err_type = "HTTP_ERROR"
        if status_code in (401, 403):
            err_type = "AUTHENTICATION_FAILED"
        elif status_code == 404:
            err_type = "MODEL_NOT_FOUND"
        elif status_code == 429:
            err_type = "RATE_LIMITED"
        logger.warning(
            "[test_groq_connectivity] Groq HTTP error %d (%s) for model '%s'",
            status_code,
            err_type,
            target_model,
        )
        return {
            "status": "error",
            "accessible": False,
            "http_status": status_code,
            "error_type": err_type,
            "message": f"Groq HTTP {status_code} ({err_type}).",
        }
    except Exception as e:
        logger.warning(
            "[test_groq_connectivity] Groq network failure for model '%s': %s",
            target_model,
            e,
        )
        return {
            "status": "error",
            "accessible": False,
            "error_type": "NETWORK_FAILURE",
            "message": f"Network error contacting Groq API: {e}",
        }


class ModelRouter:
    """Dispatches DSPy module executions with intelligent provider fallback and circuit breaker."""

    def __init__(self):
        self.provider_mode = (settings.llm_provider or "auto").lower()
        self._openrouter_primary_failed_until: float = 0.0
        self._openrouter_fallback_failed_until: float = 0.0
        self._openrouter_tertiary_failed_until: float = 0.0
        self._groq_primary_failed_until: float = 0.0
        self._groq_secondary_failed_until: float = 0.0
        self._ollama_failed_until: float = 0.0

    def reset_circuit_breakers(self):
        """Resets all provider circuit breakers to allow immediate retry."""
        self._openrouter_primary_failed_until = 0.0
        self._openrouter_fallback_failed_until = 0.0
        self._openrouter_tertiary_failed_until = 0.0
        self._groq_primary_failed_until = 0.0
        self._groq_secondary_failed_until = 0.0
        self._ollama_failed_until = 0.0

    def execute_with_fallback(self, func: Callable[..., Any], *args, **kwargs) -> Tuple[Any, str]:
        """
        Executes a DSPy function or module call using the required fallback order:
        1. OpenRouter Primary: moonshotai/kimi-k2.6:free
        2. OpenRouter Fallback: meta-llama/llama-3.3-70b-instruct:free
        3. OpenRouter Tertiary: google/gemma-3-27b-it:free (optional)
        4. Groq Primary: llama-3.3-70b-versatile
        5. Groq Secondary: llama-3.1-8b-instant
        6. Local Ollama: llama3.2:1b
        7. Safe deterministic fallback (raises ReasoningServiceUnavailableError)
        Returns: (result, provider_name_used)
        """
        mode = self.provider_mode
        now = time.time()

        # Mode: OpenRouter explicit
        if mode == "openrouter":
            # Attempt OpenRouter Primary
            if now > self._openrouter_primary_failed_until:
                or_lm = DSPyConfigManager.get_openrouter_primary_lm()
                if or_lm:
                    try:
                        with dspy.context(lm=or_lm):
                            result = func(*args, **kwargs)
                            return result, f"openrouter/{settings.openrouter_model}"
                    except Exception as e:
                        self._openrouter_primary_failed_until = now + 60.0
                        logger.warning(
                            "[ModelRouter] OpenRouter primary '%s' failed: %s. Attempting fallback.",
                            settings.openrouter_model,
                            e,
                        )

            # Attempt OpenRouter Fallback
            if now > self._openrouter_fallback_failed_until:
                or_fb_lm = DSPyConfigManager.get_openrouter_fallback_lm()
                if or_fb_lm:
                    try:
                        with dspy.context(lm=or_fb_lm):
                            result = func(*args, **kwargs)
                            return result, f"openrouter/{settings.openrouter_fallback_model}"
                    except Exception as e:
                        self._openrouter_fallback_failed_until = now + 60.0
                        logger.warning(
                            "[ModelRouter] OpenRouter fallback '%s' failed: %s. Attempting tertiary.",
                            settings.openrouter_fallback_model,
                            e,
                        )

            # Attempt OpenRouter Tertiary
            if now > self._openrouter_tertiary_failed_until and settings.openrouter_tertiary_model:
                or_tert_lm = DSPyConfigManager.get_openrouter_tertiary_lm()
                if or_tert_lm:
                    try:
                        with dspy.context(lm=or_tert_lm):
                            result = func(*args, **kwargs)
                            return result, f"openrouter/{settings.openrouter_tertiary_model}"
                    except Exception as e:
                        self._openrouter_tertiary_failed_until = now + 60.0
                        logger.error(
                            "[ModelRouter] OpenRouter tertiary '%s' failed: %s.",
                            settings.openrouter_tertiary_model,
                            e,
                        )

            raise ReasoningServiceUnavailableError("OpenRouter models failed.")

        # Mode: Groq explicit
        elif mode == "groq":
            if now > self._groq_primary_failed_until:
                primary_lm = DSPyConfigManager.get_groq_primary_lm()
                if primary_lm:
                    try:
                        with dspy.context(lm=primary_lm):
                            result = func(*args, **kwargs)
                            return result, f"groq/{settings.groq_model}"
                    except Exception as e:
                        self._groq_primary_failed_until = now + 60.0
                        logger.warning(
                            "[ModelRouter] Primary Groq model '%s' failed: %s. Attempting secondary Groq model.",
                            settings.groq_model,
                            e,
                        )

            if now > self._groq_secondary_failed_until:
                secondary_lm = DSPyConfigManager.get_groq_secondary_lm()
                if secondary_lm:
                    try:
                        with dspy.context(lm=secondary_lm):
                            result = func(*args, **kwargs)
                            return result, f"groq/{settings.groq_secondary_model}"
                    except Exception as e:
                        self._groq_secondary_failed_until = now + 60.0
                        logger.error(
                            "[ModelRouter] Secondary Groq model '%s' failed: %s.",
                            settings.groq_secondary_model,
                            e,
                        )

            raise ReasoningServiceUnavailableError(
                f"Groq reasoning failed for both primary ({settings.groq_model}) and "
                f"secondary ({settings.groq_secondary_model}) models."
            )

        # Mode: Ollama explicit
        elif mode == "ollama":
            ollama_lm = DSPyConfigManager.get_ollama_lm()
            if not ollama_lm:
                raise ReasoningServiceUnavailableError(
                    "Ollama is configured as provider, but could not be initialized."
                )
            with dspy.context(lm=ollama_lm):
                try:
                    result = func(*args, **kwargs)
                    return result, f"ollama/{settings.ollama_model}"
                except Exception as e:
                    logger.error(f"[ModelRouter] Ollama local inference failed: {e}")
                    raise ReasoningServiceUnavailableError(f"Ollama local reasoning failed: {e}")

        # Mode: Auto (OpenRouter -> Groq -> Ollama)
        else:
            # 1. OpenRouter Primary
            if now > self._openrouter_primary_failed_until and settings.openrouter_api_key:
                or_primary = DSPyConfigManager.get_openrouter_primary_lm()
                if or_primary:
                    try:
                        with dspy.context(lm=or_primary):
                            result = func(*args, **kwargs)
                            _cleanup_lm_history(or_primary)
                            return result, f"openrouter/{settings.openrouter_model}"
                    except Exception as or_err:
                        self._openrouter_primary_failed_until = now + 60.0
                        logger.warning(
                            "[ModelRouter] OpenRouter primary '%s' unavailable (%s). Attempting OpenRouter fallback '%s'.",
                            settings.openrouter_model,
                            or_err,
                            settings.openrouter_fallback_model,
                        )

            # 2. OpenRouter Fallback
            if now > self._openrouter_fallback_failed_until and settings.openrouter_api_key:
                or_fallback = DSPyConfigManager.get_openrouter_fallback_lm()
                if or_fallback:
                    try:
                        with dspy.context(lm=or_fallback):
                            result = func(*args, **kwargs)
                            return result, f"openrouter/{settings.openrouter_fallback_model}"
                    except Exception as or_fb_err:
                        self._openrouter_fallback_failed_until = now + 60.0
                        logger.warning(
                            "[ModelRouter] OpenRouter fallback '%s' unavailable (%s). Attempting OpenRouter tertiary / Groq.",
                            settings.openrouter_fallback_model,
                            or_fb_err,
                        )

            # 3. OpenRouter Tertiary (optional)
            if now > self._openrouter_tertiary_failed_until and settings.openrouter_api_key and settings.openrouter_tertiary_model:
                or_tert = DSPyConfigManager.get_openrouter_tertiary_lm()
                if or_tert:
                    try:
                        with dspy.context(lm=or_tert):
                            result = func(*args, **kwargs)
                            return result, f"openrouter/{settings.openrouter_tertiary_model}"
                    except Exception as or_tert_err:
                        self._openrouter_tertiary_failed_until = now + 60.0
                        logger.warning(
                            "[ModelRouter] OpenRouter tertiary '%s' unavailable (%s). Attempting Groq primary.",
                            settings.openrouter_tertiary_model,
                            or_tert_err,
                        )

            # 4. Groq Primary
            if now > self._groq_primary_failed_until and settings.groq_api_key:
                primary_lm = DSPyConfigManager.get_groq_primary_lm()
                if primary_lm:
                    try:
                        with dspy.context(lm=primary_lm):
                            result = func(*args, **kwargs)
                            return result, f"groq/{settings.groq_model}"
                    except Exception as groq_err:
                        self._groq_primary_failed_until = now + 60.0
                        logger.warning(
                            "[ModelRouter] Primary Groq model '%s' unavailable (%s). Attempting secondary Groq model '%s'.",
                            settings.groq_model,
                            groq_err,
                            settings.groq_secondary_model,
                        )

            # 5. Groq Secondary
            if now > self._groq_secondary_failed_until and settings.groq_api_key:
                secondary_lm = DSPyConfigManager.get_groq_secondary_lm()
                if secondary_lm:
                    try:
                        with dspy.context(lm=secondary_lm):
                            result = func(*args, **kwargs)
                            return result, f"groq/{settings.groq_secondary_model}"
                    except Exception as groq2_err:
                        self._groq_secondary_failed_until = now + 60.0
                        logger.warning(
                            "[ModelRouter] Secondary Groq model '%s' unavailable (%s). Falling back to local Ollama (%s).",
                            settings.groq_secondary_model,
                            groq2_err,
                            settings.ollama_model,
                        )

            # 6. Local Ollama
            ollama_lm = DSPyConfigManager.get_ollama_lm()
            if ollama_lm:
                try:
                    with dspy.context(lm=ollama_lm):
                        result = func(*args, **kwargs)
                        return result, f"ollama/{settings.ollama_model}"
                except Exception as ollama_err:
                    logger.error(f"[ModelRouter] Ollama local inference failed during fallback: {ollama_err}")
                    raise ReasoningServiceUnavailableError(
                        "The Orbis conversational reasoning service is temporarily unavailable. "
                        "OpenRouter, Groq, and local Ollama backends could not be reached."
                    )
            else:
                raise ReasoningServiceUnavailableError(
                    "The Orbis conversational reasoning service is temporarily unavailable. "
                    "Cloud models failed and local Ollama is not initialized."
                )
