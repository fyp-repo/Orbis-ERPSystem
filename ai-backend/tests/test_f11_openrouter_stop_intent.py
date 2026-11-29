"""
Batch F11 Test Suite — OpenRouter Priority, Voice Stop & Intent Accuracy
========================================================================
Validates all requirements from Batch F11:
1-6: LLM Provider Priority Hierarchy (OpenRouter Primary/Fallback -> Groq Primary/Secondary -> Ollama -> Deterministic Fallback)
7: Voice Stop / Barge-in ("Stop", "Orbis stop", "Be quiet", "Cancel speaking") halts speech and bypasses ERP queries
8-10: STT Normalization & ERP Item Matching ("shields classes" -> "Windshield Glass", fuzzy matching, raw text preservation, ambiguous clarification)
11: Department Natural Language Intent Routing ("Show me the list of all the departments.") -> list_departments
12: Security, Voice Biometrics (0.68 threshold, 0.03 margin, replay protection) & RBAC integrity preservation
"""

import sys
import unittest
from pathlib import Path
from unittest.mock import patch, MagicMock

# Ensure ai-backend directory is on sys.path
BACKEND_DIR = Path(__file__).resolve().parent.parent
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))

from app.core.config import settings
from app.voice.speaker_verifier import SpeakerVerifier
from app.voice.stt_engine import STTEngine, normalize_spoken_transcript
from app.ai.dspy_config import (
    APPROVED_OPENROUTER_MODELS,
    APPROVED_GROQ_MODELS,
    APPROVED_OLLAMA_MODELS,
)
from app.ai.model_router import (
    ModelRouter,
    ReasoningServiceUnavailableError,
)
from app.ai.reasoning_engine import ReasoningEngine
from app.ai.erp_tools import get_stock_balance, execute_tool, PHONETIC_ITEM_MAP
from app.core.security import (
    issue_biometric_grant,
    verify_and_consume_biometric_grant,
)


class TestF11OpenRouterStopIntent(unittest.TestCase):

    # ==========================================================================
    # 1-6: LLM Provider Priority Hierarchy
    # ==========================================================================

    def test_01_openrouter_configuration_and_approved_models(self):
        """OpenRouter models and settings are defined strictly with approved free models."""
        self.assertIn("nvidia/nemotron-3-ultra-550b-a55b:free", APPROVED_OPENROUTER_MODELS)
        self.assertIn("google/gemma-4-31b-it:free", APPROVED_OPENROUTER_MODELS)
        self.assertIn("openrouter/free", APPROVED_OPENROUTER_MODELS)

        # Settings contains all required fields
        self.assertTrue(hasattr(settings, "openrouter_api_key"))
        self.assertTrue(hasattr(settings, "openrouter_base_url"))
        self.assertTrue(hasattr(settings, "openrouter_model"))
        self.assertTrue(hasattr(settings, "openrouter_fallback_model"))
        self.assertTrue(hasattr(settings, "openrouter_tertiary_model"))

        # Verify active primary model is nvidia/nemotron-3-ultra-550b-a55b:free
        self.assertEqual(settings.openrouter_model, "nvidia/nemotron-3-ultra-550b-a55b:free")
        self.assertEqual(settings.openrouter_fallback_model, "google/gemma-4-31b-it:free")
        self.assertEqual(settings.openrouter_tertiary_model, "openrouter/free")

    def test_02_model_router_openrouter_primary_success(self):
        """Router executes successfully with OpenRouter primary model."""
        router = ModelRouter()
        mock_lm = MagicMock()
        mock_callable = MagicMock(return_value="openrouter_primary_result")

        with patch("app.ai.model_router.DSPyConfigManager.get_openrouter_primary_lm", return_value=mock_lm):
            with patch("dspy.context") as mock_dspy_context:
                mock_dspy_context.return_value.__enter__ = MagicMock()
                mock_dspy_context.return_value.__exit__ = MagicMock()
                res, provider = router.execute_with_fallback(mock_callable)

                self.assertEqual(res, "openrouter_primary_result")
                self.assertIn("openrouter", provider)
                self.assertIn(settings.openrouter_model, provider)
                mock_callable.assert_called_once()

    def test_03_model_router_openrouter_fallback_on_primary_failure(self):
        """Router cascades to OpenRouter fallback when primary returns error or is unavailable."""
        router = ModelRouter()
        mock_fallback_lm = MagicMock()

        call_counts = {"count": 0}
        def _failing_callable():
            call_counts["count"] += 1
            if call_counts["count"] == 1:
                raise RuntimeError("Primary model rate limited or 404")
            return "openrouter_fallback_result"

        with patch("app.ai.model_router.DSPyConfigManager.get_openrouter_primary_lm", return_value=MagicMock()):
            with patch("app.ai.model_router.DSPyConfigManager.get_openrouter_fallback_lm", return_value=mock_fallback_lm):
                with patch("dspy.context") as mock_dspy_context:
                    mock_dspy_context.return_value.__enter__ = MagicMock()
                    mock_dspy_context.return_value.__exit__.return_value = False
                    res, provider = router.execute_with_fallback(_failing_callable)

                    self.assertEqual(res, "openrouter_fallback_result")
                    self.assertIn("openrouter", provider)
                    self.assertIn(settings.openrouter_fallback_model, provider)

    def test_04_model_router_groq_fallback_when_openrouter_fails(self):
        """Router cascades to Groq primary when all OpenRouter models fail."""
        router = ModelRouter()
        mock_groq_lm = MagicMock()

        call_counts = {"count": 0}
        def _callable_groq():
            call_counts["count"] += 1
            if call_counts["count"] <= 3:
                # 1: OpenRouter primary, 2: OpenRouter fallback, 3: OpenRouter tertiary
                raise RuntimeError("OpenRouter provider unavailable")
            return "groq_primary_result"

        with patch("app.ai.model_router.DSPyConfigManager.get_openrouter_primary_lm", return_value=MagicMock()):
            with patch("app.ai.model_router.DSPyConfigManager.get_openrouter_fallback_lm", return_value=MagicMock()):
                with patch("app.ai.model_router.DSPyConfigManager.get_openrouter_tertiary_lm", return_value=MagicMock()):
                    with patch("app.ai.model_router.DSPyConfigManager.get_groq_primary_lm", return_value=mock_groq_lm):
                        with patch("dspy.context") as mock_dspy_context:
                            mock_dspy_context.return_value.__enter__ = MagicMock()
                            mock_dspy_context.return_value.__exit__.return_value = False
                            res, provider = router.execute_with_fallback(_callable_groq)

                            self.assertEqual(res, "groq_primary_result")
                            self.assertIn("groq", provider)
                            self.assertIn(settings.groq_model, provider)

    def test_05_model_router_ollama_fallback_when_openrouter_and_groq_fail(self):
        """Router cascades to local Ollama when OpenRouter and Groq are unavailable."""
        router = ModelRouter()
        mock_ollama_lm = MagicMock()

        call_counts = {"count": 0}
        def _callable_ollama():
            call_counts["count"] += 1
            # 1: OR prim, 2: OR fb, 3: OR tert, 4: Groq prim, 5: Groq sec
            if call_counts["count"] <= 5:
                raise RuntimeError("Cloud provider unavailable")
            return "ollama_result"

        with patch("app.ai.model_router.DSPyConfigManager.get_openrouter_primary_lm", return_value=MagicMock()):
            with patch("app.ai.model_router.DSPyConfigManager.get_openrouter_fallback_lm", return_value=MagicMock()):
                with patch("app.ai.model_router.DSPyConfigManager.get_openrouter_tertiary_lm", return_value=MagicMock()):
                    with patch("app.ai.model_router.DSPyConfigManager.get_groq_primary_lm", return_value=MagicMock()):
                        with patch("app.ai.model_router.DSPyConfigManager.get_groq_secondary_lm", return_value=MagicMock()):
                            with patch("app.ai.model_router.DSPyConfigManager.get_ollama_lm", return_value=mock_ollama_lm):
                                with patch("dspy.context") as mock_dspy_context:
                                    mock_dspy_context.return_value.__enter__ = MagicMock()
                                    mock_dspy_context.return_value.__exit__.return_value = False
                                    res, provider = router.execute_with_fallback(_callable_ollama)

                                    self.assertEqual(res, "ollama_result")
                                    self.assertIn("ollama", provider)

    def test_06_model_router_deterministic_fallback_when_all_fail(self):
        """When all LLM providers fail, router raises ReasoningServiceUnavailableError (fails safe)."""
        router = ModelRouter()

        def _failing_all():
            raise RuntimeError("Total provider outage")

        with patch("app.ai.model_router.DSPyConfigManager.get_openrouter_primary_lm", return_value=MagicMock()):
            with patch("app.ai.model_router.DSPyConfigManager.get_openrouter_fallback_lm", return_value=MagicMock()):
                with patch("app.ai.model_router.DSPyConfigManager.get_openrouter_tertiary_lm", return_value=MagicMock()):
                    with patch("app.ai.model_router.DSPyConfigManager.get_groq_primary_lm", return_value=MagicMock()):
                        with patch("app.ai.model_router.DSPyConfigManager.get_groq_secondary_lm", return_value=MagicMock()):
                            with patch("app.ai.model_router.DSPyConfigManager.get_ollama_lm", return_value=MagicMock()):
                                with patch("dspy.context") as mock_dspy_context:
                                    mock_dspy_context.return_value.__enter__ = MagicMock()
                                    mock_dspy_context.return_value.__exit__.return_value = False
                                    with self.assertRaises(ReasoningServiceUnavailableError):
                                        router.execute_with_fallback(_failing_all)

    # ==========================================================================
    # 7: Voice Stop / Barge-in Command Handling
    # ==========================================================================

    def test_07_voice_stop_barge_in_commands(self):
        """Spoken Stop commands return intent: 'stop_speaking' and do NOT query ERP."""
        engine = ReasoningEngine()

        stop_queries = [
            "Stop",
            "Orbis stop",
            "Be quiet",
            "quiet",
            "Cancel speaking",
            "Stop speaking",
            "halt",
            "silence",
            "shut up",
            "cancel",
        ]

        for sq in stop_queries:
            with patch("app.ai.reasoning_engine.execute_tool") as mock_exec:
                result = engine.process_query(sq, authenticated_user="Administrator")
                self.assertEqual(result["intent"], "stop_speaking", f"Failed for query: {sq}")
                self.assertEqual(result["response_text"], "Speech stopped.")
                self.assertIsNone(result.get("data"))
                mock_exec.assert_not_called()

    # ==========================================================================
    # 8-10: STT Normalization & ERP Item Matching
    # ==========================================================================

    def test_08_stt_phonetic_normalization(self):
        """STT engine normalizes misrecognized automotive terms and preserves raw text."""
        normalized = normalize_spoken_transcript("check stock for shields classes")
        self.assertIn("Windshield Glass", normalized)

        # Raw query and normalized query in transcript dict via strip_wake_word
        clean = STTEngine.strip_wake_word(normalized)
        self.assertIn("Windshield Glass", clean)

    def test_09_erp_tools_phonetic_and_fuzzy_item_matching(self):
        """get_stock_balance resolves 'shields classes' to 'Windshield Glass' and preserves raw_spoken_item."""
        mock_perm = MagicMock()
        mock_perm.allowed = True

        with patch("app.ai.erp_tools.check_user_stock_permission", return_value=mock_perm):
            with patch("app.ai.erp_tools._get_auth_context", return_value=({"Authorization": "token"}, {}, None)):
                with patch("requests.get") as mock_get:
                    item_resp = MagicMock()
                    item_resp.status_code = 200
                    item_resp.json.return_value = {
                        "data": [{"name": "ITEM-001", "item_name": "Windshield Glass", "stock_uom": "Nos"}]
                    }

                    bin_resp = MagicMock()
                    bin_resp.status_code = 200
                    bin_resp.json.return_value = {
                        "data": [{"item_code": "ITEM-001", "warehouse": "Stores - OCM", "actual_qty": 45.0, "projected_qty": 40.0}]
                    }

                    mock_get.side_effect = [item_resp, bin_resp]

                    res = get_stock_balance("Administrator", item_code="shields classes")
                    self.assertTrue(res["success"])
                    self.assertEqual(res["item_name"], "Windshield Glass")
                    self.assertEqual(res["raw_spoken_item"], "shields classes")
                    self.assertEqual(res["total_quantity"], 45.0)

    def test_10_erp_tools_ambiguous_item_clarification(self):
        """When an item query matches multiple ambiguous items with close scores, ask clarification."""
        mock_perm = MagicMock()
        mock_perm.allowed = True

        with patch("app.ai.erp_tools.check_user_stock_permission", return_value=mock_perm):
            with patch("app.ai.erp_tools._get_auth_context", return_value=({"Authorization": "token"}, {}, None)):
                with patch("requests.get") as mock_get:
                    empty_resp = MagicMock()
                    empty_resp.status_code = 200
                    empty_resp.json.return_value = {"data": []}

                    all_items_resp = MagicMock()
                    all_items_resp.status_code = 200
                    all_items_resp.json.return_value = {
                        "data": [
                            {"name": "BOLT-M8", "item_name": "Hex Bolt M8", "stock_uom": "Nos"},
                            {"name": "BOLT-M10", "item_name": "Hex Bolt M10", "stock_uom": "Nos"},
                        ]
                    }

                    mock_get.side_effect = [empty_resp, empty_resp, empty_resp, all_items_resp]

                    res = get_stock_balance("Administrator", item_code="Hex Bolt")
                    self.assertFalse(res["success"])
                    self.assertEqual(res.get("error"), "AMBIGUOUS_ITEM")
                    self.assertIn("clarify", res.get("message", "").lower())
                    self.assertEqual(res.get("raw_spoken_item"), "Hex Bolt")

    # ==========================================================================
    # 11: Department Intent Routing Accuracy
    # ==========================================================================

    def test_11_department_query_pattern_routing(self):
        """'Show me the list of all the departments.' correctly routes to list_departments."""
        engine = ReasoningEngine()

        queries = [
            "Show me the list of all the departments.",
            "List all the departments",
            "list of all the departments",
            "Show departments",
            "What departments do we have",
            "How many departments",
        ]

        mock_perm = MagicMock()
        mock_perm.allowed = True

        for q in queries:
            with patch("app.ai.reasoning_engine.check_user_department_permission", return_value=mock_perm):
                with patch("app.ai.reasoning_engine.execute_tool") as mock_tool:
                    mock_tool.return_value = {
                        "success": True,
                        "tool": "list_departments",
                        "count": 5,
                        "departments": [
                            {"name": "Operations", "department_name": "Operations"},
                            {"name": "Sales", "department_name": "Sales"},
                            {"name": "Stock", "department_name": "Stock"},
                            {"name": "Manufacturing", "department_name": "Manufacturing"},
                            {"name": "Accounts", "department_name": "Accounts"},
                        ],
                    }
                    res = engine.process_query(q, authenticated_user="Administrator", session_id="test_admin_session")
                    self.assertEqual(res["intent"], "list_departments", f"Failed for query: {q}")
                    self.assertTrue(mock_tool.called, f"execute_tool not called for {q}")

    # ==========================================================================
    # 12: Security, Voice Biometrics & RBAC Integrity Preservation
    # ==========================================================================

    def test_12_biometric_settings_threshold_and_grant_replay_protection(self):
        """Voice biometric settings (0.68 threshold, 0.03 margin) and single-use grants remain enforced."""
        verifier = SpeakerVerifier()
        self.assertEqual(verifier.threshold, 0.68)
        self.assertEqual(verifier.margin, 0.03)

        # Biometric grant single-use token lifecycle
        grant = issue_biometric_grant("Administrator", "test_session_123")
        self.assertTrue(bool(grant))

        # First verification succeeds
        verified = verify_and_consume_biometric_grant(grant, "Administrator", "test_session_123")
        self.assertTrue(verified)

        # Second verification fails (replay attack prevention)
        with self.assertRaises(ValueError) as ctx:
            verify_and_consume_biometric_grant(grant, "Administrator", "test_session_123")
        self.assertIn("replay attempt detected", str(ctx.exception))


if __name__ == "__main__":
    unittest.main()
