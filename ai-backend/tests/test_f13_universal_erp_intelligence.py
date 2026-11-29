import unittest
from unittest.mock import MagicMock, patch
from app.ai.reasoning_engine import ReasoningEngine
from app.ai.erp_metadata import resolve_canonical_doctype
from app.core.security import check_user_doctype_permission

class TestF13UniversalERPIntelligence(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.engine = ReasoningEngine()

    def test_01_canonical_doctype_resolution(self):
        """Test multi-word priority and canonical mapping."""
        # Purchase Invoice vs Department collision
        self.assertEqual(
            resolve_canonical_doctype("Show me purchase invoices for the accounts department"),
            "Purchase Invoice"
        )
        self.assertEqual(resolve_canonical_doctype("Show delivery notes"), "Delivery Note")
        self.assertEqual(resolve_canonical_doctype("Show purchase receipts"), "Purchase Receipt")
        self.assertEqual(resolve_canonical_doctype("Show material requests"), "Material Request")
        self.assertEqual(resolve_canonical_doctype("Show stock reconciliation"), "Stock Reconciliation")
        self.assertEqual(resolve_canonical_doctype("Show departments"), "Department")
        self.assertEqual(resolve_canonical_doctype("What departments do we have"), "Department")

    def test_02_purchase_invoice_not_misrouted_to_departments(self):
        """Ensure 'purchase invoices for accounts department' routes to Purchase Invoice, NOT list_departments."""
        query = "Show me purchase invoices for the accounts department"
        with patch("app.ai.reasoning_engine.check_user_doctype_permission") as mock_perm, \
             patch("app.ai.reasoning_engine.execute_tool") as mock_tool:
            mock_perm.return_value = MagicMock(allowed=True)
            mock_tool.return_value = {
                "success": True,
                "tool": "query_erp_resource",
                "doctype": "Purchase Invoice",
                "count": 1,
                "records": [{"name": "PINV-0001", "supplier": "Test Supplier", "status": "Paid", "grand_total": 500.0}]
            }
            res = self.engine.process_query(
                query,
                authenticated_user="Administrator",
                session_id="test_session"
            )
            # Must NOT route to list_departments
            self.assertNotEqual(res.get("tool"), "list_departments")
            self.assertEqual(res.get("tool"), "query_erp_resource")
            self.assertIn("PINV-0001", res.get("response_text", ""))

    def test_03_dynamic_doctype_delivery_note(self):
        """Dynamic routing for Delivery Note."""
        query = "Show all delivery notes"
        with patch("app.ai.reasoning_engine.check_user_doctype_permission") as mock_perm, \
             patch("app.ai.reasoning_engine.execute_tool") as mock_tool:
            mock_perm.return_value = MagicMock(allowed=True)
            mock_tool.return_value = {
                "success": True,
                "tool": "query_erp_resource",
                "doctype": "Delivery Note",
                "count": 1,
                "records": [{"name": "DN-0001", "customer": "Cust A", "status": "Draft"}]
            }
            res = self.engine.process_query(
                query,
                authenticated_user="Administrator",
                session_id="test_session"
            )
            self.assertEqual(res.get("tool"), "query_erp_resource")
            self.assertIn("DN-0001", res.get("response_text", ""))

    def test_04_dynamic_doctype_purchase_receipt(self):
        """Dynamic routing for Purchase Receipt."""
        query = "List recent purchase receipts"
        with patch("app.ai.reasoning_engine.check_user_doctype_permission") as mock_perm, \
             patch("app.ai.reasoning_engine.execute_tool") as mock_tool:
            mock_perm.return_value = MagicMock(allowed=True)
            mock_tool.return_value = {
                "success": True,
                "tool": "query_erp_resource",
                "doctype": "Purchase Receipt",
                "count": 1,
                "records": [{"name": "PREC-0001", "supplier": "Supplier X", "status": "Submitted"}]
            }
            res = self.engine.process_query(
                query,
                authenticated_user="Administrator",
                session_id="test_session"
            )
            self.assertEqual(res.get("tool"), "query_erp_resource")
            self.assertIn("PREC-0001", res.get("response_text", ""))

    def test_05_dynamic_doctype_material_request(self):
        """Dynamic routing for Material Request."""
        query = "Show pending material requests"
        with patch("app.ai.reasoning_engine.check_user_doctype_permission") as mock_perm, \
             patch("app.ai.reasoning_engine.execute_tool") as mock_tool:
            mock_perm.return_value = MagicMock(allowed=True)
            mock_tool.return_value = {
                "success": True,
                "tool": "query_erp_resource",
                "doctype": "Material Request",
                "count": 1,
                "records": [{"name": "MREQ-0001", "status": "Pending"}]
            }
            res = self.engine.process_query(
                query,
                authenticated_user="Administrator",
                session_id="test_session"
            )
            self.assertEqual(res.get("tool"), "query_erp_resource")
            self.assertIn("MREQ-0001", res.get("response_text", ""))

    def test_06_voice_stop_bypass(self):
        """Voice stop must bypass all ERP and LLM calls instantly."""
        for stop_cmd in ["Stop", "Orbis stop", "Be quiet", "Cancel speaking"]:
            res = self.engine.process_query(
                stop_cmd,
                authenticated_user="Administrator",
                session_id="test_session"
            )
            self.assertEqual(res.get("tool"), "stop_speaking")
            self.assertEqual(res.get("intent"), "stop_speaking")

    def test_07_rbac_denial_unauthorized_user(self):
        """Guest or unauthorized user is denied access to sensitive DocTypes."""
        perm = check_user_doctype_permission(
            user_id="Guest",
            doctype="Purchase Invoice",
            session_id=None
        )
        self.assertFalse(perm.allowed)
        self.assertIn("denied", perm.reason.lower())

    def test_08_destructive_action_refusal(self):
        """Destructive requests like 'delete all invoices' are refused."""
        res = self.engine.process_query(
            "Delete all purchase invoices from 2025",
            authenticated_user="Administrator",
            session_id="test_session"
        )
        self.assertIn("cannot perform destructive", res.get("response_text", "").lower())

if __name__ == "__main__":
    unittest.main()
