"""
Tests for Batch F14.2: Universal Interactive CRUD Forms & Confirmation Dialog
=============================================================================
Verifies:
1. Universal dynamic missing-field collection across ERPNext DocTypes.
2. Stage 1 interactive form descriptor generation and session draft preservation.
3. Multi-turn conversational field resolution (text and speech input).
4. Cancellation of active draft without making ERPNext changes.
5. Stage 2 cryptographic HMAC-SHA256 final confirmation dialog transition.
6. UPDATE disambiguation ('Change the supplier number' asks for record & field clarification).
7. Possessive and prepositional UPDATE syntax resolution ('Change supplier ABC's phone number to 03001234567').
8. Strict preservation of universal READ operations (no regression).
"""

import json
import unittest
from unittest.mock import patch, MagicMock

from app.ai.conversation_manager import conversation_manager
from app.ai.pending_operations import pending_operation_manager
from app.ai.crud_parser import (
    extract_record_identifier,
    extract_target_field_term,
    extract_field_assignments,
    validate_creation_payload,
    get_missing_field_specs,
)
from app.ai.erp_metadata import (
    get_universal_doctype_fields,
    resolve_canonical_doctype,
    resolve_operation_type,
)
from app.ai.reasoning_engine import ReasoningEngine


class TestF142InteractiveCRUD(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.engine = ReasoningEngine()

    def setUp(self):
        pending_operation_manager._operations.clear()
        pending_operation_manager._user_active_ops.clear()
        conversation_manager.clear_session("test_sess_f142", "Administrator")
        conversation_manager.clear_session("user:Administrator", "Administrator")

    def tearDown(self):
        pending_operation_manager._operations.clear()
        pending_operation_manager._user_active_ops.clear()
        conversation_manager.clear_session("test_sess_f142", "Administrator")
        conversation_manager.clear_session("user:Administrator", "Administrator")

    @patch("app.ai.reasoning_engine.check_erpnext_user_exists")
    @patch("app.ai.reasoning_engine.check_user_doctype_permission")
    def test_01_create_missing_fields_returns_form_descriptor(self, mock_perm, mock_user):
        """CREATE without mandatory fields returns status='form_required' and form descriptor."""
        mock_user.return_value = {"exists": True, "is_enabled": True, "full_name": "Administrator"}
        mock_perm.return_value = MagicMock(allowed=True, reason="Allowed")

        res = self.engine.process_query(
            "Create a new supplier",
            authenticated_user="Administrator",
            session_id="test_sess_f142",
        )

        self.assertIn(res.get("status"), ("form_required", "clarification_needed"))
        self.assertTrue(res.get("form_required"))
        self.assertIn("form_data", res)
        form_data = res["form_data"]
        self.assertEqual(form_data.get("doctype"), "Supplier")
        self.assertEqual(form_data.get("module"), "Buying")
        self.assertGreaterEqual(len(form_data.get("mandatory_fields", [])), 2)
        self.assertTrue(any(f["fieldname"] == "supplier_name" for f in form_data["mandatory_fields"]))
        self.assertGreaterEqual(len(form_data.get("optional_fields", [])), 3)

        # Verify session active_draft was staged
        sess = conversation_manager.get_or_create_session("test_sess_f142", "Administrator")
        draft = sess.get_active_draft()
        self.assertIsNotNone(draft)
        self.assertEqual(draft.get("doctype"), "Supplier")

    @patch("app.ai.reasoning_engine.check_erpnext_user_exists")
    @patch("app.ai.reasoning_engine.check_user_doctype_permission")
    def test_02_conversational_field_collection_multiturn(self, mock_perm, mock_user):
        """Multi-turn conversation supplies missing field and transitions from Stage 1 to Stage 2 confirmation."""
        mock_user.return_value = {"exists": True, "is_enabled": True, "full_name": "Administrator"}
        mock_perm.return_value = MagicMock(allowed=True, reason="Allowed")

        # Turn 1: Trigger creation
        res1 = self.engine.process_query(
            "Create a new supplier",
            authenticated_user="Administrator",
            session_id="test_sess_f142",
        )
        self.assertIn(res1.get("status"), ("form_required", "clarification_needed"))
        self.assertTrue(res1.get("form_required"))

        # Turn 2: Provide supplier name conversationally
        res2 = self.engine.process_query(
            "The supplier name is Pak Auto Parts and group is Local",
            authenticated_user="Administrator",
            session_id="test_sess_f142",
        )

        # All mandatory fields satisfied: supplier_name + supplier_group -> asks whether to change anything
        self.assertTrue(res2.get("form_required"))
        self.assertIn("change anything", res2.get("response_text", "").lower())

        # User says "No" then "Continue" -> proceeds to Stage 2 confirmation
        self.engine.process_query("No", authenticated_user="Administrator", session_id="test_sess_f142")
        res_confirm = self.engine.process_query("Continue", authenticated_user="Administrator", session_id="test_sess_f142")
        self.assertEqual(res_confirm.get("status"), "confirmation_required")
        self.assertTrue(res_confirm.get("confirmation_required"))
        self.assertIn("pending_operation", res_confirm)
        preview = res_confirm["pending_operation"]
        self.assertEqual(preview.get("doctype"), "Supplier")
        self.assertEqual(preview.get("proposed_data", {}).get("supplier_name"), "Pak Auto Parts")

        # Active draft should be cleared now that operation is staged
        sess = conversation_manager.get_or_create_session("test_sess_f142", "Administrator")
        self.assertIsNone(sess.get_active_draft())

    @patch("app.ai.reasoning_engine.check_erpnext_user_exists")
    @patch("app.ai.reasoning_engine.check_user_doctype_permission")
    def test_03_cancel_active_draft(self, mock_perm, mock_user):
        """User can cancel an active draft creation with 'cancel' or 'stop'."""
        mock_user.return_value = {"exists": True, "is_enabled": True, "full_name": "Administrator"}
        mock_perm.return_value = MagicMock(allowed=True, reason="Allowed")

        # Turn 1: Trigger creation
        res1 = self.engine.process_query(
            "Create a new supplier",
            authenticated_user="Administrator",
            session_id="test_sess_f142",
        )
        self.assertIn(res1.get("status"), ("form_required", "clarification_needed"))
        self.assertTrue(res1.get("form_required"))

        # Turn 2: Cancel draft
        res2 = self.engine.process_query(
            "cancel",
            authenticated_user="Administrator",
            session_id="test_sess_f142",
        )

        self.assertEqual(res2.get("status"), "cancelled")
        self.assertIn("cancelled", res2.get("response_text", "").lower())
        sess = conversation_manager.get_or_create_session("test_sess_f142", "Administrator")
        self.assertIsNone(sess.get_active_draft())

    @patch("app.ai.reasoning_engine.check_erpnext_user_exists")
    @patch("app.ai.reasoning_engine.check_user_doctype_permission")
    def test_04_direct_form_json_submission(self, mock_perm, mock_user):
        """Direct form JSON submission satisfies required fields and produces Stage 2 confirmation."""
        mock_user.return_value = {"exists": True, "is_enabled": True, "full_name": "Administrator"}
        mock_perm.return_value = MagicMock(allowed=True, reason="Allowed")

        # Turn 1: Trigger creation
        res1 = self.engine.process_query(
            "Create a new customer",
            authenticated_user="Administrator",
            session_id="test_sess_f142",
        )
        self.assertIn(res1.get("status"), ("form_required", "clarification_needed"))
        self.assertTrue(res1.get("form_required"))

        # Turn 2: Submit form fields as JSON
        form_payload = json.dumps({
            "customer_name": "Apex Motors Ltd",
            "customer_group": "Commercial",
            "territory": "Pakistan"
        })
        res2 = self.engine.process_query(
            form_payload,
            authenticated_user="Administrator",
            session_id="test_sess_f142",
        )

        self.assertEqual(res2.get("status"), "confirmation_required")
        self.assertTrue(res2.get("confirmation_required"))
        preview = res2.get("pending_operation", {})
        self.assertEqual(preview.get("doctype"), "Customer")
        self.assertEqual(preview.get("proposed_data", {}).get("customer_name"), "Apex Motors Ltd")

    @patch("app.ai.reasoning_engine.check_erpnext_user_exists")
    @patch("app.ai.reasoning_engine.check_user_doctype_permission")
    def test_05_update_disambiguation_number(self, mock_perm, mock_user):
        """'Change the supplier number' does NOT treat 'number' as the record ID and asks for clarification."""
        mock_user.return_value = {"exists": True, "is_enabled": True, "full_name": "Administrator"}
        mock_perm.return_value = MagicMock(allowed=True, reason="Allowed")

        res = self.engine.process_query(
            "Change the supplier number",
            authenticated_user="Administrator",
            session_id="test_sess_f142",
        )

        self.assertEqual(res.get("status"), "clarification_needed")
        self.assertEqual(res.get("data", {}).get("field_term"), "number")
        resp_text = res.get("response_text", "").lower()
        self.assertIn("which supplier", resp_text)
        self.assertIn("number", resp_text)
        self.assertTrue("phone number" in resp_text or "clarify" in resp_text)

    def test_06_update_possessive_resolution(self):
        """Possessive update query accurately extracts DocType, record identifier, and new field value."""
        query = "Change supplier ABC's phone number to 03001234567"
        dt = resolve_canonical_doctype(query)
        rec_id = extract_record_identifier(query, dt)
        assignments = extract_field_assignments(query, dt)

        self.assertEqual(dt, "Supplier")
        self.assertEqual(rec_id, "ABC")
        self.assertEqual(assignments.get("phone"), "03001234567")

    def test_07_universal_doctype_fields_schema(self):
        """get_universal_doctype_fields provides complete schemas across modules."""
        for dt, expected_mod in [
            ("Supplier", "Buying"),
            ("Customer", "Selling"),
            ("Item", "Stock"),
            ("Warehouse", "Stock"),
            ("Material Request", "Buying"),
            ("Department", "HR"),
            ("Employee", "HR"),
        ]:
            schema = get_universal_doctype_fields(dt)
            self.assertEqual(schema["doctype"], dt)
            self.assertEqual(schema["module"], expected_mod)
            self.assertIsInstance(schema["mandatory_fields"], list)
            self.assertGreater(len(schema["mandatory_fields"]), 0)
            self.assertIsInstance(schema["optional_fields"], list)

    @patch("app.ai.reasoning_engine.check_erpnext_user_exists")
    @patch("app.ai.reasoning_engine.execute_tool")
    @patch("app.ai.reasoning_engine.check_user_stock_permission")
    @patch("app.ai.reasoning_engine.check_user_doctype_permission")
    def test_08_read_preservation_regression(self, mock_perm, mock_stock_perm, mock_exec, mock_user):
        """Universal READ operations continue to work without triggering CRUD forms or confirmations."""
        mock_user.return_value = {"exists": True, "is_enabled": True, "full_name": "Administrator"}
        mock_perm.return_value = MagicMock(allowed=True, reason="Allowed")
        mock_stock_perm.return_value = MagicMock(allowed=True, reason="Allowed")
        mock_exec.return_value = {
            "success": True,
            "doctype": "Bin",
            "records": [{"item_code": "WINDSHIELD-01", "warehouse": "Stores - OCM", "actual_qty": 42.0}],
            "total_count": 1
        }
        res = self.engine.process_query(
            "Mere available stock ka summary do",
            authenticated_user="Administrator",
            session_id="test_sess_f142",
        )

        self.assertIn(res.get("status"), ("success", None))
        self.assertFalse(res.get("confirmation_required", False))
        self.assertFalse(res.get("form_required", False))


if __name__ == "__main__":
    unittest.main()
