import unittest
from unittest.mock import patch, MagicMock
from app.ai.crud_parser import extract_field_assignments
from app.ai.reasoning_engine import ReasoningEngine
from app.ai.conversation_manager import conversation_manager
from app.ai.pending_operations import pending_operation_manager


class TestF1422AccessibleCRUD(unittest.TestCase):
    def setUp(self):
        self.engine = ReasoningEngine()
        conversation_manager.clear_session("Administrator", "test_sess_f1422")
        conversation_manager.clear_session("hr.manager@orbis.test", "test_sess_hr")
        conversation_manager.clear_session("purchase.officer@orbis.test", "test_sess_purch")
        pending_operation_manager.cancel_active_operation("Administrator", "test_sess_f1422")
        pending_operation_manager.cancel_active_operation("hr.manager@orbis.test", "test_sess_hr")
        pending_operation_manager.cancel_active_operation("purchase.officer@orbis.test", "test_sess_purch")

    def test_01_dynamic_multi_field_extraction_employee_and_supplier(self):
        emp_fields = extract_field_assignments("First name is Ali, gender is male", "Employee")
        self.assertEqual(emp_fields.get("first_name"), "Ali")
        self.assertEqual(emp_fields.get("gender"), "Male")

        supp_fields = extract_field_assignments(
            "Set supplier name to Delta Supplies and supplier type to Company", "Supplier"
        )
        self.assertEqual(supp_fields.get("supplier_name"), "Delta Supplies")
        self.assertEqual(supp_fields.get("supplier_type"), "Company")

    def test_02_hands_free_create_multi_turn_correction_and_navigation(self):
        with patch("app.ai.reasoning_engine.check_user_doctype_permission") as mock_perm:
            mock_perm.return_value = MagicMock(allowed=True)

            # 1. Start Employee creation
            res1 = self.engine.process_query(
                "Create a new employee",
                authenticated_user="hr.manager@orbis.test",
                session_id="test_sess_hr",
            )
            self.assertTrue(res1.get("form_required"))
            self.assertEqual(res1["form_data"]["doctype"], "Employee")

            # 2. Multi-field utterance
            res2 = self.engine.process_query(
                "First name is Ali, gender is male",
                authenticated_user="hr.manager@orbis.test",
                session_id="test_sess_hr",
            )
            self.assertTrue(res2.get("form_required"))
            self.assertEqual(res2["form_data"]["prefilled"].get("first_name"), "Ali")
            self.assertEqual(res2["form_data"]["prefilled"].get("gender"), "Male")
            self.assertIn("Ali", res2.get("response_text", ""))

            # 3. Unrelated conversation must NOT populate fields
            res_unrel = self.engine.process_query(
                "What is the weather today?",
                authenticated_user="hr.manager@orbis.test",
                session_id="test_sess_hr",
            )
            self.assertTrue(res_unrel.get("form_required"))
            self.assertEqual(res_unrel["form_data"]["prefilled"].get("first_name"), "Ali")
            self.assertNotIn("weather", str(res_unrel["form_data"]["prefilled"]).lower())

            # 4. Voice correction
            res3 = self.engine.process_query(
                "Change first name to Tariq",
                authenticated_user="hr.manager@orbis.test",
                session_id="test_sess_hr",
            )
            self.assertTrue(res3.get("form_required"))
            self.assertEqual(res3["form_data"]["prefilled"].get("first_name"), "Tariq")

            # 5. Continue with missing fields -> must keep form open and explain missing
            res_cont_early = self.engine.process_query(
                "Continue",
                authenticated_user="hr.manager@orbis.test",
                session_id="test_sess_hr",
            )
            self.assertTrue(res_cont_early.get("form_required"))
            self.assertFalse(res_cont_early.get("confirmation_required", False))
            self.assertIn("cannot continue", res_cont_early.get("response_text", "").lower())

            # 6. Complete remaining mandatory fields -> asks whether to change anything
            res_complete = self.engine.process_query(
                "Date of birth is 1992-03-10, date of joining is 2024-05-01, company is Orbis",
                authenticated_user="hr.manager@orbis.test",
                session_id="test_sess_hr",
            )
            self.assertTrue(res_complete.get("form_required"))
            self.assertIn("change anything", res_complete.get("response_text", "").lower())

            # User says "No" then "Continue" -> advances to Stage 2 Confirmation
            self.engine.process_query("No", authenticated_user="hr.manager@orbis.test", session_id="test_sess_hr")
            res_confirm = self.engine.process_query("Continue", authenticated_user="hr.manager@orbis.test", session_id="test_sess_hr")
            self.assertTrue(res_confirm.get("confirmation_required"))
            self.assertEqual(res_confirm["pending_operation"]["proposed_data"].get("first_name"), "Tariq")

            # 7. Cancel at confirmation prevents mutation
            res_cancel = self.engine.process_query(
                "Cancel",
                authenticated_user="hr.manager@orbis.test",
                session_id="test_sess_hr",
            )
            self.assertEqual(res_cancel.get("status"), "cancelled")
            self.assertIsNone(
                pending_operation_manager.get_active_operation("hr.manager@orbis.test", "test_sess_hr")
            )

    def test_03_update_draft_and_disambiguation_selection(self):
        with patch("app.ai.reasoning_engine.check_user_doctype_permission") as mock_perm, \
             patch("app.ai.reasoning_engine.execute_tool") as mock_exec:
            mock_perm.return_value = MagicMock(allowed=True)
            mock_exec.return_value = {
                "success": True,
                "records": [
                    {"name": "SUPP-001", "supplier_name": "Apex Lahore", "supplier_type": "Company"},
                    {"name": "SUPP-002", "supplier_name": "Apex Karachi", "supplier_type": "Company"},
                ],
            }

            # 1. Ambiguous update triggers selection
            res1 = self.engine.process_query(
                "Update supplier Apex",
                authenticated_user="purchase.officer@orbis.test",
                session_id="test_sess_purch",
            )
            self.assertTrue(res1.get("selection_required"))

            # 2. Voice selection by number ("2") resolves to SUPP-002 and opens update form
            res2 = self.engine.process_query(
                "2",
                authenticated_user="purchase.officer@orbis.test",
                session_id="test_sess_purch",
            )
            self.assertTrue(res2.get("form_required"))
            self.assertEqual(res2["form_data"]["docname"], "SUPP-002")
            self.assertEqual(res2["form_data"]["operation"], "update")

            # 3. Speak field update & continue -> confirmation with diff
            res3 = self.engine.process_query(
                "Set supplier type to Individual",
                authenticated_user="purchase.officer@orbis.test",
                session_id="test_sess_purch",
            )
            self.assertTrue(res3.get("form_required"))

            res4 = self.engine.process_query(
                "Continue",
                authenticated_user="purchase.officer@orbis.test",
                session_id="test_sess_purch",
            )
            self.assertTrue(res4.get("confirmation_required"))
            self.assertEqual(res4["pending_operation"]["docname"], "SUPP-002")
            self.assertIn("supplier_type", res4["pending_operation"]["changes"])


if __name__ == "__main__":
    unittest.main()
