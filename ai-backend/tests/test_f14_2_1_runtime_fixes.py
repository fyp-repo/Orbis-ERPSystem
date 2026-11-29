"""
Tests for Batch F14.2.1: Interactive CRUD Dialog, Voice Authentication Response & DSPy Truncation Fix
======================================================================================================
Verifies:
1. DSPy Truncation Safety:
   - Safe parsing of truncated/malformed JSON in crud_parser (safe_parse_crud_json).
   - Prediction truncation detector check_prediction_truncated detects unclosed JSON & finish_reason=length.
   - Singleton LM history cleanup (_cleanup_lm_history) prunes history to max entries.
   - Conversation session history bounding prevents prompt bloat.
2. Voice Authentication Response:
   - Voice authentication queries are treated as deterministic system events.
   - Successful voice auth returns: "Your voice has been successfully verified and you are signed in as [Name]. How can I help you today?"
   - Never hallucinates generic text: "I'm a text-based ERP assistant and don't have voice authentication or sign-in capabilities."
   - Unauthenticated voice queries return appropriate system guidance.
3. Interactive CRUD Dialog Payloads:
   - UPDATE with ambiguous matches returns selection_required=True and selection_data.
   - DELETE with ambiguous matches returns selection_required=True and selection_data.
   - Voice confirmation phrases ("confirm create", "confirm update", "confirm delete") trigger confirmation.
   - Conversational skip ("skip", "skip optional fields") continues draft to confirmation.
   - Cancellation ("cancel", "abort") safely cleans up draft/pending operation without mutations.
"""

import unittest
from unittest.mock import patch, MagicMock

from app.ai.crud_parser import safe_parse_crud_json
from app.ai.conversation_manager import conversation_manager, ConversationSession
from app.ai.model_router import _cleanup_lm_history, check_prediction_truncated
from app.ai.pending_operations import pending_operation_manager
from app.ai.reasoning_engine import ReasoningEngine


class TestF1421RuntimeFixes(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.engine = ReasoningEngine()

    def setUp(self):
        pending_operation_manager._operations.clear()
        pending_operation_manager._user_active_ops.clear()
        conversation_manager.clear_session("test_sess_f1421", "Administrator")
        conversation_manager.clear_session("user:Administrator", "Administrator")

    def tearDown(self):
        pending_operation_manager._operations.clear()
        pending_operation_manager._user_active_ops.clear()
        conversation_manager.clear_session("test_sess_f1421", "Administrator")

    # =========================================================================
    # 1. DSPy Truncation & History Bounding Fixes
    # =========================================================================

    def test_safe_parse_crud_json_valid_complete(self):
        raw = '{"doctype": "Supplier", "operation": "create", "data": {"supplier_name": "Acme Corp"}}'
        data, is_truncated = safe_parse_crud_json(raw)
        self.assertFalse(is_truncated)
        self.assertEqual(data.get("doctype"), "Supplier")
        self.assertEqual(data.get("data", {}).get("supplier_name"), "Acme Corp")

    def test_safe_parse_crud_json_detects_truncation(self):
        # Truncated string missing closing braces/quotes
        raw_truncated_1 = '{"doctype": "Supplier", "operation": "create", "data": {"supplier_name": "Acme C'
        data1, is_truncated1 = safe_parse_crud_json(raw_truncated_1)
        self.assertEqual(data1, {})
        self.assertTrue(is_truncated1)

        # Truncated unclosed object
        raw_truncated_2 = '{"doctype": "Customer", "operation": "create", "data": {'
        data2, is_truncated2 = safe_parse_crud_json(raw_truncated_2)
        self.assertEqual(data2, {})
        self.assertTrue(is_truncated2)

        # Plain text without JSON
        raw_invalid = 'This is just some plain text response without any json.'
        data3, is_truncated3 = safe_parse_crud_json(raw_invalid)
        self.assertEqual(data3, {})
        self.assertFalse(is_truncated3)

    def test_lm_history_cleanup_prunes_history(self):
        mock_lm = MagicMock()
        mock_lm.history = [{"prompt": f"test {i}", "response": f"res {i}"} for i in range(20)]
        _cleanup_lm_history(mock_lm, keep_last=5)
        self.assertLessEqual(len(mock_lm.history), 5)

    def test_check_prediction_truncated(self):
        # Truncated via finish_reason=length
        pred_truncated = MagicMock()
        pred_truncated._response = {"choices": [{"finish_reason": "length"}]}
        self.assertTrue(check_prediction_truncated(pred_truncated))

        # Truncated via unclosed JSON string in data_json
        pred_json_trunc = MagicMock()
        pred_json_trunc._response = None
        pred_json_trunc.data_json = '{"supplier_name": "Incomplete'
        pred_json_trunc.filters_json = None
        pred_json_trunc.fields_json = None
        pred_json_trunc.arguments_json = None
        self.assertTrue(check_prediction_truncated(pred_json_trunc))

        # Normal complete prediction
        pred_normal = MagicMock()
        pred_normal._response = {"choices": [{"finish_reason": "stop"}]}
        pred_normal.data_json = '{"supplier_name": "Acme"}'
        pred_normal.filters_json = None
        pred_normal.fields_json = None
        pred_normal.arguments_json = None
        self.assertFalse(check_prediction_truncated(pred_normal))

    def test_conversation_history_bounding(self):
        session = ConversationSession(session_id="test_bound", user_id="Administrator")
        long_query = "x" * 500
        long_response = "y" * 500
        session.add_turn(long_query, long_response)

        summary = session.get_history_summary(limit=1)
        # Verify query and response in summary were truncated to bounds
        self.assertLess(len(summary), 500)
        self.assertIn("...", summary)

    # =========================================================================
    # 2. Voice Authentication Response Determinism
    # =========================================================================

    def test_voice_auth_authenticated_response(self):
        with patch("app.ai.reasoning_engine.check_erpnext_user_exists") as mock_user_chk:
            mock_user_chk.return_value = {"exists": True, "is_enabled": True, "full_name": "Muhammad Hamza"}

            res = self.engine.process_query(
                "authenticate my voice",
                authenticated_user="Administrator",
                session_id="test_sess_f1421",
            )
            self.assertEqual(res.get("status"), "success")
            self.assertTrue(res.get("is_authenticated"))
            expected_msg = "Your voice has been successfully verified and you are signed in as Muhammad Hamza. How can I help you today?"
            self.assertIn(expected_msg, res.get("response_text"))

    def test_voice_auth_unauthenticated_response(self):
        with patch("app.ai.reasoning_engine.check_erpnext_user_exists") as mock_user_chk:
            mock_user_chk.return_value = {"exists": False, "is_enabled": False, "full_name": None}

            res = self.engine.process_query(
                "voice sign in",
                authenticated_user="Guest",
                session_id="test_sess_f1421",
            )
            self.assertEqual(res.get("status"), "unverified")
            self.assertFalse(res.get("is_authenticated"))
            self.assertIn("could not verify your voice", res.get("response_text"))

    def test_voice_auth_never_returns_generic_text_assistant(self):
        with patch("app.ai.reasoning_engine.check_erpnext_user_exists") as mock_user_chk:
            mock_user_chk.return_value = {"exists": True, "is_enabled": True, "full_name": "Test User"}

            res = self.engine.process_query(
                "verify my voice",
                authenticated_user="Administrator",
                session_id="test_sess_f1421",
            )
            self.assertNotIn("text-based ERP assistant", res.get("response_text"))
            self.assertIn("verified and you are signed in", res.get("response_text"))

    # =========================================================================
    # 3. Interactive CRUD Dialog Payloads & Voice Commands
    # =========================================================================

    def test_voice_confirmation_phrases(self):
        with patch("app.ai.reasoning_engine.execute_tool") as mock_exec, \
             patch("app.ai.reasoning_engine.check_user_doctype_permission") as mock_perm:
            mock_perm.return_value = MagicMock(allowed=True)
            mock_exec.return_value = {
                "success": True,
                "tool": "update_erp_resource",
                "message": "Supplier SUPP-001 updated successfully",
                "data": {"name": "SUPP-001", "supplier_name": "Updated Supplier"},
            }

            op = pending_operation_manager.create_pending_operation(
                user_id="Administrator",
                session_id="test_sess_f1421",
                operation_type="update",
                module="buying",
                doctype="Supplier",
                payload={"supplier_name": "Updated Supplier"},
                docname="SUPP-001",
            )

            # Test voice confirmation phrase "confirm update"
            res = self.engine.process_query(
                "confirm update",
                authenticated_user="Administrator",
                session_id="test_sess_f1421",
            )
            self.assertEqual(res.get("status"), "success")
            self.assertIn("successfully", res.get("response_text").lower())

    def test_voice_cancellation_phrases(self):
        op = pending_operation_manager.create_pending_operation(
            user_id="Administrator",
            session_id="test_sess_f1421",
            operation_type="delete",
            module="buying",
            doctype="Supplier",
            payload={},
            docname="SUPP-DISPOSABLE",
        )

        # Cancel with voice phrase "cancel delete"
        res = self.engine.process_query(
            "cancel delete",
            authenticated_user="Administrator",
            session_id="test_sess_f1421",
        )
        self.assertEqual(res.get("status"), "cancelled")
        self.assertIn("cancelled", res.get("response_text").lower())
        # Verify pending operation is cleared
        self.assertIsNone(pending_operation_manager.get_active_operation("Administrator", "test_sess_f1421"))

    def test_skip_optional_fields_in_draft(self):
        session = conversation_manager.get_or_create_session("test_sess_f1421", "Administrator")
        session.set_active_draft({
            "doctype": "Supplier",
            "operation": "create",
            "partial_payload": {"supplier_name": "Delta Industries", "supplier_group": "Local"},
            "missing_fields": [],
        })

        # User says "skip optional fields"
        res = self.engine.process_query(
            "skip optional fields",
            authenticated_user="Administrator",
            session_id="test_sess_f1421",
        )
        self.assertEqual(res.get("status"), "confirmation_required")
        self.assertTrue(res.get("confirmation_required"))
        self.assertIn("Delta Industries", str(res.get("pending_operation", {})))

    def test_update_ambiguous_matches_selection(self):
        with patch("app.ai.reasoning_engine.check_user_doctype_permission") as mock_perm, \
             patch("app.ai.reasoning_engine.execute_tool") as mock_exec:
            mock_perm.return_value = MagicMock(allowed=True)
            mock_exec.return_value = {
                "success": True,
                "tool": "query_erp_resource",
                "count": 2,
                "records": [
                    {"name": "SUPP-001", "supplier_name": "Apex Global Lahore"},
                    {"name": "SUPP-002", "supplier_name": "Apex Global Karachi"},
                ]
            }

            res = self.engine.process_query(
                "update phone number for supplier Apex Global",
                authenticated_user="Administrator",
                session_id="test_sess_f1421",
            )
            # Must return selection_required
            self.assertTrue(res.get("selection_required"))
            selection_data = res.get("selection_data") or res.get("data", {}).get("selection_data") or res.get("data")
            self.assertIsNotNone(selection_data)
            self.assertEqual(selection_data.get("doctype"), "Supplier")
            self.assertEqual(len(selection_data.get("matches", [])), 2)

    def test_delete_ambiguous_matches_selection(self):
        with patch("app.ai.reasoning_engine.check_user_doctype_permission") as mock_perm, \
             patch("app.ai.reasoning_engine.execute_tool") as mock_exec:
            mock_perm.return_value = MagicMock(allowed=True)
            mock_exec.return_value = {
                "success": True,
                "tool": "query_erp_resource",
                "count": 2,
                "records": [
                    {"name": "ITEM-001", "item_name": "Steel Bolt 10mm"},
                    {"name": "ITEM-002", "item_name": "Steel Bolt 12mm"},
                ]
            }

            res = self.engine.process_query(
                "delete item Steel Bolt",
                authenticated_user="Administrator",
                session_id="test_sess_f1421",
            )
            # Must return selection_required
            self.assertTrue(res.get("selection_required"))
            selection_data = res.get("selection_data") or res.get("data", {}).get("selection_data") or res.get("data")
            self.assertIsNotNone(selection_data)
            self.assertEqual(selection_data.get("doctype"), "Item")
            self.assertEqual(len(selection_data.get("matches", [])), 2)


if __name__ == "__main__":
    unittest.main()
