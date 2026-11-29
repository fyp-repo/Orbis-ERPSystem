"""
Unit & Integration Tests for Batch F14.2.5.3:
Universal CRUD Reliability, Record Selection, Safe Deletion & Voice Control
"""

import os
import sys
import unittest
from unittest.mock import patch, AsyncMock

sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "..")))

from fastapi.testclient import TestClient
from app.main import app
from app.ai.conversation_manager import conversation_manager
from app.ai.pending_operations import pending_operation_manager
from app.ai.crud_parser import parse_spoken_date, extract_field_assignments, extract_record_identifier


class TestF14_2_5_3_CrudReliability(unittest.TestCase):
    def setUp(self):
        self.client = TestClient(app)
        self.session_id = "test_f14_2_5_3_sid"
        self.user = "Administrator"
        self.client.cookies.set("sid", self.session_id)

    def tearDown(self):
        conversation_manager.get_or_create_session(self.session_id, self.user).clear_active_draft()
        pending_operation_manager.cancel_active_operation(self.user, self.session_id)

    def _auth_patches(self):
        return (
            patch("app.api.routes.voice.verify_erpnext_session", return_value={"is_authenticated": True, "user": self.user, "roles": ["System Manager"]}),
            patch("app.api.routes.voice.check_erpnext_user_exists", return_value={"exists": True, "is_enabled": True, "canonical_user_id": self.user}),
            patch("app.api.routes.voice.get_user_department_summary", return_value={
                "user_id": self.user, "username": self.user, "full_name": "Administrator",
                "department": "Management", "roles": ["System Manager"],
                "authorized_modules": ["HR", "Buying", "Selling", "Stock"],
                "available_operations": ["read", "create", "update", "delete"]
            }),
            patch("app.api.routes.voice.tts_engine.synthesize", new_callable=AsyncMock, return_value={"audio_base64": "UklGRg==", "audio_format": "audio/wav", "engine": "local"}),
        )

    def test_01_create_never_invents_business_data(self):
        """CREATE with no arguments asks for the first missing required field instead of fabricating data."""
        p1, p2, p3, p4 = self._auth_patches()
        with p1, p2, p3, p4:
            res = self.client.post(
                "/api/voice/text-query",
                json={"query": "create employee", "session_id": self.session_id}
            )
            self.assertEqual(res.status_code, 200)
            data = res.json()
            self.assertEqual(data.get("status"), "clarification_needed")
            self.assertTrue(data.get("form_required"))
            # Must NOT jump to confirmation_required with hallucinated data
            self.assertFalse(data.get("confirmation_required", False))
            self.assertIn("First Name", data.get("response_text", ""))

    def test_02_spoken_name_exact_preservation(self):
        """Spoken name 'first name is Ayesha' populates exactly 'Ayesha'."""
        assignments = extract_field_assignments("first name is Ayesha", "Employee")
        self.assertEqual(assignments.get("first_name"), "Ayesha")

    def test_03_spoken_date_normalization_and_clarification(self):
        """Natural language dates normalize to ISO YYYY-MM-DD; ambiguous numeric dates ask clarification."""
        # Natural date
        d1, err1 = parse_spoken_date("10 December 2005")
        self.assertEqual(d1, "2005-12-10")
        self.assertIsNone(err1)

        # Ambiguous numeric date (both <= 12 and different)
        d2, err2 = parse_spoken_date("10 08 2005")
        self.assertIsNone(d2)
        self.assertIsNotNone(err2)
        self.assertTrue("month name" in err2.lower() or "did you mean" in err2.lower())

    def test_04_forbidden_identifiers_do_not_treat_doctype_as_record_name(self):
        """DocType names like 'employee' or 'customer' are never extracted as record identifiers."""
        id1 = extract_record_identifier("delete employee", "Employee")
        self.assertIsNone(id1)
        id2 = extract_record_identifier("update employee", "Employee")
        self.assertIsNone(id2)

    def test_05_update_missing_identifier_presents_selection(self):
        """UPDATE without an identifier queries accessible records and presents selection."""
        mock_records = [
            {"name": "HR-EMP-00001", "first_name": "Farhan", "last_name": "Ali", "department": "Operations"},
            {"name": "HR-EMP-00002", "first_name": "Ayesha", "last_name": "Khan", "department": "HR"},
        ]
        p1, p2, p3, p4 = self._auth_patches()
        with p1, p2, p3, p4, patch("app.ai.reasoning_engine.execute_tool") as mock_exec:
            mock_exec.return_value = {"success": True, "records": mock_records}
            res = self.client.post(
                "/api/voice/text-query",
                json={"query": "update employee", "session_id": self.session_id}
            )
            self.assertEqual(res.status_code, 200)
            data = res.json()
            self.assertTrue(data.get("selection_required"))
            self.assertEqual(data.get("status"), "ambiguous_match")
            matches = data.get("data", {}).get("matches", [])
            self.assertEqual(len(matches), 2)
            self.assertEqual(matches[0]["name"], "HR-EMP-00001")

    def test_06_delete_missing_identifier_presents_selection(self):
        """DELETE without an identifier queries accessible records and presents selection."""
        mock_records = [
            {"name": "HR-EMP-00001", "first_name": "Farhan", "last_name": "Ali", "department": "Operations"},
            {"name": "HR-EMP-00002", "first_name": "Ayesha", "last_name": "Khan", "department": "HR"},
        ]
        p1, p2, p3, p4 = self._auth_patches()
        with p1, p2, p3, p4, patch("app.ai.reasoning_engine.execute_tool") as mock_exec:
            mock_exec.return_value = {"success": True, "records": mock_records}
            res = self.client.post(
                "/api/voice/text-query",
                json={"query": "delete employee", "session_id": self.session_id}
            )
            self.assertEqual(res.status_code, 200)
            data = res.json()
            self.assertTrue(data.get("selection_required"))
            self.assertEqual(data.get("status"), "ambiguous_match")
            matches = data.get("data", {}).get("matches", [])
            self.assertEqual(len(matches), 2)
            self.assertEqual(matches[0]["name"], "HR-EMP-00001")

    def test_07_delete_selection_opens_confirmation_without_mutating(self):
        """Selecting an item from DELETE selection stages pending delete and requires confirmation without deleting."""
        session = conversation_manager.get_or_create_session(self.session_id, self.user)
        session.set_active_draft({
            "operation": "select",
            "sub_operation": "delete",
            "doctype": "Employee",
            "target_name": "",
            "matches": [
                {"name": "HR-EMP-00001", "title": "Farhan Ali", "details": {"name": "HR-EMP-00001", "docstatus": 0}},
                {"name": "HR-EMP-00002", "title": "Ayesha Khan", "details": {"name": "HR-EMP-00002", "docstatus": 0}},
            ]
        })
        p1, p2, p3, p4 = self._auth_patches()
        with p1, p2, p3, p4:
            res = self.client.post(
                "/api/voice/text-query",
                json={"query": "first", "session_id": self.session_id}
            )
            self.assertEqual(res.status_code, 200)
            data = res.json()
            self.assertTrue(data.get("confirmation_required"))
            self.assertEqual(data.get("status"), "confirmation_required")
            pending_op = pending_operation_manager.get_active_operation(self.user, self.session_id)
            self.assertIsNotNone(pending_op)
            self.assertEqual(pending_op.operation_type, "delete")
            self.assertEqual(pending_op.docname, "HR-EMP-00001")

    def test_08_delete_confirmation_execution(self):
        """Explicit confirmation ('delete' or 'yes') executes the pending deletion."""
        pending_operation_manager.create_pending_operation(
            user_id=self.user,
            session_id=self.session_id,
            operation_type="delete",
            module="HR",
            doctype="Employee",
            docname="HR-EMP-00001",
            payload={},
            summary="Delete Employee HR-EMP-00001"
        )
        p1, p2, p3, p4 = self._auth_patches()
        with p1, p2, p3, p4, patch("app.ai.reasoning_engine.execute_tool") as mock_exec:
            mock_exec.return_value = {"success": True, "name": "HR-EMP-00001"}
            res = self.client.post(
                "/api/voice/text-query",
                json={"query": "delete", "session_id": self.session_id}
            )
            self.assertEqual(res.status_code, 200)
            data = res.json()
            self.assertEqual(data.get("status"), "success")
            self.assertIn("Successfully deleted", data.get("response_text", ""))
            # Pending operation must be consumed
            self.assertIsNone(pending_operation_manager.get_active_operation(self.user, self.session_id))

    def test_09_delete_cancel_without_mutation(self):
        """Cancelling a delete confirmation aborts without executing tool."""
        pending_operation_manager.create_pending_operation(
            user_id=self.user,
            session_id=self.session_id,
            operation_type="delete",
            module="HR",
            doctype="Employee",
            docname="HR-EMP-00001",
            payload={},
            summary="Delete Employee HR-EMP-00001"
        )
        p1, p2, p3, p4 = self._auth_patches()
        with p1, p2, p3, p4, patch("app.ai.reasoning_engine.execute_tool") as mock_exec:
            res = self.client.post(
                "/api/voice/text-query",
                json={"query": "cancel", "session_id": self.session_id}
            )
            self.assertEqual(res.status_code, 200)
            data = res.json()
            self.assertEqual(data.get("status"), "cancelled")
            self.assertIn("Operation cancelled", data.get("response_text", ""))
            mock_exec.assert_not_called()
            self.assertIsNone(pending_operation_manager.get_active_operation(self.user, self.session_id))

    def test_10_stop_intent_preserves_active_draft_and_pending(self):
        """Voice Stop immediately halts speech and preserves active draft or pending confirmation."""
        # Case A: Active Draft preserved on Stop
        session = conversation_manager.get_or_create_session(self.session_id, self.user)
        session.set_active_draft({
            "operation": "create",
            "doctype": "Employee",
            "partial_payload": {"first_name": "Ayesha"},
            "mode": "field_entry",
            "target_field": "last_name"
        })
        p1, p2, p3, p4 = self._auth_patches()
        with p1, p2, p3, p4:
            res = self.client.post(
                "/api/voice/text-query",
                json={"query": "stop", "session_id": self.session_id}
            )
            self.assertEqual(res.status_code, 200)
            data = res.json()
            self.assertEqual(data.get("intent"), "stop_speaking")
            # Draft must still be present!
            self.assertIsNotNone(session.get_active_draft())
            self.assertEqual(session.get_active_draft().get("partial_payload", {}).get("first_name"), "Ayesha")

        # Case B: Active Pending Operation preserved on Stop
        pending_operation_manager.create_pending_operation(
            user_id=self.user,
            session_id=self.session_id,
            operation_type="delete",
            module="HR",
            doctype="Employee",
            docname="HR-EMP-00001",
            payload={},
            summary="Delete Employee HR-EMP-00001"
        )
        with p1, p2, p3, p4:
            res2 = self.client.post(
                "/api/voice/text-query",
                json={"query": "stop", "session_id": self.session_id}
            )
            self.assertEqual(res2.status_code, 200)
            data2 = res2.json()
            self.assertEqual(data2.get("intent"), "stop_speaking")
            # Pending op must still be present!
            self.assertIsNotNone(pending_operation_manager.get_active_operation(self.user, self.session_id))

    def test_11_change_values_returns_to_form(self):
        """Saying 'change values' during review unstages pending operation and returns to form."""
        pending_operation_manager.create_pending_operation(
            user_id=self.user,
            session_id=self.session_id,
            operation_type="create",
            module="HR",
            doctype="Employee",
            payload={"first_name": "Ayesha", "last_name": "Khan"},
            summary="Create Employee"
        )
        p1, p2, p3, p4 = self._auth_patches()
        with p1, p2, p3, p4:
            res = self.client.post(
                "/api/voice/text-query",
                json={"query": "change values", "session_id": self.session_id}
            )
            self.assertEqual(res.status_code, 200)
            data = res.json()
            self.assertEqual(data.get("status"), "clarification_needed")
            self.assertTrue(data.get("form_required"))
            self.assertIn("Which field would you like to change", data.get("response_text", ""))
            # Pending op unstaged
            self.assertIsNone(pending_operation_manager.get_active_operation(self.user, self.session_id))
            # Draft restored in ask_which_field mode
            session = conversation_manager.get_or_create_session(self.session_id, self.user)
            draft = session.get_active_draft()
            self.assertIsNotNone(draft)
            self.assertEqual(draft.get("mode"), "ask_which_field")


if __name__ == "__main__":
    unittest.main()
