"""
OrbisERP DSPy Configuration Module
==================================
Initializes and configures DSPy 3.x Language Model backends for:
1. OpenRouter Primary (nvidia/nemotron-3-ultra-550b-a55b:free)
2. OpenRouter Fallback (google/gemma-4-31b-it:free)
3. OpenRouter Tertiary (openrouter/free — auto-routes to best available free model)
4. Groq Cloud Primary (llama-3.3-70b-versatile) — currently unavailable on account
5. Groq Cloud Secondary (llama-3.1-8b-instant) — currently unavailable on account
6. Ollama Local (llama3.2:1b)
Handles model initialization, timeouts, and fallback configuration.
Never uses unapproved models (strictly no Qwen, no GPT-OSS).
"""

import logging
from typing import Optional, Tuple
import dspy
from app.core.config import settings

logger = logging.getLogger("orbis.ai.dspy_config")

# Approved model whitelist
APPROVED_OPENROUTER_MODELS = {
    "nvidia/nemotron-3-ultra-550b-a55b:free",
    "nvidia/nemotron-3.5-lightning:free",
    "google/gemma-4-31b-it:free",
    "google/gemma-4-26b-a4b-it:free",
    "openrouter/free",
    "moonshotai/kimi-k2.6:free",
    "meta-llama/llama-3.3-70b-instruct:free",
    "google/gemma-3-27b-it:free",
}
APPROVED_GROQ_MODELS = {
    "llama-3.3-70b-versatile",
    "llama-3.1-8b-instant",
}
APPROVED_OLLAMA_MODELS = {
    "llama3.2:1b",
}


class DSPyConfigManager:
    """Manages DSPy LM instantiation and runtime configuration."""

    _openrouter_primary_lm: Optional[dspy.LM] = None
    _openrouter_fallback_lm: Optional[dspy.LM] = None
    _openrouter_tertiary_lm: Optional[dspy.LM] = None
    _groq_primary_lm: Optional[dspy.LM] = None
    _groq_secondary_lm: Optional[dspy.LM] = None
    _ollama_lm: Optional[dspy.LM] = None
    _current_lm: Optional[dspy.LM] = None
    _current_provider_name: str = "uninitialized"

    @classmethod
    def get_openrouter_primary_lm(cls) -> Optional[dspy.LM]:
        """Returns or instantiates OpenRouter Primary LM (nvidia/nemotron-3-ultra-550b-a55b:free)."""
        if cls._openrouter_primary_lm is None and settings.openrouter_api_key:
            model_id = settings.openrouter_model
            if model_id not in APPROVED_OPENROUTER_MODELS:
                logger.warning(
                    "Configured OPENROUTER_MODEL '%s' is not in approved list. Defaulting to nvidia/nemotron-3-ultra-550b-a55b:free.",
                    model_id,
                )
                model_id = "nvidia/nemotron-3-ultra-550b-a55b:free"
            try:
                cls._openrouter_primary_lm = dspy.LM(
                    f"openai/{model_id}",
                    api_base=settings.openrouter_base_url.rstrip("/"),
                    api_key=settings.openrouter_api_key,
                    max_tokens=1500,
                    temperature=0.2,
                    timeout=15,
                )
            except Exception as e:
                logger.warning("Failed to initialize OpenRouter Primary LM (%s): %s", model_id, e)
        return cls._openrouter_primary_lm

    @classmethod
    def get_openrouter_fallback_lm(cls) -> Optional[dspy.LM]:
        """Returns or instantiates OpenRouter Fallback LM (google/gemma-4-31b-it:free)."""
        if cls._openrouter_fallback_lm is None and settings.openrouter_api_key:
            model_id = settings.openrouter_fallback_model
            if model_id not in APPROVED_OPENROUTER_MODELS:
                logger.warning(
                    "Configured OPENROUTER_FALLBACK_MODEL '%s' is not in approved list. Defaulting to google/gemma-4-31b-it:free.",
                    model_id,
                )
                model_id = "google/gemma-4-31b-it:free"
            try:
                cls._openrouter_fallback_lm = dspy.LM(
                    f"openai/{model_id}",
                    api_base=settings.openrouter_base_url.rstrip("/"),
                    api_key=settings.openrouter_api_key,
                    max_tokens=1500,
                    temperature=0.2,
                    timeout=15,
                )
            except Exception as e:
                logger.warning("Failed to initialize OpenRouter Fallback LM (%s): %s", model_id, e)
        return cls._openrouter_fallback_lm

    @classmethod
    def get_openrouter_tertiary_lm(cls) -> Optional[dspy.LM]:
        """Returns or instantiates OpenRouter Tertiary LM (openrouter/free — auto-routes)."""
        if cls._openrouter_tertiary_lm is None and settings.openrouter_api_key:
            model_id = settings.openrouter_tertiary_model
            if model_id not in APPROVED_OPENROUTER_MODELS:
                logger.warning(
                    "Configured OPENROUTER_TERTIARY_MODEL '%s' is not in approved list. Defaulting to openrouter/free.",
                    model_id,
                )
                model_id = "openrouter/free"
            try:
                cls._openrouter_tertiary_lm = dspy.LM(
                    f"openai/{model_id}",
                    api_base=settings.openrouter_base_url.rstrip("/"),
                    api_key=settings.openrouter_api_key,
                    max_tokens=1500,
                    temperature=0.2,
                    timeout=15,
                )
            except Exception as e:
                logger.warning("Failed to initialize OpenRouter Tertiary LM (%s): %s", model_id, e)
        return cls._openrouter_tertiary_lm

    @classmethod
    def get_groq_primary_lm(cls) -> Optional[dspy.LM]:
        """Returns or instantiates the Primary Groq DSPy LM client (llama-3.3-70b-versatile)."""
        if cls._groq_primary_lm is None and settings.groq_api_key:
            model_id = settings.groq_model
            if model_id not in APPROVED_GROQ_MODELS:
                logger.warning(
                    "Configured GROQ_MODEL '%s' is not in approved list. Defaulting to llama-3.3-70b-versatile.",
                    model_id,
                )
                model_id = "llama-3.3-70b-versatile"
            try:
                cls._groq_primary_lm = dspy.LM(
                    f"groq/{model_id}",
                    api_key=settings.groq_api_key,
                    max_tokens=1500,
                    temperature=0.2,
                    timeout=10,
                )
            except Exception as e:
                logger.warning(f"Failed to initialize Groq Primary LM client ({model_id}): {e}")
        return cls._groq_primary_lm

    @classmethod
    def get_groq_secondary_lm(cls) -> Optional[dspy.LM]:
        """Returns or instantiates the Secondary Groq DSPy LM client (llama-3.1-8b-instant)."""
        if cls._groq_secondary_lm is None and settings.groq_api_key:
            model_id = settings.groq_secondary_model
            if model_id not in APPROVED_GROQ_MODELS:
                logger.warning(
                    "Configured GROQ_SECONDARY_MODEL '%s' is not in approved list. Defaulting to llama-3.1-8b-instant.",
                    model_id,
                )
                model_id = "llama-3.1-8b-instant"
            try:
                cls._groq_secondary_lm = dspy.LM(
                    f"groq/{model_id}",
                    api_key=settings.groq_api_key,
                    max_tokens=1500,
                    temperature=0.2,
                    timeout=10,
                )
            except Exception as e:
                logger.warning(f"Failed to initialize Groq Secondary LM client ({model_id}): {e}")
        return cls._groq_secondary_lm

    @classmethod
    def get_groq_lm(cls, model_name: Optional[str] = None) -> Optional[dspy.LM]:
        """Backward-compatible helper returning Groq LM for specified model or primary model."""
        if model_name == settings.groq_secondary_model or model_name == "llama-3.1-8b-instant":
            return cls.get_groq_secondary_lm()
        return cls.get_groq_primary_lm()

    @classmethod
    def get_ollama_lm(cls) -> Optional[dspy.LM]:
        """Returns or instantiates the Ollama DSPy LM client."""
        if cls._ollama_lm is None:
            model_id = settings.ollama_model
            if model_id not in APPROVED_OLLAMA_MODELS:
                logger.warning(
                    "Configured OLLAMA_MODEL '%s' is not in approved list. Defaulting to llama3.2:1b.",
                    model_id,
                )
                model_id = "llama3.2:1b"
            try:
                cls._ollama_lm = dspy.LM(
                    f"openai/{model_id}",
                    api_base=f"{settings.ollama_base_url.rstrip('/')}/v1",
                    api_key="ollama",
                    temperature=0.2,
                    timeout=45,
                )
            except Exception as e:
                logger.warning(f"Failed to initialize Ollama LM client: {e}")
        return cls._ollama_lm

    @classmethod
    def configure_dspy(cls, provider: Optional[str] = None) -> Tuple[dspy.LM, str]:
        """
        Configures dspy.settings with the requested or auto-resolved provider.
        Returns (active_lm, provider_name).
        """
        target = (provider or settings.llm_provider or "auto").lower()

        if target == "openrouter":
            lm = cls.get_openrouter_primary_lm() or cls.get_openrouter_fallback_lm()
            if not lm:
                raise RuntimeError("OpenRouter LM requested but not configured or failed to initialize")
            dspy.configure(lm=lm)
            cls._current_lm = lm
            cls._current_provider_name = f"openrouter ({settings.openrouter_model})"
            return lm, cls._current_provider_name

        elif target == "groq":
            lm = cls.get_groq_primary_lm() or cls.get_groq_secondary_lm()
            if not lm:
                raise RuntimeError("Groq LM requested but not configured or failed to initialize")
            dspy.configure(lm=lm)
            cls._current_lm = lm
            cls._current_provider_name = f"groq ({settings.groq_model})"
            return lm, cls._current_provider_name

        elif target == "ollama":
            lm = cls.get_ollama_lm()
            if not lm:
                raise RuntimeError("Ollama LM requested but failed to initialize")
            dspy.configure(lm=lm)
            cls._current_lm = lm
            cls._current_provider_name = f"ollama ({settings.ollama_model})"
            return lm, cls._current_provider_name

        else:  # "auto" -> OpenRouter -> Groq -> Ollama
            openrouter_lm = cls.get_openrouter_primary_lm() or cls.get_openrouter_fallback_lm()
            if openrouter_lm:
                dspy.configure(lm=openrouter_lm)
                cls._current_lm = openrouter_lm
                cls._current_provider_name = f"openrouter ({settings.openrouter_model})"
                return openrouter_lm, cls._current_provider_name

            groq_lm = cls.get_groq_primary_lm() or cls.get_groq_secondary_lm()
            if groq_lm:
                dspy.configure(lm=groq_lm)
                cls._current_lm = groq_lm
                cls._current_provider_name = f"groq ({settings.groq_model})"
                return groq_lm, cls._current_provider_name

            ollama_lm = cls.get_ollama_lm()
            if ollama_lm:
                dspy.configure(lm=ollama_lm)
                cls._current_lm = ollama_lm
                cls._current_provider_name = f"ollama ({settings.ollama_model})"
                return ollama_lm, cls._current_provider_name

            raise RuntimeError("No LLM provider available (OpenRouter, Groq, and Ollama failed)")

    @classmethod
    def active_provider(cls) -> str:
        return cls._current_provider_name

    @classmethod
    def active_provider(cls) -> str:
        return cls._current_provider_name

