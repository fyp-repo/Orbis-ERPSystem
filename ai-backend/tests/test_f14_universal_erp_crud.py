"""
OrbisERP AI Layer — Batch F14 Test Suite
========================================
Tests Universal ERP CRUD Operations with Explicit User Confirmation:
1. CREATE with mandatory fields, missing field prompts, preview, confirmation (Yes), and cancellation (No).
2. UPDATE with record resolution, diff calculation, preview, confirmation, and ambiguous record handling.
3. DELETE with docstatus pre-checks, consequence warnings, submitted document protection, and confirmation.
4. Cryptographic Server-Side Security: replay protection, cross-user isolation, cross-session isolation, expiration, and token tampering defense.
5. RBAC enforcement: Guest denial across all mutation operations.
6. Preservation of READ operations, voice stop, and non-approval of unrelated queries.
"""

import time
import unittest
from unittest.mock import MagicMock, patch

from app.ai.reasoning_engine import ReasoningEngine
from app.ai.pending_operations import pending_operation_manager, PendingOperation
from app.ai.erp_metadata import resolve_operation_type, resolve_canonical_doctype
from app.ai.erp_tools import (
    create_erp_resource,
    update_erp_resource,
    delete_erp_resource,
    get_erp_doctype_schema,
)
from app.core.security import check_user_doctype_permission


class TestF14UniversalERPCRUD(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.engine = ReasoningEngine()

    def setUp(self):
        # Clear any active pending operations before each test
        pending_operation_manager._operations.clear()
        pending_operation_manager._user_active_ops.clear()

    # ==========================================================================
    # 1. Operation Intent Understanding
    # ==========================================================================

    def test_01_operation_type_resolution(self):
        """Verify dynamic resolution of operation verbs without hardcoding."""
        self.assertEqual(resolve_operation_type("Create a new supplier named Pak Spares"), "create")
        self.assertEqual(resolve_operation_type("Add new customer named Metro Transit"), "create")
        self.assertEqual(resolve_operation_type("Update supplier Pak Spares and set country to Pakistan"), "update")
        self.assertEqual(resolve_operation_type("Change phone number of supplier Pak Spares to 03001234567"), "update")
        self.assertEqual(resolve_operation_type("Delete supplier Pak Spares"), "delete")
        self.assertEqual(resolve_operation_type("Remove customer Cust-0001"), "delete")
        # Ensure READ operations remain untouched
        self.assertEqual(resolve_operation_type("Show me purchase invoices for the accounts department"), "read")
        self.assertEqual(resolve_operation_type("Show delivery notes"), "read")
        self.assertEqual(resolve_operation_type("What is the stock of windshield glass"), "read")
        self.assertEqual(resolve_operation_type("Show me the list of all the departments."), "read")

    # ==========================================================================
    # 2. CREATE Flow with Confirmation
    # ==========================================================================

    def test_02_create_record_requires_explicit_confirmation(self):
        """CREATE generates a pending operation preview with explicit choices and DOES NOT write before confirmation."""
        query = "Create a new supplier named Lahore Auto Spares in Local group"
        with patch("app.ai.reasoning_engine.check_user_doctype_permission") as mock_perm, \
             patch("app.ai.reasoning_engine.execute_tool") as mock_exec:
            mock_perm.return_value = MagicMock(allowed=True)

            res = self.engine.process_query(
                query,
                authenticated_user="Administrator",
                session_id="session_create_01"
            )

            # Must NOT call execute_tool before confirmation!
            self.assertFalse(mock_exec.called, "execute_tool must not be called before confirmation!")
            self.assertEqual(res.get("status"), "confirmation_required")
            self.assertTrue(res.get("confirmation_required"))
            self.assertIn("pending_operation", res.get("data", {}))
            pending_op = res["data"]["pending_operation"]
            self.assertEqual(pending_op["operation_type"], "CREATE")
            self.assertEqual(pending_op["doctype"], "Supplier")
            self.assertEqual(pending_op["proposed_data"].get("supplier_name"), "Lahore Auto Spares")
            self.assertIn("Yes, Confirm Operation", res.get("response_text", ""))
            self.assertIn("No, Cancel Operation", res.get("response_text", ""))

    def test_03_create_record_confirmed_yes(self):
        """User responding 'yes' executes the proposed CREATE operation."""
        # 1. Initiate creation
        with patch("app.ai.reasoning_engine.check_user_doctype_permission") as mock_perm:
            mock_perm.return_value = MagicMock(allowed=True)
            self.engine.process_query(
                "Create a new supplier named Lahore Auto Spares in Local group",
                authenticated_user="Administrator",
                session_id="session_create_yes"
            )

        # 2. User confirms with "yes"
        with patch("app.ai.reasoning_engine.execute_tool") as mock_exec:
            mock_exec.return_value = {
                "success": True,
                "tool": "create_erp_resource",
                "doctype": "Supplier",
                "name": "Lahore Auto Spares",
                "record": {"name": "Lahore Auto Spares", "supplier_group": "Local"}
            }

            confirm_res = self.engine.process_query(
                "yes",
                authenticated_user="Administrator",
                session_id="session_create_yes"
            )

            self.assertTrue(mock_exec.called)
            self.assertEqual(confirm_res.get("status"), "success")
            self.assertEqual(confirm_res.get("tool"), "create_erp_resource")
            self.assertIn("Successfully created Supplier 'Lahore Auto Spares'", confirm_res.get("response_text", ""))

    def test_04_create_record_cancelled_no(self):
        """User responding 'no' cancels and discards the pending CREATE without touching ERPNext."""
        with patch("app.ai.reasoning_engine.check_user_doctype_permission") as mock_perm:
            mock_perm.return_value = MagicMock(allowed=True)
            self.engine.process_query(
                "Create a new supplier named Cancelled Supplier",
                authenticated_user="Administrator",
                session_id="session_create_no"
            )

        with patch("app.ai.reasoning_engine.execute_tool") as mock_exec:
            cancel_res = self.engine.process_query(
                "no, cancel operation",
                authenticated_user="Administrator",
                session_id="session_create_no"
            )

            self.assertFalse(mock_exec.called, "No mutation must execute on cancel")
            self.assertEqual(cancel_res.get("status"), "cancelled")
            self.assertIn("cancelled", cancel_res.get("response_text", "").lower())
            self.assertIsNone(pending_operation_manager.get_active_operation("Administrator", "session_create_no"))

    def test_05_missing_mandatory_fields_prompts_conversationally(self):
        """Missing mandatory fields prompts the user without generating an invalid pending operation."""
        with patch("app.ai.reasoning_engine.check_user_doctype_permission") as mock_perm:
            mock_perm.return_value = MagicMock(allowed=True)

            # Query without supplier name
            res = self.engine.process_query(
                "Create a new supplier",
                authenticated_user="Administrator",
                session_id="session_missing_fields"
            )

            self.assertEqual(res.get("status"), "clarification_needed")
            self.assertTrue(
                "please complete the required fields" in res.get("response_text", "").lower()
                or "please specify the required information" in res.get("response_text", "").lower()
            )
            self.assertIsNone(pending_operation_manager.get_active_operation("Administrator", "session_missing_fields"))

    # ==========================================================================
    # 3. UPDATE Flow with Diff & Disambiguation
    # ==========================================================================

    def test_06_update_record_requires_confirmation_with_diff(self):
        """UPDATE generates diff preview between current and proposed values."""
        with patch("app.ai.reasoning_engine.check_user_doctype_permission") as mock_perm, \
             patch("app.ai.reasoning_engine.execute_tool") as mock_exec:
            mock_perm.return_value = MagicMock(allowed=True)
            # Mock lookup of existing record
            mock_exec.return_value = {
                "success": True,
                "tool": "query_erp_resource",
                "count": 1,
                "records": [{"name": "Pak Auto Parts", "supplier_name": "Pak Auto Parts", "country": "Germany"}]
            }

            res = self.engine.process_query(
                "Update supplier Pak Auto Parts and change country to Pakistan",
                authenticated_user="Administrator",
                session_id="session_update_01"
            )

            self.assertEqual(res.get("status"), "confirmation_required")
            pending_op = res.get("data", {}).get("pending_operation", {})
            self.assertEqual(pending_op.get("operation_type"), "UPDATE")
            self.assertEqual(pending_op.get("docname"), "Pak Auto Parts")
            self.assertEqual(pending_op.get("proposed_data"), {"country": "Pakistan"})
            # Verify diff preview in text
            self.assertIn("Pakistan", res.get("response_text", ""))
            self.assertIn("Germany", res.get("response_text", ""))

    def test_07_update_ambiguous_matches_prompts_clarification(self):
        """Multiple matching records prompts user for exact identification."""
        with patch("app.ai.reasoning_engine.check_user_doctype_permission") as mock_perm, \
             patch("app.ai.reasoning_engine.execute_tool") as mock_exec:
            mock_perm.return_value = MagicMock(allowed=True)
            # Mock returning 2 matches
            mock_exec.return_value = {
                "success": True,
                "tool": "query_erp_resource",
                "count": 2,
                "records": [
                    {"name": "SUPP-001", "supplier_name": "Ahmed Motors Lahore"},
                    {"name": "SUPP-002", "supplier_name": "Ahmed Motors Karachi"}
                ]
            }

            res = self.engine.process_query(
                "Update supplier Ahmed Motors and change country to Pakistan",
                authenticated_user="Administrator",
                session_id="session_ambiguous"
            )

            self.assertEqual(res.get("status"), "ambiguous_match")
            self.assertIn("multiple", res.get("response_text", "").lower())
            self.assertTrue(
                res.get("selection_required")
                or "Ahmed Motors Lahore" in res.get("response_text", "")
            )

    # ==========================================================================
    # 4. DELETE Flow with Safety Safeguards
    # ==========================================================================

    def test_08_delete_submitted_document_prohibited(self):
        """Submitted documents (docstatus=1) cannot be deleted in ERPNext."""
        with patch("app.ai.reasoning_engine.check_user_doctype_permission") as mock_perm, \
             patch("app.ai.reasoning_engine.execute_tool") as mock_exec:
            mock_perm.return_value = MagicMock(allowed=True)
            # Mock lookup returning a submitted document
            mock_exec.return_value = {
                "success": True,
                "tool": "query_erp_resource",
                "count": 1,
                "records": [{"name": "PINV-2026-0001", "docstatus": 1, "status": "Submitted"}]
            }

            res = self.engine.process_query(
                "Delete purchase invoice PINV-2026-0001",
                authenticated_user="Administrator",
                session_id="session_del_submitted"
            )

            self.assertEqual(res.get("status"), "error")
            self.assertIn("submitted document", res.get("response_text", "").lower())
            self.assertIsNone(pending_operation_manager.get_active_operation("Administrator", "session_del_submitted"))

    def test_09_delete_draft_record_requires_confirmation_with_warning(self):
        """Deleting a draft record displays a prominent warning with consequence explanation."""
        with patch("app.ai.reasoning_engine.check_user_doctype_permission") as mock_perm, \
             patch("app.ai.reasoning_engine.execute_tool") as mock_exec:
            mock_perm.return_value = MagicMock(allowed=True)
            mock_exec.return_value = {
                "success": True,
                "tool": "query_erp_resource",
                "count": 1,
                "records": [{"name": "Test Draft Supplier", "docstatus": 0}]
            }

            res = self.engine.process_query(
                "Delete supplier Test Draft Supplier",
                authenticated_user="Administrator",
                session_id="session_del_draft"
            )

            self.assertEqual(res.get("status"), "confirmation_required")
            pending_op = res.get("data", {}).get("pending_operation", {})
            self.assertEqual(pending_op.get("operation_type"), "DELETE")
            self.assertIn("permanently remove", res.get("response_text", "").lower())

    # ==========================================================================
    # 5. Backend-Enforced Cryptographic Security
    # ==========================================================================

    def test_10_single_use_replay_protection(self):
        """Single-use confirmation: a consumed token cannot be reused (replay attack)."""
        op = pending_operation_manager.create_pending_operation(
            user_id="Administrator",
            session_id="session_sec_01",
            operation_type="create",
            module="Buying",
            doctype="Supplier",
            payload={"supplier_name": "Secure Supplier"}
        )

        # First consumption -> Success
        valid, consumed_op, msg = pending_operation_manager.validate_and_consume(
            "Administrator", "session_sec_01", op.operation_id, op.confirmation_token
        )
        self.assertTrue(valid)
        self.assertIsNotNone(consumed_op)

        # Second consumption attempt -> Replay detected!
        valid2, consumed_op2, msg2 = pending_operation_manager.validate_and_consume(
            "Administrator", "session_sec_01", op.operation_id, op.confirmation_token
        )
        self.assertFalse(valid2)
        self.assertIn("replay attack detected", msg2.lower())

    def test_11_cross_user_isolation(self):
        """User B cannot confirm an operation initiated by User A."""
        op = pending_operation_manager.create_pending_operation(
            user_id="UserA",
            session_id="session_user_a",
            operation_type="create",
            module="Buying",
            doctype="Supplier",
            payload={"supplier_name": "UserA Supplier"}
        )

        valid, consumed_op, msg = pending_operation_manager.validate_and_consume(
            "UserB", "session_user_b", op.operation_id, op.confirmation_token
        )
        self.assertFalse(valid)
        self.assertIn("belongs to another user", msg.lower())

    def test_12_cross_session_isolation(self):
        """Same user cannot confirm from a different Frappe session."""
        op = pending_operation_manager.create_pending_operation(
            user_id="Administrator",
            session_id="session_1",
            operation_type="create",
            module="Buying",
            doctype="Supplier",
            payload={"supplier_name": "Session Supplier"}
        )

        valid, consumed_op, msg = pending_operation_manager.validate_and_consume(
            "Administrator", "session_2", op.operation_id, op.confirmation_token
        )
        self.assertFalse(valid)
        self.assertIn("belongs to another session", msg.lower())

    def test_13_token_tampering_rejected(self):
        """Tampered cryptographic token is rejected."""
        op = pending_operation_manager.create_pending_operation(
            user_id="Administrator",
            session_id="session_tamper",
            operation_type="create",
            module="Buying",
            doctype="Supplier",
            payload={"supplier_name": "Tamper Test"}
        )

        bad_token = op.confirmation_token[:-4] + "ffff"
        valid, consumed_op, msg = pending_operation_manager.validate_and_consume(
            "Administrator", "session_tamper", op.operation_id, bad_token
        )
        self.assertFalse(valid)
        self.assertIn("invalid confirmation token", msg.lower())

    def test_14_expired_operation_rejected(self):
        """Expired pending operations cannot be confirmed."""
        op = pending_operation_manager.create_pending_operation(
            user_id="Administrator",
            session_id="session_expired",
            operation_type="create",
            module="Buying",
            doctype="Supplier",
            payload={"supplier_name": "Expired Test"}
        )
        # Fast-forward expiration
        op.expires_at = time.time() - 10.0

        valid, consumed_op, msg = pending_operation_manager.validate_and_consume(
            "Administrator", "session_expired", op.operation_id, op.confirmation_token
        )
        self.assertFalse(valid)
        self.assertIn("expired", msg.lower())

    # ==========================================================================
    # 6. Unrelated Queries & Non-Approval
    # ==========================================================================

    def test_15_unrelated_query_does_not_approve(self):
        """Asking an unrelated question while an operation is pending does NOT confirm it."""
        with patch("app.ai.reasoning_engine.check_user_doctype_permission") as mock_perm:
            mock_perm.return_value = MagicMock(allowed=True)
            self.engine.process_query(
                "Create a new supplier named Pending Supplier",
                authenticated_user="Administrator",
                session_id="session_unrelated"
            )

        # User asks a stock query instead of saying yes
        res = self.engine.process_query(
            "What is my identity?",
            authenticated_user="Administrator",
            session_id="session_unrelated"
        )
        # Identity query should be answered, not execute supplier creation!
        self.assertEqual(res.get("intent"), "who_am_i")
        # Operation should still be unconsumed
        op = pending_operation_manager.get_active_operation("Administrator", "session_unrelated")
        self.assertIsNotNone(op)
        self.assertFalse(op.is_consumed)

    def test_16_rbac_denial_unauthorized_guest(self):
        """Guest users are strictly denied from performing any mutation."""
        perm = check_user_doctype_permission("Guest", "Supplier", session_id="guest_sid", ptype="create")
        self.assertFalse(perm.allowed)
        self.assertIn("guest users are not authorized", perm.reason.lower())

        perm_del = check_user_doctype_permission("Guest", "Customer", session_id="guest_sid", ptype="delete")
        self.assertFalse(perm_del.allowed)


if __name__ == "__main__":
    unittest.main()
