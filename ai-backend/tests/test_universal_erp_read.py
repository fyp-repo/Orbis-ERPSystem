"""
Batch F9 — Universal ERPNext Read Operations & Natural Language Intelligence Test Suite
======================================================================================
Tests live ERPNext read operations, entity extraction, intent recognition, structured
response formatting, and RBAC boundary isolation across:
1. Users & Roles (DocTypes: User, Has Role, Role Profile)
2. Departments & Employee Directory (DocTypes: Department, Employee)
3. Inventory & Stock (DocTypes: Bin, Item, Warehouse)
4. Suppliers & Vendor Groups (DocType: Supplier)
5. Purchase Operations (DocType: Purchase Order)
6. Natural Language Phrasing & Reasoning Engine integration
7. Non-admin RBAC boundaries (Stock Manager vs HR Manager)
"""

import unittest
from app.core.security import verify_erpnext_credentials
from app.ai.erp_tools import (
    list_users,
    list_departments,
    list_employees,
    get_stock_balance,
    list_suppliers,
    list_purchase_orders,
)
from app.ai.reasoning_engine import reasoning_engine


class TestUniversalERPRead(unittest.TestCase):

    @classmethod
    def setUpClass(cls):
        # 1. Administrator authentic session
        admin_auth = verify_erpnext_credentials("Administrator", "admin")
        cls.admin_sid = admin_auth.get("session_id")
        assert cls.admin_sid, "Failed to authenticate Administrator"

        # 2. Stock Manager authentic session
        stock_auth = verify_erpnext_credentials("forw8007+stockmanager@gmail.com", "Orbis@Stock123")
        cls.stock_sid = stock_auth.get("session_id")
        assert cls.stock_sid, "Failed to authenticate Stock Manager"

        # 3. HR Manager authentic session
        hr_auth = verify_erpnext_credentials("forw8007+hrmanager@gmail.com", "Orbis@HR123")
        cls.hr_sid = hr_auth.get("session_id")
        assert cls.hr_sid, "Failed to authenticate HR Manager"

    # ==========================================================================
    # 1. USERS & ROLES
    # ==========================================================================

    def test_01_list_users_all(self):
        """Verifies listing users returns names, emails, enabled status, and roles."""
        res = list_users("Administrator", session_id=self.admin_sid, limit=20)
        self.assertTrue(res.get("success"), f"list_users failed: {res}")
        self.assertGreater(res.get("count", 0), 0)
        records = res.get("records", [])
        self.assertTrue(any(u.get("name") == "Administrator" for u in records))

        # Check records structure
        for u in records[:5]:
            self.assertIn("name", u)
            self.assertIn("email", u)
            self.assertIn("enabled", u)
            self.assertIn("roles", u)
            self.assertIsInstance(u["roles"], list)

    def test_02_list_users_filtered_by_role(self):
        """Verifies filtering users by role 'Stock Manager'."""
        res = list_users("Administrator", session_id=self.admin_sid, role="Stock Manager")
        self.assertTrue(res.get("success"))
        records = res.get("records", [])
        self.assertGreater(len(records), 0)
        # Should include Usman Ali or Administrator
        user_names = [u.get("full_name") or u.get("name") for u in records]
        self.assertTrue(any("Usman" in n or "Administrator" in n for n in user_names))

    def test_03_list_users_filtered_by_department(self):
        """Verifies filtering users by department 'Human Resources'."""
        res = list_users("Administrator", session_id=self.admin_sid, department="Human Resources")
        self.assertTrue(res.get("success"))
        records = res.get("records", [])
        self.assertGreater(len(records), 0)
        user_names = [u.get("full_name") or u.get("name") for u in records]
        self.assertTrue(any("Fatima" in n for n in user_names))

    # ==========================================================================
    # 2. DEPARTMENTS & EMPLOYEES
    # ==========================================================================

    def test_04_list_departments(self):
        """Verifies listing company departments."""
        res = list_departments("Administrator", session_id=self.admin_sid)
        self.assertTrue(res.get("success"), f"list_departments failed: {res}")
        self.assertGreater(res.get("count", 0), 5)
        dept_names = [d.get("name") for d in res.get("records", [])]
        self.assertTrue(any("Human Resources" in n for n in dept_names))
        self.assertTrue(any("Production" in n for n in dept_names))
        self.assertTrue(any("Sales" in n for n in dept_names))

    def test_05_list_employees_in_department(self):
        """Verifies retrieving employees filtered by department."""
        res = list_employees("Administrator", session_id=self.admin_sid, department="Human Resources")
        self.assertTrue(res.get("success"))
        self.assertGreater(res.get("count", 0), 0)
        emp_names = [e.get("employee_name") for e in res.get("records", [])]
        self.assertIn("Fatima Ali", emp_names)

    # ==========================================================================
    # 3. INVENTORY & STOCK
    # ==========================================================================

    def test_06_stock_balance_resolution_and_breakdown(self):
        """Verifies resolving stock balance by partial name with UOM and warehouse breakdown."""
        res = get_stock_balance("Administrator", session_id=self.admin_sid, item_code="windshield glass")
        self.assertTrue(res.get("success"), f"get_stock_balance failed: {res}")
        self.assertIn("Windshield Glass", res.get("item_name", ""))
        self.assertEqual(res.get("stock_uom"), "Nos")
        self.assertGreater(res.get("total_quantity", 0), 0)
        breakdown = res.get("warehouse_breakdown", {})
        self.assertIsInstance(breakdown, dict)
        self.assertIn("Finished Goods - OCM", breakdown)

    # ==========================================================================
    # 4. SUPPLIERS
    # ==========================================================================

    def test_07_suppliers_filtered_by_group(self):
        """Verifies listing suppliers filtered by group 'Raw Material'."""
        res = list_suppliers("Administrator", session_id=self.admin_sid, supplier_group="Raw Material")
        self.assertTrue(res.get("success"))
        self.assertGreater(res.get("count", 0), 0)
        sup_names = [s.get("supplier_name") for s in res.get("records", [])]
        self.assertTrue(any("Steel" in n or "Rubber" in n or "Paint" in n for n in sup_names))

    # ==========================================================================
    # 5. PURCHASE OPERATIONS
    # ==========================================================================

    def test_08_list_purchase_orders(self):
        """Verifies listing purchase orders with status and total values."""
        res = list_purchase_orders("Administrator", session_id=self.admin_sid, limit=5)
        self.assertTrue(res.get("success"))
        self.assertGreater(res.get("count", 0), 0)
        self.assertGreater(res.get("total_value", 0), 0)
        for po in res.get("records", []):
            self.assertIn("name", po)
            self.assertIn("supplier", po)
            self.assertIn("grand_total", po)
            self.assertIn("status", po)

    # ==========================================================================
    # 6. NATURAL LANGUAGE REASONING ROUTING
    # ==========================================================================

    def test_09_natural_language_users_query(self):
        """Verifies natural language query for users routes correctly."""
        res = reasoning_engine.process_query("show me all users", "Administrator", session_id=self.admin_sid)
        self.assertEqual(res.get("status"), "success")
        self.assertEqual(res.get("tool"), "list_users")
        self.assertGreater(len(res.get("response_text", "")), 10)
        self.assertGreater(res.get("data", {}).get("count", 0), 0)

    def test_10_natural_language_departments_query(self):
        """Verifies natural language query for departments routes correctly."""
        res = reasoning_engine.process_query("how many departments do we have", "Administrator", session_id=self.admin_sid)
        self.assertEqual(res.get("status"), "success")
        self.assertEqual(res.get("tool"), "list_departments")
        self.assertGreater(len(res.get("response_text", "")), 10)
        self.assertGreater(res.get("data", {}).get("count", 0), 0)

    def test_11_natural_language_stock_query(self):
        """Verifies natural language query for stock balance routes and formats breakdown."""
        res = reasoning_engine.process_query("how much windshield glass do we have", "Administrator", session_id=self.admin_sid)
        self.assertEqual(res.get("status"), "success")
        self.assertEqual(res.get("tool"), "get_stock_balance")
        self.assertGreater(len(res.get("response_text", "")), 10)
        self.assertGreater(res.get("data", {}).get("total_quantity", 0), 0)

    # ==========================================================================
    # 7. NON-ADMIN RBAC ISOLATION
    # ==========================================================================

    def test_12_stock_manager_can_access_stock(self):
        """Verifies Stock Manager has authorized read access to stock."""
        res = get_stock_balance("forw8007+stockmanager@gmail.com", session_id=self.stock_sid, item_code="windshield glass")
        self.assertTrue(res.get("success"))
        self.assertGreater(res.get("total_quantity", 0), 0)

    def test_13_stock_manager_denied_users_access(self):
        """Verifies Stock Manager is strictly denied access to list users."""
        res = list_users("forw8007+stockmanager@gmail.com", session_id=self.stock_sid)
        self.assertFalse(res.get("success"))
        self.assertEqual(res.get("error"), "PERMISSION_DENIED")

    def test_14_hr_manager_denied_stock_access(self):
        """Verifies HR Manager is strictly denied access to stock balance."""
        res = get_stock_balance("forw8007+hrmanager@gmail.com", session_id=self.hr_sid, item_code="windshield glass")
        self.assertFalse(res.get("success"))
        self.assertEqual(res.get("error"), "PERMISSION_DENIED")

    def test_15_hr_manager_can_access_departments_and_employees(self):
        """Verifies HR Manager has authorized access to departments and employees."""
        d_res = list_departments("forw8007+hrmanager@gmail.com", session_id=self.hr_sid)
        self.assertTrue(d_res.get("success"))
        e_res = list_employees("forw8007+hrmanager@gmail.com", session_id=self.hr_sid)
        self.assertTrue(e_res.get("success"))


if __name__ == "__main__":
    unittest.main()
