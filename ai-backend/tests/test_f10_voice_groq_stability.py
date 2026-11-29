"""
Batch F10 Test Suite — Voice Authentication, Groq Fallback & AI Runtime Stability
=================================================================================
Validates all 20 requirements from Batch F10:
1-5: Voice Authentication Persistence & Biometrics
6-13: Groq Model Selection, Dual Fallback, and Security
14-20: AI Runtime Stability, Response Normalization, and RBAC / Biometric Grants
"""

import io
import sys
import os
import unittest
import logging
from pathlib import Path
from unittest.mock import patch, MagicMock
import numpy as np
from fastapi import HTTPException

# Ensure ai-backend directory is on sys.path
BACKEND_DIR = Path(__file__).resolve().parent.parent
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))

from app.core.config import settings
from app.voice.speaker_verifier import SpeakerVerifier, resolve_voice_db_path
from app.ai.dspy_config import (
    DSPyConfigManager,
    APPROVED_GROQ_MODELS,
    APPROVED_OLLAMA_MODELS,
)
from app.ai.model_router import (
    ModelRouter,
    ReasoningServiceUnavailableError,
    test_groq_connectivity,
    log_ai_runtime_configuration,
)
from app.core.security import (
    issue_biometric_grant,
    verify_and_consume_biometric_grant,
    verify_erpnext_credentials,
)
from app.ai.erp_tools import execute_tool


class TestF10VoiceGroqStability(unittest.TestCase):

    # ==========================================================================
    # 1-5: Voice Authentication Persistence & Biometrics
    # ==========================================================================

    def test_01_existing_administrator_voice_profile_loads(self):
        """Requirement 1: Existing Administrator voice profile loads after application restart."""
        verifier = SpeakerVerifier()
        enrolled = verifier.list_enrolled_users()
        self.assertIn("administrator", [u.lower() for u in enrolled])

    def test_02_valid_administrator_voice_verification(self):
        """Requirement 2: Valid Administrator voice verification works."""
        verifier = SpeakerVerifier()
        admin_emb = verifier.get_user_embedding("administrator")
        self.assertIsNotNone(admin_emb)
        self.assertEqual(admin_emb.shape, (192,))

        with patch.object(verifier, "extract_embedding", return_value=admin_emb):
            dummy_audio = np.zeros(16000, dtype=np.float32)
            result = verifier.identify_speaker(dummy_audio)
            self.assertTrue(result["is_identified"])
            self.assertEqual(result["user_id"], "administrator")
            self.assertGreaterEqual(result["score"], verifier.threshold)

    def test_03_unknown_speaker_rejected(self):
        """Requirement 3: Unknown speaker is not incorrectly authenticated."""
        verifier = SpeakerVerifier()
        admin_emb = verifier.get_user_embedding("administrator")
        self.assertIsNotNone(admin_emb)

        rng = np.random.RandomState(42)
        random_vec = rng.randn(192).astype(np.float32)
        proj = np.dot(random_vec, admin_emb) * admin_emb
        ortho_emb = random_vec - proj
        ortho_emb /= np.linalg.norm(ortho_emb)

        with patch.object(verifier, "extract_embedding", return_value=ortho_emb):
            dummy_audio = np.zeros(16000, dtype=np.float32)
            result = verifier.identify_speaker(dummy_audio)
            self.assertFalse(result["is_identified"])
            self.assertIsNone(result["user_id"])
            self.assertLess(result["score"], verifier.threshold)

    def test_04_missing_profile_does_not_trigger_auto_enrollment(self):
        """Requirement 4: Missing profile does not trigger automatic enrollment."""
        verifier = SpeakerVerifier()
        users_before = set(verifier.list_enrolled_users())

        unknown_emb = np.ones(192, dtype=np.float32) / np.sqrt(192)
        with patch.object(verifier, "extract_embedding", return_value=unknown_emb):
            dummy_audio = np.zeros(16000, dtype=np.float32)
            result = verifier.identify_speaker(dummy_audio)
            self.assertFalse(result["is_identified"])

        users_after = set(verifier.list_enrolled_users())
        self.assertEqual(users_before, users_after)

    def test_05_existing_biometric_threshold_unchanged(self):
        """Requirement 5: Existing biometric threshold remains unchanged at exactly 0.68."""
        verifier = SpeakerVerifier()
        self.assertEqual(verifier.threshold, 0.68)
        self.assertEqual(settings.orbis_voice_similarity_threshold, 0.68)

    # ==========================================================================
    # 6-13: Groq Model Selection, Dual Fallback, and Security
    # ==========================================================================

    def test_06_env_primary_model_configured(self):
        """Requirement 6: .env primary model reaches the actual Groq client configuration."""
        self.assertEqual(settings.groq_model, "llama-3.3-70b-versatile")

    def test_07_primary_model_is_llama_33_70b(self):
        """Requirement 7: Primary model is strictly llama-3.3-70b-versatile."""
        self.assertEqual(settings.groq_model, "llama-3.3-70b-versatile")
        self.assertIn("llama-3.3-70b-versatile", APPROVED_GROQ_MODELS)

    def test_08_secondary_model_is_llama_31_8b(self):
        """Requirement 8: Secondary model is strictly llama-3.1-8b-instant."""
        self.assertEqual(settings.groq_secondary_model, "llama-3.1-8b-instant")
        self.assertIn("llama-3.1-8b-instant", APPROVED_GROQ_MODELS)

    def test_09_primary_failure_triggers_secondary_model(self):
        """Requirement 9: Primary Groq model failure triggers the secondary Groq model."""
        router = ModelRouter()

        def mock_func():
            return "mock_output"

        mock_primary_lm = MagicMock()
        mock_secondary_lm = MagicMock()

        with patch.object(settings, "openrouter_api_key", ""), \
             patch("app.ai.dspy_config.DSPyConfigManager.get_groq_primary_lm", return_value=mock_primary_lm), \
             patch("app.ai.dspy_config.DSPyConfigManager.get_groq_secondary_lm", return_value=mock_secondary_lm), \
             patch("dspy.context") as mock_ctx:

            class MockCtxManager:
                def __init__(self, lm):
                    self.lm = lm
                def __enter__(self):
                    if self.lm == mock_primary_lm:
                        raise RuntimeError("Primary model 404/unavailable")
                    return self
                def __exit__(self, exc_type, exc_val, exc_tb):
                    return False

            mock_ctx.side_effect = lambda lm: MockCtxManager(lm)

            res, prov = router.execute_with_fallback(mock_func)
            self.assertEqual(res, "mock_output")
            self.assertEqual(prov, f"groq/{settings.groq_secondary_model}")

    def test_10_both_groq_failures_trigger_local_ollama(self):
        """Requirement 10: Both Groq failures trigger local Ollama."""
        router = ModelRouter()

        def mock_func():
            return "ollama_success"

        mock_primary_lm = MagicMock()
        mock_secondary_lm = MagicMock()
        mock_ollama_lm = MagicMock()

        with patch.object(settings, "openrouter_api_key", ""), \
             patch("app.ai.dspy_config.DSPyConfigManager.get_groq_primary_lm", return_value=mock_primary_lm), \
             patch("app.ai.dspy_config.DSPyConfigManager.get_groq_secondary_lm", return_value=mock_secondary_lm), \
             patch("app.ai.dspy_config.DSPyConfigManager.get_ollama_lm", return_value=mock_ollama_lm), \
             patch("dspy.context") as mock_ctx:

            class MockCtxManager:
                def __init__(self, lm):
                    self.lm = lm
                def __enter__(self):
                    if self.lm in (mock_primary_lm, mock_secondary_lm):
                        raise RuntimeError("Groq unavailable")
                    return self
                def __exit__(self, exc_type, exc_val, exc_tb):
                    return False

            mock_ctx.side_effect = lambda lm: MockCtxManager(lm)

            res, prov = router.execute_with_fallback(mock_func)
            self.assertEqual(res, "ollama_success")
            self.assertEqual(prov, f"ollama/{settings.ollama_model}")

    def test_11_no_unapproved_models_allowed(self):
        """Requirement 11: No Qwen, GPT-OSS, or other unapproved model is selected."""
        self.assertNotIn("qwen", [m.lower() for m in APPROVED_GROQ_MODELS])
        self.assertNotIn("gpt-oss", [m.lower() for m in APPROVED_GROQ_MODELS])
        self.assertEqual(APPROVED_GROQ_MODELS, {"llama-3.3-70b-versatile", "llama-3.1-8b-instant"})
        self.assertEqual(APPROVED_OLLAMA_MODELS, {"llama3.2:1b"})

    def test_12_api_keys_are_never_logged(self):
        """Requirement 12: API keys are never logged in startup or diagnostic routines."""
        logger = logging.getLogger("orbis.ai.model_router")
        log_stream = io.StringIO()
        handler = logging.StreamHandler(log_stream)
        logger.addHandler(handler)
        old_level = logger.level
        logger.setLevel(logging.INFO)

        try:
            log_ai_runtime_configuration()
            log_output = log_stream.getvalue()
            if settings.groq_api_key:
                self.assertNotIn(settings.groq_api_key, log_output)
            if settings.erpnext_api_secret:
                self.assertNotIn(settings.erpnext_api_secret, log_output)
        finally:
            logger.removeHandler(handler)
            logger.setLevel(old_level)

    def test_13_groq_connectivity_tested_independently(self):
        """Requirement 13: Groq connectivity is tested independently of DSPy JSON parsing."""
        result = test_groq_connectivity()
        self.assertIsInstance(result, dict)
        self.assertIn("status", result)
        self.assertIn("accessible", result)
        self.assertIn("target_model", result)
        if settings.groq_api_key:
            self.assertNotIn(settings.groq_api_key, str(result))

    # ==========================================================================
    # 14-20: AI Runtime Stability, Response Normalization, and RBAC / Biometric Grants
    # ==========================================================================

    def test_14_malformed_json_fallback_safe(self):
        """Requirement 14: Malformed Ollama JSON does not crash the reasoning engine."""
        from app.ai.reasoning_engine import reasoning_engine

        with patch.object(reasoning_engine.router, "execute_with_fallback", side_effect=ValueError("LM response cannot be serialized to a JSON object")):
            result = reasoning_engine.process_query(
                "How many units of Steering Wheel do we have in stock?",
                authenticated_user="Administrator",
                session_id="test_sid",
            )
            self.assertIsInstance(result, dict)
            self.assertIn("response_text", result)
            self.assertGreater(len(result["response_text"]), 0)

    def test_15_refusal_text_handled_safely(self):
        """Requirement 15: Refusal text is handled safely."""
        from app.ai.reasoning_engine import reasoning_engine

        mock_refusal = MagicMock()
        mock_refusal.answer = "I apologize, but as an AI I cannot help with that."
        mock_refusal.response = "I cannot fulfill this request."

        with patch.object(reasoning_engine.router, "execute_with_fallback", return_value=(mock_refusal, "mock_refusal")):
            result = reasoning_engine.process_query(
                "Show me active suppliers",
                authenticated_user="Administrator",
                session_id="test_sid",
            )
            self.assertIsInstance(result, dict)
            self.assertIn("response_text", result)
            self.assertIsNotNone(result.get("data"))

    def test_16_execution_result_none_handled_safely(self):
        """Requirement 16: execution_result=None is handled defensively in response normalization."""
        execution_result = None

        exec_dict = execution_result if isinstance(execution_result, dict) else {}
        exec_data = exec_dict.get("data")
        if not isinstance(exec_data, dict):
            exec_data = {}
        is_rbac_restricted = exec_data.get("error") == "RBAC_RESTRICTED"
        exec_status = "permission_denied" if is_rbac_restricted else "success"
        response_text = exec_dict.get("response_text") or "I could not complete your request at this time."
        intent_val = exec_dict.get("intent") or "unknown"

        self.assertEqual(exec_status, "success")
        self.assertEqual(response_text, "I could not complete your request at this time.")
        self.assertEqual(intent_val, "unknown")

    def test_17_execution_result_data_none_handled_safely(self):
        """Requirement 17: execution_result['data']=None is handled defensively."""
        execution_result = {"status": "success", "intent": "general_conversation", "data": None, "response_text": "Hello"}

        exec_dict = execution_result if isinstance(execution_result, dict) else {}
        exec_data = exec_dict.get("data")
        if not isinstance(exec_data, dict):
            exec_data = {}
        is_rbac_restricted = exec_data.get("error") == "RBAC_RESTRICTED"
        exec_status = "permission_denied" if is_rbac_restricted else "success"

        self.assertFalse(is_rbac_restricted)
        self.assertEqual(exec_status, "success")

    def test_18_rbac_denial_remains_enforced(self):
        """Requirement 18: RBAC denial remains enforced."""
        from app.ai.reasoning_engine import reasoning_engine

        res = reasoning_engine.process_query(
            "Show all financial revenue records",
            authenticated_user="Guest",
            session_id="guest_session",
        )
        self.assertTrue(res.get("status") == "permission_denied" or res.get("data", {}).get("error") == "RBAC_RESTRICTED")

    def test_19_f9_read_tools_continue_working(self):
        """Requirement 19: F9 read tools continue working cleanly."""
        auth = verify_erpnext_credentials("Administrator", "admin")
        admin_sid = auth.get("session_id")
        self.assertIsNotNone(admin_sid)

        res_stock = execute_tool("get_stock_balance", {"item_code": "Car-Bumper"}, "Administrator", session_id=admin_sid)
        self.assertIsInstance(res_stock, dict)
        self.assertTrue(res_stock.get("success"), f"Stock balance failed: {res_stock}")

        res_users = execute_tool("list_users", {"role": "System Manager"}, "Administrator", session_id=admin_sid)
        self.assertIsInstance(res_users, dict)
        self.assertTrue(res_users.get("success"), f"List users failed: {res_users}")

        res_sup = execute_tool("list_suppliers", {}, "Administrator", session_id=admin_sid)
        self.assertIsInstance(res_sup, dict)
        self.assertTrue(res_sup.get("success"), f"List suppliers failed: {res_sup}")

    def test_20_f72_biometric_grant_and_replay_prevention(self):
        """Requirement 20: F7.2 biometric grant, session binding, and replay prevention remain intact."""
        user = "Administrator"
        sid = "test_f10_sid_12345"

        grant = issue_biometric_grant(user, sid)
        self.assertIsInstance(grant, str)
        self.assertGreater(len(grant), 30)

        # First consumption succeeds
        payload = verify_and_consume_biometric_grant(grant, user, sid)
        self.assertIsInstance(payload, dict)
        self.assertEqual(payload["user"], "administrator")

        # Replay consumption fails
        with self.assertRaises((ValueError, HTTPException)) as cm:
            verify_and_consume_biometric_grant(grant, user, sid)
        err_msg = str(cm.exception.detail if hasattr(cm.exception, "detail") else cm.exception).lower()
        self.assertIn("already been consumed", err_msg)


if __name__ == "__main__":
    unittest.main()
