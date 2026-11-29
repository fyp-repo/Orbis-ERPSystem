"""
Batch F12 Test Suite — LLM Provider Recovery, Model Availability & Integration
=============================================================================
Validates all requirements for Batch F12:
1. OpenRouter primary model execution success.
2. OpenRouter fallback model execution success.
3. Groq fallback execution when OpenRouter fails.
4. Ollama local fallback only when cloud providers fail.
5. Provider recovery after temporary failure (circuit breaker expiration/reset).
6. ERPNext department listing with actual tool execution (live data).
7. ERPNext stock lookup with actual tool execution (live data).
8. Voice stop command without any LLM call (zero ERP query).
9. Voice authentication and existing RBAC protections.
"""

import sys
import unittest
from pathlib import Path
from unittest.mock import patch, MagicMock

BACKEND_DIR = Path(__file__).resolve().parent.parent
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))

from app.core.config import settings
from app.voice.speaker_verifier import SpeakerVerifier
from app.ai.dspy_config import (
    DSPyConfigManager,
    APPROVED_OPENROUTER_MODELS,
    APPROVED_GROQ_MODELS,
    APPROVED_OLLAMA_MODELS,
)
from app.ai.model_router import (
    ModelRouter,
    ReasoningServiceUnavailableError,
    test_openrouter_connectivity,
    test_groq_connectivity,
)
from app.ai.reasoning_engine import ReasoningEngine
from app.ai.erp_tools import execute_tool, get_stock_balance
from app.core.security import (
    issue_biometric_grant,
    verify_and_consume_biometric_grant,
    verify_erpnext_credentials,
)


class TestF12LLMRecovery(unittest.TestCase):

    def setUp(self):
        self.router = ModelRouter()
        self.router.reset_circuit_breakers()

    # --------------------------------------------------------------------------
    # 1. OpenRouter primary success
    # --------------------------------------------------------------------------
    def test_01_openrouter_primary_success(self):
        """OpenRouter primary model executes successfully and returns expected provider label."""
        mock_lm = MagicMock()
        mock_func = MagicMock(return_value="primary_response")

        with patch("app.ai.model_router.DSPyConfigManager.get_openrouter_primary_lm", return_value=mock_lm):
            with patch("dspy.context") as mock_ctx:
                mock_ctx.return_value.__enter__ = MagicMock()
                mock_ctx.return_value.__exit__ = MagicMock()
                res, provider = self.router.execute_with_fallback(mock_func)

                self.assertEqual(res, "primary_response")
                self.assertIn("openrouter", provider)
                self.assertIn(settings.openrouter_model, provider)
                mock_func.assert_called_once()

    # --------------------------------------------------------------------------
    # 2. OpenRouter fallback success
    # --------------------------------------------------------------------------
    def test_02_openrouter_fallback_success(self):
        """When primary OpenRouter model fails, fallback model is executed."""
        mock_fallback_lm = MagicMock()
        call_count = {"count": 0}

        def _fallback_callable():
            call_count["count"] += 1
            if call_count["count"] == 1:
                raise RuntimeError("Primary model error (429 or connection timeout)")
            return "fallback_response"

        with patch("app.ai.model_router.DSPyConfigManager.get_openrouter_primary_lm", return_value=MagicMock()):
            with patch("app.ai.model_router.DSPyConfigManager.get_openrouter_fallback_lm", return_value=mock_fallback_lm):
                with patch("dspy.context") as mock_ctx:
                    mock_ctx.return_value.__enter__ = MagicMock()
                    mock_ctx.return_value.__exit__.return_value = False
                    res, provider = self.router.execute_with_fallback(_fallback_callable)

                    self.assertEqual(res, "fallback_response")
                    self.assertIn("openrouter", provider)
                    self.assertIn(settings.openrouter_fallback_model, provider)

    # --------------------------------------------------------------------------
    # 3. Groq fallback success
    # --------------------------------------------------------------------------
    def test_03_groq_fallback_success(self):
        """When all OpenRouter models fail, Groq primary model is attempted."""
        mock_groq_lm = MagicMock()
        call_count = {"count": 0}

        def _groq_callable():
            call_count["count"] += 1
            # 1: OR prim, 2: OR fb, 3: OR tert
            if call_count["count"] <= 3:
                raise RuntimeError("OpenRouter unavailable")
            return "groq_response"

        with patch("app.ai.model_router.DSPyConfigManager.get_openrouter_primary_lm", return_value=MagicMock()):
            with patch("app.ai.model_router.DSPyConfigManager.get_openrouter_fallback_lm", return_value=MagicMock()):
                with patch("app.ai.model_router.DSPyConfigManager.get_openrouter_tertiary_lm", return_value=MagicMock()):
                    with patch("app.ai.model_router.DSPyConfigManager.get_groq_primary_lm", return_value=mock_groq_lm):
                        with patch("dspy.context") as mock_ctx:
                            mock_ctx.return_value.__enter__ = MagicMock()
                            mock_ctx.return_value.__exit__.return_value = False
                            res, provider = self.router.execute_with_fallback(_groq_callable)

                            self.assertEqual(res, "groq_response")
                            self.assertIn("groq", provider)

    # --------------------------------------------------------------------------
    # 4. Ollama fallback only when cloud providers fail
    # --------------------------------------------------------------------------
    def test_04_ollama_fallback_when_cloud_fails(self):
        """When all cloud providers (OpenRouter & Groq) fail, local Ollama is called."""
        mock_ollama_lm = MagicMock()
        call_count = {"count": 0}

        def _ollama_callable():
            call_count["count"] += 1
            # 1: OR prim, 2: OR fb, 3: OR tert, 4: Groq prim, 5: Groq sec
            if call_count["count"] <= 5:
                raise RuntimeError("Cloud provider unavailable")
            return "ollama_response"

        with patch("app.ai.model_router.DSPyConfigManager.get_openrouter_primary_lm", return_value=MagicMock()):
            with patch("app.ai.model_router.DSPyConfigManager.get_openrouter_fallback_lm", return_value=MagicMock()):
                with patch("app.ai.model_router.DSPyConfigManager.get_openrouter_tertiary_lm", return_value=MagicMock()):
                    with patch("app.ai.model_router.DSPyConfigManager.get_groq_primary_lm", return_value=MagicMock()):
                        with patch("app.ai.model_router.DSPyConfigManager.get_groq_secondary_lm", return_value=MagicMock()):
                            with patch("app.ai.model_router.DSPyConfigManager.get_ollama_lm", return_value=mock_ollama_lm):
                                with patch("dspy.context") as mock_ctx:
                                    mock_ctx.return_value.__enter__ = MagicMock()
                                    mock_ctx.return_value.__exit__.return_value = False
                                    res, provider = self.router.execute_with_fallback(_ollama_callable)

                                    self.assertEqual(res, "ollama_response")
                                    self.assertIn("ollama", provider)

    # --------------------------------------------------------------------------
    # 5. Recovery after temporary provider failure
    # --------------------------------------------------------------------------
    def test_05_recovery_after_temporary_failure(self):
        """After temporary failure trips circuit breaker, resetting allows primary to succeed."""
        router = ModelRouter()
        mock_lm = MagicMock()

        # Step 1: Simulate failure that trips circuit breaker
        call_count = {"count": 0}
        def _temp_fail():
            call_count["count"] += 1
            if call_count["count"] == 1:
                raise RuntimeError("Temporary network timeout")
            return "recovered_response"

        with patch("app.ai.model_router.DSPyConfigManager.get_openrouter_primary_lm", return_value=mock_lm):
            with patch("app.ai.model_router.DSPyConfigManager.get_openrouter_fallback_lm", return_value=mock_lm):
                with patch("dspy.context") as mock_ctx:
                    mock_ctx.return_value.__enter__ = MagicMock()
                    mock_ctx.return_value.__exit__.return_value = False
                    # First run falls back
                    res, prov = router.execute_with_fallback(_temp_fail)
                    self.assertIn(settings.openrouter_fallback_model, prov)
                    self.assertGreater(router._openrouter_primary_failed_until, 0)

                    # Step 2: Reset circuit breakers
                    router.reset_circuit_breakers()
                    self.assertEqual(router._openrouter_primary_failed_until, 0.0)

                    # Step 3: Next execution succeeds on primary
                    res2, prov2 = router.execute_with_fallback(lambda: "primary_recovered")
                    self.assertEqual(res2, "primary_recovered")
                    self.assertIn("openrouter", prov2)
                    self.assertIn(settings.openrouter_model, prov2)

    # --------------------------------------------------------------------------
    # 6. ERPNext department listing with actual tool execution
    # --------------------------------------------------------------------------
    def test_06_erpnext_department_listing_tool_execution(self):
        """list_departments executes live ERPNext query and returns actual department records."""
        auth = verify_erpnext_credentials("Administrator", "admin")
        admin_sid = auth.get("session_id")
        self.assertIsNotNone(admin_sid)

        res = execute_tool("list_departments", {}, "Administrator", session_id=admin_sid)
        self.assertTrue(res.get("success"), f"list_departments failed: {res}")
        self.assertGreaterEqual(res.get("count", 0), 1)
        self.assertIsInstance(res.get("records"), list)

    # --------------------------------------------------------------------------
    # 7. ERPNext stock lookup with actual tool execution
    # --------------------------------------------------------------------------
    def test_07_erpnext_stock_lookup_tool_execution(self):
        """get_stock_balance executes live ERPNext query and returns accurate stock records."""
        auth = verify_erpnext_credentials("Administrator", "admin")
        admin_sid = auth.get("session_id")
        self.assertIsNotNone(admin_sid)

        res = execute_tool("get_stock_balance", {"item_code": "Car-Bumper"}, "Administrator", session_id=admin_sid)
        self.assertTrue(res.get("success"), f"get_stock_balance failed: {res}")
        self.assertIn("total_quantity", res)
        self.assertGreaterEqual(res.get("total_quantity", 0), 0)

    # --------------------------------------------------------------------------
    # 8. Voice stop command without any LLM call
    # --------------------------------------------------------------------------
    def test_08_voice_stop_command_bypasses_all_llms(self):
        """Stop commands ('Stop', 'Orbis stop', 'Be quiet') return immediately with 0 LLM calls."""
        engine = ReasoningEngine()
        stop_commands = ["Stop", "Orbis stop", "Be quiet", "Cancel speaking", "silence"]

        for cmd in stop_commands:
            with patch.object(engine.router, "execute_with_fallback") as mock_router:
                with patch("app.ai.reasoning_engine.execute_tool") as mock_tool:
                    res = engine.process_query(cmd, authenticated_user="Administrator")
                    self.assertEqual(res["intent"], "stop_speaking")
                    self.assertEqual(res["response_text"], "Speech stopped.")
                    self.assertIsNone(res.get("data"))
                    mock_router.assert_not_called()
                    mock_tool.assert_not_called()

    # --------------------------------------------------------------------------
    # 9. Voice authentication and existing RBAC protections
    # --------------------------------------------------------------------------
    def test_09_voice_authentication_and_rbac_protections(self):
        """Voice biometric settings (0.68, 0.03 margin) and Guest RBAC restrictions remain enforced."""
        verifier = SpeakerVerifier()
        self.assertEqual(verifier.threshold, 0.68)
        self.assertEqual(verifier.margin, 0.03)

        # Biometric grant generation and replay protection
        grant = issue_biometric_grant("Administrator", "f12_session_test")
        consumed = verify_and_consume_biometric_grant(grant, "Administrator", "f12_session_test")
        self.assertTrue(consumed)

        with self.assertRaises(ValueError) as ctx:
            verify_and_consume_biometric_grant(grant, "Administrator", "f12_session_test")
        self.assertIn("replay attempt detected", str(ctx.exception))

        # Guest RBAC restriction
        engine = ReasoningEngine()
        guest_res = engine.process_query(
            "Show me all financial revenue records",
            authenticated_user="Guest",
            session_id="guest_session_123",
        )
        self.assertTrue(
            guest_res.get("status") == "permission_denied"
            or guest_res.get("data", {}).get("error") == "RBAC_RESTRICTED"
        )


if __name__ == "__main__":
    unittest.main()
