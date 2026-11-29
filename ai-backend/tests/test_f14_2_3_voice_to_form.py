import unittest
from unittest.mock import patch, MagicMock
from app.ai.reasoning_engine import ReasoningEngine
from app.ai.conversation_manager import conversation_manager
from app.ai.pending_operations import pending_operation_manager


class TestF1423VoiceToFormFlow(unittest.TestCase):
    def setUp(self):
        self.engine = ReasoningEngine()
        self.user = "Administrator"
        self.session_id = "test_f14_2_3_session"
        s = conversation_manager.get_or_create_session(self.session_id, self.user)
        s.clear()
        with pending_operation_manager._lock:
            pending_operation_manager._operations.clear()
            pending_operation_manager._user_active_ops.clear()

    def tearDown(self):
        s = conversation_manager.get_or_create_session(self.session_id, self.user)
        s.clear()
        with pending_operation_manager._lock:
            pending_operation_manager._operations.clear()
            pending_operation_manager._user_active_ops.clear()

    def test_01_sequential_voice_guided_creation_flow(self):
        # Turn 1: Initiate CREATE employee
        r1 = self.engine.process_query("Create a new employee", authenticated_user=self.user, session_id=self.session_id)
        self.assertTrue(r1.get("form_required"))
        self.assertIn("What is the First Name", r1.get("response_text", ""))

        # Turn 2: User provides First Name naturally ("Ayesha")
        # Must NOT trigger ERP search for Ayesha!
        r2 = self.engine.process_query("Ayesha", authenticated_user=self.user, session_id=self.session_id)
        self.assertTrue(r2.get("form_required"))
        self.assertNotEqual(r2.get("intent"), "search_erp_resource")
        # Pre-filled should now contain first_name: Ayesha
        s = conversation_manager.get_or_create_session(self.session_id, self.user)
        draft = s.get_active_draft()
        self.assertIsNotNone(draft)
        self.assertEqual(draft["partial_payload"].get("first_name"), "Ayesha")
        self.assertIn("Gender", r2.get("response_text", ""))

        # Turn 3: User provides Gender
        r3 = self.engine.process_query("Female", authenticated_user=self.user, session_id=self.session_id)
        self.assertTrue(r3.get("form_required"))
        self.assertEqual(s.get_active_draft()["partial_payload"].get("gender"), "Female")
        self.assertIn("Date of Birth", r3.get("response_text", ""))

        # Turn 4: User provides Date of Birth
        r4 = self.engine.process_query("1995-05-12", authenticated_user=self.user, session_id=self.session_id)
        self.assertTrue(r4.get("form_required"))
        self.assertEqual(s.get_active_draft()["partial_payload"].get("date_of_birth"), "1995-05-12")
        self.assertIn("Date of Joining", r4.get("response_text", ""))

        # Turn 5: User provides Date of Joining
        r5 = self.engine.process_query("2023-01-01", authenticated_user=self.user, session_id=self.session_id)
        self.assertTrue(r5.get("form_required"))
        self.assertEqual(s.get_active_draft()["partial_payload"].get("date_of_joining"), "2023-01-01")
        self.assertIn("Company", r5.get("response_text", ""))

        # Turn 6: User provides Company -> All required fields now complete!
        r6 = self.engine.process_query("Orbis Car Manufacturing", authenticated_user=self.user, session_id=self.session_id)
        self.assertTrue(r6.get("form_required"))
        self.assertIn("Would you like to change anything", r6.get("response_text", ""))
        self.assertEqual(s.get_active_draft().get("mode"), "ask_change")

        # Turn 7: User says "No"
        r7 = self.engine.process_query("No", authenticated_user=self.user, session_id=self.session_id)
        self.assertTrue(r7.get("form_required"))
        self.assertIn("continue", r7.get("response_text", "").lower())
        self.assertEqual(s.get_active_draft().get("mode"), "ask_continue")

        # Turn 8: User says "Continue" -> Proceeds to Stage 2 Confirmation!
        r8 = self.engine.process_query("Continue", authenticated_user=self.user, session_id=self.session_id)
        self.assertFalse(r8.get("form_required"))
        self.assertTrue(r8.get("confirmation_required"))
        self.assertIsNotNone(r8.get("pending_operation"))
        proposed = r8["pending_operation"]["proposed_data"]
        self.assertEqual(proposed.get("first_name"), "Ayesha")
        self.assertEqual(proposed.get("gender"), "Female")
        self.assertEqual(proposed.get("date_of_birth"), "1995-05-12")

    def test_02_spoken_correction_during_form_flow(self):
        # Initiate CREATE supplier
        r1 = self.engine.process_query("Create a new supplier", authenticated_user=self.user, session_id=self.session_id)
        self.assertTrue(r1.get("form_required"))

        # User provides supplier name "Delta Parts"
        r2 = self.engine.process_query("The supplier name is Delta Parts", authenticated_user=self.user, session_id=self.session_id)
        self.assertTrue(r2.get("form_required"))
        # All required fields complete for supplier (supplier_name provided, type/group have defaults)
        self.assertIn("Would you like to change anything", r2.get("response_text", ""))

        # User says "Yes" to change something
        r3 = self.engine.process_query("Yes", authenticated_user=self.user, session_id=self.session_id)
        self.assertIn("Which field", r3.get("response_text", ""))

        # User specifies "Supplier Name"
        r4 = self.engine.process_query("Supplier name", authenticated_user=self.user, session_id=self.session_id)
        self.assertIn("new value for Supplier Name", r4.get("response_text", ""))

        # User provides new value "Apex Auto Components"
        r5 = self.engine.process_query("Apex Auto Components", authenticated_user=self.user, session_id=self.session_id)
        self.assertIn("Updated Supplier Name to Apex Auto Components", r5.get("response_text", ""))
        self.assertIn("anything else", r5.get("response_text", ""))

        # User says "No"
        r6 = self.engine.process_query("No", authenticated_user=self.user, session_id=self.session_id)
        self.assertIn("continue", r6.get("response_text", "").lower())

        # User says "Continue" -> Stage 2 Confirmation has the corrected name!
        r7 = self.engine.process_query("Continue", authenticated_user=self.user, session_id=self.session_id)
        self.assertTrue(r7.get("confirmation_required"))
        self.assertEqual(r7["pending_operation"]["proposed_data"].get("supplier_name"), "Apex Auto Components")

    def test_03_cancel_discards_active_draft_without_mutation(self):
        self.engine.process_query("Create a new employee", authenticated_user=self.user, session_id=self.session_id)
        s = conversation_manager.get_or_create_session(self.session_id, self.user)
        self.assertIsNotNone(s.get_active_draft())

        # Spoken cancel
        r_cancel = self.engine.process_query("Cancel", authenticated_user=self.user, session_id=self.session_id)
        self.assertEqual(r_cancel.get("status"), "cancelled")
        self.assertFalse(r_cancel.get("form_required"))
        self.assertFalse(r_cancel.get("confirmation_required"))
        self.assertIsNone(s.get_active_draft())
        self.assertIsNone(pending_operation_manager.get_active_operation(self.user, self.session_id))

    def test_04_normal_erp_queries_work_when_no_active_draft(self):
        s = conversation_manager.get_or_create_session(self.session_id, self.user)
        self.assertIsNone(s.get_active_draft())

        with patch("app.ai.reasoning_engine.check_user_stock_permission") as mock_perm, \
             patch("app.ai.reasoning_engine.execute_tool") as mock_tool:
            mock_perm.return_value = MagicMock(allowed=True)
            mock_tool.return_value = {"success": True, "balance": 45, "uom": "Nos"}
            r = self.engine.process_query("Check stock balance for Windshield Glass", authenticated_user=self.user, session_id=self.session_id)
            self.assertEqual(r.get("status"), "success")


if __name__ == "__main__":
    unittest.main()
