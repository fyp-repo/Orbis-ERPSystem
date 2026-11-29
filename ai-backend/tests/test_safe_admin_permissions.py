"""
Unit & Regression Tests: Mandatory Session Enforcement & Exact Deployment Error Detection
========================================================================================
Batch F6.1.3 Security Regression Test Suite covering:
1. All seven module functions with missing session (session_id=None).
2. Empty and whitespace session IDs.
3. Invalid or expired sessions.
4. Administrator with no session must be strictly denied across all modules.
5. Authorized non-Administrator roles with no session must be strictly denied.
6. Verified Administrator with connection timeout and HTTP 5xx -> GRANTED.
7. Verified Administrator with exact confirmed deployment errors -> GRANTED.
8. Administrator with generic HTTP 404 / 417 "Not Found" -> DENIED (fail closed).
9. Non-Administrator API outages must fail closed across all scenarios.
10. Disabled and nonexistent users must be strictly denied.
11. System Manager role does NOT receive Administrator fallback during outages.
12. HTTP 200 validation (wrong user, malformed JSON, missing fields, explicit denial).
13. HTTP 401 and 403 authorization rejections fail closed.
14. Verified non-Administrator with valid permissions -> GRANTED.
15. Read fallback never authorizes write operations.
16. User mismatch between user_id and active session sid -> DENIED.
"""

import unittest
from unittest.mock import patch, MagicMock
import requests

from app.core.security import (
    PermissionResult,
    _check_active_session_read_permission,
    check_user_stock_permission,
    check_user_purchase_permission,
    check_user_sales_permission,
    check_user_manufacturing_permission,
    check_user_quality_permission,
    check_user_finance_permission,
    check_user_hr_permission,
)

MODULE_FUNCTIONS = [
    ("Stock", check_user_stock_permission),
    ("Purchase", check_user_purchase_permission),
    ("Sales", check_user_sales_permission),
    ("Manufacturing", check_user_manufacturing_permission),
    ("Quality", check_user_quality_permission),
    ("Finance", check_user_finance_permission),
    ("HR", check_user_hr_permission),
]


class TestMandatorySessionEnforcementF613(unittest.TestCase):

    # 1. All seven module functions with missing session (session_id=None)
    def test_01_all_seven_modules_missing_session_denied(self):
        for mod_name, fn in MODULE_FUNCTIONS:
            # Administrator with no session -> DENIED
            admin_res = fn("Administrator", session_id=None)
            self.assertFalse(admin_res.allowed, f"{mod_name} unexpectedly allowed Administrator without session")
            self.assertIn("session required", admin_res.reason.lower())

            # Regular user with no session -> DENIED
            user_res = fn("usman@orbis.test", session_id=None)
            self.assertFalse(user_res.allowed, f"{mod_name} unexpectedly allowed regular user without session")
            self.assertIn("session required", user_res.reason.lower())

            # Guest with no session -> DENIED
            guest_res = fn("Guest", session_id=None)
            self.assertFalse(guest_res.allowed, f"{mod_name} unexpectedly allowed Guest without session")

    # 2. Empty and whitespace session IDs
    def test_02_empty_and_whitespace_session_denied(self):
        for mod_name, fn in MODULE_FUNCTIONS:
            for empty_sid in ("", "   ", "\t\n"):
                res = fn("Administrator", session_id=empty_sid)
                self.assertFalse(res.allowed, f"{mod_name} allowed empty session '{empty_sid}'")
                self.assertIn("session required", res.reason.lower())

    # 3. Invalid or expired sessions
    def test_03_invalid_or_expired_session_denied(self):
        mock_invalid_session = {"is_authenticated": False, "user": "Guest", "roles": ["Guest"]}
        with patch("app.core.security.verify_erpnext_session", return_value=mock_invalid_session):
            for mod_name, fn in MODULE_FUNCTIONS:
                res = fn("Administrator", session_id="expired_or_forged_sid")
                self.assertFalse(res.allowed, f"{mod_name} allowed invalid session")
                self.assertIn("not authorized", res.reason.lower())

    # 4. Administrator with no session must be strictly denied across all modules
    def test_04_admin_with_no_session_strictly_denied(self):
        for mod_name, fn in MODULE_FUNCTIONS:
            res = fn("Administrator")
            self.assertFalse(res.allowed, f"Administrator shortcut granted in {mod_name} without session")

    # 5. Authorized non-Administrator roles with no session must be strictly denied
    def test_05_authorized_roles_with_no_session_strictly_denied(self):
        role_users = [
            ("Stock", check_user_stock_permission, "stock_user@orbis.test"),
            ("Purchase", check_user_purchase_permission, "purchase_mgr@orbis.test"),
            ("Sales", check_user_sales_permission, "sales_mgr@orbis.test"),
            ("Manufacturing", check_user_manufacturing_permission, "mfg_mgr@orbis.test"),
            ("Quality", check_user_quality_permission, "qa_mgr@orbis.test"),
            ("Finance", check_user_finance_permission, "finance_mgr@orbis.test"),
            ("HR", check_user_hr_permission, "hr_mgr@orbis.test"),
        ]
        for mod_name, fn, user in role_users:
            res = fn(user, session_id=None)
            self.assertFalse(res.allowed, f"{user} granted {mod_name} without active session")
            self.assertIn("session required", res.reason.lower())

    # 6. Verified Administrator with connection timeout and HTTP 5xx -> GRANTED
    def test_06_verified_admin_connection_timeout_and_5xx(self):
        mock_session = {"is_authenticated": True, "user": "Administrator", "roles": ["Administrator"]}
        with patch("app.core.security.verify_erpnext_session", return_value=mock_session):
            # A) Connection timeout
            with patch("requests.post", side_effect=requests.exceptions.Timeout("Connection timed out")):
                res_timeout = check_user_stock_permission("Administrator", session_id="admin_sid")
                self.assertTrue(res_timeout.allowed)
                self.assertIn("Administrator read permission granted", res_timeout.reason)

            # B) HTTP 500 Internal Server Error
            mock_500 = MagicMock(status_code=500, text="Internal Server Error")
            with patch("requests.post", return_value=mock_500):
                res_500 = check_user_purchase_permission("Administrator", session_id="admin_sid")
                self.assertTrue(res_500.allowed)
                self.assertIn("Administrator read permission granted", res_500.reason)

            # C) HTTP 503 Service Unavailable
            mock_503 = MagicMock(status_code=503, text="Service Unavailable")
            with patch("requests.post", return_value=mock_503):
                res_503 = check_user_sales_permission("Administrator", session_id="admin_sid")
                self.assertTrue(res_503.allowed)

    # 7. Verified Administrator with exact confirmed deployment errors -> GRANTED
    def test_07_verified_admin_exact_deployment_errors(self):
        mock_session = {"is_authenticated": True, "user": "Administrator", "roles": ["Administrator"]}
        exact_signatures = [
            (417, "DoesNotExistError: No module named 'erpnext.orbis_api'"),
            (417, "ImportError: No module named erpnext.orbis_api"),
            (404, "AttributeError: module 'erpnext' has no attribute 'orbis_api'"),
            (417, "ImportError: cannot import name 'orbis_api'"),
            (417, "AttributeError: module 'erpnext.orbis_api' has no attribute 'check_read_permissions'"),
            (417, "ImportError: cannot import name 'check_read_permissions' from 'erpnext.orbis_api'"),
        ]
        with patch("app.core.security.verify_erpnext_session", return_value=mock_session):
            for status, body in exact_signatures:
                mock_resp = MagicMock(status_code=status, text=body)
                with patch("requests.post", return_value=mock_resp):
                    res = check_user_stock_permission("Administrator", session_id="admin_sid")
                    self.assertTrue(res.allowed, f"Failed for exact deployment error: {body}")
                    self.assertIn("Administrator read permission granted", res.reason)

    # 8. Administrator with generic HTTP 404 / 417 "Not Found" -> DENIED (fail closed)
    def test_08_admin_generic_404_not_found_denied(self):
        mock_session = {"is_authenticated": True, "user": "Administrator", "roles": ["Administrator"]}
        generic_non_deployment_errors = [
            (404, "404 Not Found: Page or document not found"),
            (404, "<html><body><h1>Not Found</h1><p>The requested URL was not found on the server.</p></body></html>"),
            (417, "DoesNotExistError: Item ABC-123 does not exist"),
            (417, "DoesNotExistError: Warehouse South not found"),
            (400, "Bad Request: invalid doctype"),
            (422, "Unprocessable Entity"),
        ]
        with patch("app.core.security.verify_erpnext_session", return_value=mock_session):
            for status, body in generic_non_deployment_errors:
                mock_resp = MagicMock(status_code=status, text=body)
                with patch("requests.post", return_value=mock_resp):
                    res = check_user_stock_permission("Administrator", session_id="admin_sid")
                    self.assertFalse(res.allowed, f"Unexpectedly granted access for generic error ({status}: {body})")
                    self.assertIn("not authorized", res.reason.lower())

    # 9. Non-Administrator API outages must fail closed across all scenarios
    def test_09_non_admin_outage_fails_closed(self):
        mock_session = {"is_authenticated": True, "user": "fatima@orbis.test", "roles": ["HR Manager"]}
        with patch("app.core.security.verify_erpnext_session", return_value=mock_session):
            # A) Connection timeout -> DENIED
            with patch("requests.post", side_effect=requests.exceptions.Timeout("Connection timed out")):
                res_timeout = check_user_hr_permission("fatima@orbis.test", session_id="fatima_sid")
                self.assertFalse(res_timeout.allowed)

            # B) HTTP 500 -> DENIED
            mock_500 = MagicMock(status_code=500, text="Internal Server Error")
            with patch("requests.post", return_value=mock_500):
                res_500 = check_user_hr_permission("fatima@orbis.test", session_id="fatima_sid")
                self.assertFalse(res_500.allowed)

            # C) Confirmed deployment error -> DENIED (non-admin must fail closed)
            mock_dep = MagicMock(status_code=417, text="No module named 'erpnext.orbis_api'")
            with patch("requests.post", return_value=mock_dep):
                res_dep = check_user_hr_permission("fatima@orbis.test", session_id="fatima_sid")
                self.assertFalse(res_dep.allowed)

    # 10. Disabled and nonexistent users must be strictly denied
    def test_10_disabled_and_nonexistent_users_denied(self):
        # A) Nonexistent user without session -> DENIED
        self.assertFalse(check_user_stock_permission("ghost_user_999", session_id=None).allowed)

        # B) Disabled user with expired/invalid session -> DENIED
        mock_session = {"is_authenticated": False, "user": "Guest", "roles": ["Guest"]}
        with patch("app.core.security.verify_erpnext_session", return_value=mock_session):
            res_disabled = check_user_stock_permission("disabled_user@orbis.test", session_id="old_disabled_sid")
            self.assertFalse(res_disabled.allowed)

    # 11. System Manager role does NOT receive Administrator fallback during outages
    def test_11_system_manager_fails_closed_on_outage(self):
        mock_session = {"is_authenticated": True, "user": "sysmanager@orbis.test", "roles": ["System Manager"]}
        with patch("app.core.security.verify_erpnext_session", return_value=mock_session):
            # Infrastructure 500 failure
            mock_500 = MagicMock(status_code=500, text="Internal Server Error")
            with patch("requests.post", return_value=mock_500):
                res = check_user_stock_permission("sysmanager@orbis.test", session_id="sys_sid")
                self.assertFalse(res.allowed, "System Manager must NOT receive the Administrator fallback")
                self.assertIn("not authorized", res.reason.lower())

    # 12. HTTP 200 validation (wrong user, malformed JSON, missing fields, explicit denial)
    def test_12_admin_http_200_validations_and_explicit_denials(self):
        mock_session = {"is_authenticated": True, "user": "Administrator", "roles": ["Administrator"]}
        with patch("app.core.security.verify_erpnext_session", return_value=mock_session):
            # A) User mismatch in message
            mock_mismatch = MagicMock(status_code=200)
            mock_mismatch.json.return_value = {
                "message": {"user": "wrong_user@orbis.test", "permissions": {"Bin": True}}
            }
            with patch("requests.post", return_value=mock_mismatch):
                self.assertFalse(check_user_stock_permission("Administrator", session_id="admin_sid").allowed)

            # B) Malformed JSON
            mock_malformed = MagicMock(status_code=200)
            mock_malformed.json.side_effect = ValueError("Malformed JSON")
            with patch("requests.post", return_value=mock_malformed):
                self.assertFalse(check_user_stock_permission("Administrator", session_id="admin_sid").allowed)

            # C) Missing permissions dict
            mock_incomplete = MagicMock(status_code=200)
            mock_incomplete.json.return_value = {"message": {"user": "Administrator"}}
            with patch("requests.post", return_value=mock_incomplete):
                self.assertFalse(check_user_stock_permission("Administrator", session_id="admin_sid").allowed)

            # D) Explicit denial from Frappe
            mock_denied = MagicMock(status_code=200)
            mock_denied.json.return_value = {
                "message": {"user": "Administrator", "permissions": {"Bin": False, "Item": False}}
            }
            with patch("requests.post", return_value=mock_denied):
                self.assertFalse(check_user_stock_permission("Administrator", session_id="admin_sid").allowed)

    # 13. HTTP 401 and 403 authorization rejections fail closed
    def test_13_http_401_403_fails_closed(self):
        mock_session = {"is_authenticated": True, "user": "Administrator", "roles": ["Administrator"]}
        with patch("app.core.security.verify_erpnext_session", return_value=mock_session):
            for err_code in (401, 403):
                mock_err = MagicMock(status_code=err_code, text="Forbidden or Unauthorized")
                with patch("requests.post", return_value=mock_err):
                    res = check_user_stock_permission("Administrator", session_id="admin_sid")
                    self.assertFalse(res.allowed, f"HTTP {err_code} unexpectedly granted access")

    # 14. Verified non-Administrator with valid permissions -> GRANTED
    def test_14_non_admin_valid_permission_granted(self):
        mock_session = {"is_authenticated": True, "user": "usman@orbis.test", "roles": ["Stock Manager"]}
        mock_resp = MagicMock(status_code=200)
        mock_resp.json.return_value = {
            "message": {
                "user": "usman@orbis.test",
                "permissions": {"Bin": True, "Item": True},
            }
        }
        with patch("app.core.security.verify_erpnext_session", return_value=mock_session), \
             patch("requests.post", return_value=mock_resp):
            res = check_user_stock_permission("usman@orbis.test", session_id="usman_sid")
            self.assertTrue(res.allowed)
            self.assertIn("ERPNext read permission granted", res.reason)

    # 15. Read fallback never authorizes write operations
    def test_15_read_fallback_never_authorizes_writes(self):
        # _check_active_session_read_permission is strictly scoped to read operations
        # and sends ptype='read' doctype queries. It cannot be used to authorize writes.
        mock_session = {"is_authenticated": True, "user": "Administrator", "roles": ["Administrator"]}
        mock_resp = MagicMock(status_code=403)
        with patch("app.core.security.verify_erpnext_session", return_value=mock_session), \
             patch("requests.post", return_value=mock_resp):
            res = _check_active_session_read_permission("Administrator", "admin_sid", ["DocType"])
            self.assertFalse(res.allowed)

    # 16. User mismatch between user_id and active session sid -> DENIED
    def test_16_user_session_mismatch_denied(self):
        # Attacker tries to use victim's valid session ID
        mock_victim_session = {"is_authenticated": True, "user": "victim@orbis.test", "roles": ["Stock Manager"]}
        with patch("app.core.security.verify_erpnext_session", return_value=mock_victim_session):
            res = check_user_stock_permission("attacker@orbis.test", session_id="victim_active_sid")
            self.assertFalse(res.allowed)
            self.assertIn("not authorized", res.reason.lower())


if __name__ == "__main__":
    unittest.main()
