"""
OrbisERP Security Module — Credential Verification & RBAC Boundary
===================================================================
Verifies ERPNext user credentials server-side during voice enrollment.
Ensures voice profiles can only be associated with genuine, enabled ERPNext accounts.
Never stores or persists ERPNext passwords.
Extracts and validates genuine Frappe session cookies (sid).
"""

import re
import json
import logging
import requests
from urllib.parse import unquote
from typing import Optional, Tuple, Dict, Any
from app.core.config import settings

logger = logging.getLogger("orbis.core.security")


def normalize_spoken_email(spoken_text: str) -> str:
    """
    Normalizes spoken email phrases into standard email format.
    E.g. 'ayesha dot tahir at gmail dot com' -> 'ayesha.tahir@gmail.com'
    Supports 'dot', 'at', 'underscore', 'hyphen' and spelled letters.
    """
    if not spoken_text:
        return ""

    cleaned = spoken_text.strip().lower()
    # Strip conversational prefixes
    cleaned = re.sub(
        r"^(my email is|my email address is|email is|my email|it is|it's|email|i am|this is)\s*",
        "",
        cleaned,
        flags=re.IGNORECASE,
    )

    # Convert spoken symbols
    replacements = [
        (r"\b(at the rate of|at the rate|at sign|at)\b", "@"),
        (r"\b(dot|period|point)\b", "."),
        (r"\b(underscore|under score)\b", "_"),
        (r"\b(hyphen|dash|minus)\b", "-"),
    ]
    for pattern, sym in replacements:
        cleaned = re.sub(pattern, sym, cleaned, flags=re.IGNORECASE)

    # Normalize whitespace around @ and dots
    parts = cleaned.split("@")
    if len(parts) == 2:
        local_part = re.sub(r"\s+", "", parts[0])
        domain_part = re.sub(r"\s+", "", parts[1])
        cleaned = f"{local_part}@{domain_part}"
    else:
        # If there is no '@' symbol, the utterance is not an email dictation.
        # Return empty string to prevent concatenating random command words.
        return ""

    return cleaned


def check_erpnext_user_exists(user_id: str) -> Dict[str, Any]:
    """
    Checks whether user_id / email exists and is active/enabled in ERPNext.
    Resolves both primary key `name` (e.g. 'Administrator') and email/username (e.g. 'forw8007@gmail.com').
    Returns: {"exists": bool, "is_enabled": bool, "full_name": Optional[str], "canonical_user_id": Optional[str]}
    """
    if not user_id:
        return {"exists": False, "is_enabled": False, "full_name": None, "canonical_user_id": None}

    headers = {"Authorization": f"token {settings.erpnext_api_key}:{settings.erpnext_api_secret}"}
    clean_id = user_id.strip()

    # 1. Direct lookup by User.name (primary key)
    try:
        url = f"{settings.erpnext_base_url}/api/resource/User/{clean_id}"
        resp = requests.get(url, headers=headers, timeout=5)
        if resp.status_code == 200:
            data = resp.json().get("data", {})
            return {
                "exists": True,
                "is_enabled": bool(data.get("enabled", 1)),
                "full_name": data.get("full_name") or clean_id,
                "canonical_user_id": data.get("name") or clean_id,
            }
    except Exception:
        pass

    # 2. Lookup by email or username
    try:
        url = f"{settings.erpnext_base_url}/api/resource/User"
        # Check by email
        params = {"filters": f'[["User","email","=","{clean_id}"]]'}
        resp = requests.get(url, headers=headers, params=params, timeout=5)
        if resp.status_code == 200:
            data_list = resp.json().get("data", [])
            if data_list:
                doc_name = data_list[0].get("name")
                doc_url = f"{settings.erpnext_base_url}/api/resource/User/{doc_name}"
                doc_resp = requests.get(doc_url, headers=headers, timeout=5)
                if doc_resp.status_code == 200:
                    data = doc_resp.json().get("data", {})
                    return {
                        "exists": True,
                        "is_enabled": bool(data.get("enabled", 1)),
                        "full_name": data.get("full_name") or doc_name,
                        "canonical_user_id": data.get("name") or doc_name,
                    }

        # Check by username
        params = {"filters": f'[["User","username","=","{clean_id}"]]'}
        resp = requests.get(url, headers=headers, params=params, timeout=5)
        if resp.status_code == 200:
            data_list = resp.json().get("data", [])
            if data_list:
                doc_name = data_list[0].get("name")
                doc_url = f"{settings.erpnext_base_url}/api/resource/User/{doc_name}"
                doc_resp = requests.get(doc_url, headers=headers, timeout=5)
                if doc_resp.status_code == 200:
                    data = doc_resp.json().get("data", {})
                    return {
                        "exists": True,
                        "is_enabled": bool(data.get("enabled", 1)),
                        "full_name": data.get("full_name") or doc_name,
                        "canonical_user_id": data.get("name") or doc_name,
                    }

        # Check by name prefix (e.g. 'sales.officer' matches 'sales.officer@orbis.test')
        if "@" not in clean_id:
            import json
            params = {"filters": json.dumps([["User", "name", "like", f"{clean_id}%"]])}
            resp = requests.get(url, headers=headers, params=params, timeout=5)
            if resp.status_code == 200:
                data_list = resp.json().get("data", [])
                if data_list:
                    doc_name = data_list[0].get("name")
                    doc_url = f"{settings.erpnext_base_url}/api/resource/User/{doc_name}"
                    doc_resp = requests.get(doc_url, headers=headers, timeout=5)
                    if doc_resp.status_code == 200:
                        data = doc_resp.json().get("data", {})
                        return {
                            "exists": True,
                            "is_enabled": bool(data.get("enabled", 1)),
                            "full_name": data.get("full_name") or doc_name,
                            "canonical_user_id": data.get("name") or doc_name,
                        }
    except Exception:
        pass

    return {"exists": False, "is_enabled": False, "full_name": None, "canonical_user_id": None}


def verify_erpnext_credentials(user_id: str, password: str) -> Dict[str, Any]:
    """
    Verifies user credentials directly against Frappe /api/method/login.
    Does NOT store the password.
    Extracts the authenticated Frappe session ID (sid).
    Resolves the canonical Frappe user ID for both emails and usernames.
    Returns validation status, session_id, user full name, and enabled state.
    """
    if not user_id or not password:
        return {"is_valid": False, "reason": "Username/email and password are required"}

    clean_id = user_id.strip()
    clean_pwd = password.strip()
    login_url = f"{settings.erpnext_base_url}/api/method/login"
    session = requests.Session()

    # Pre-resolve canonical user if input was shorthand or username
    user_info = check_erpnext_user_exists(clean_id)
    canonical_candidate = user_info.get("canonical_user_id") or clean_id

    try:
        # 1. Native Frappe Authentication (try canonical candidate first)
        resp = session.post(
            login_url,
            data={"usr": canonical_candidate, "pwd": clean_pwd},
            timeout=8,
        )

        if resp.status_code != 200 or resp.json().get("message") != "Logged In":
            # If canonical candidate failed and differs from raw input, try raw input
            if canonical_candidate != clean_id:
                resp = session.post(
                    login_url,
                    data={"usr": clean_id, "pwd": clean_pwd},
                    timeout=8,
                )

        if resp.status_code != 200 or resp.json().get("message") != "Logged In":
            return {
                "is_valid": False,
                "reason": "Invalid ERPNext username or password",
                "error_code": "AUTH_FAILED",
            }

        # Canonical Frappe user ID from response cookie or resolver (unquoted)
        raw_cookie_user = session.cookies.get("user_id")
        canonical_user = unquote(raw_cookie_user) if raw_cookie_user else resp.json().get("user_id")
        full_name = resp.json().get("full_name", user_id)
        sid = session.cookies.get("sid")

        if not canonical_user:
            user_info = check_erpnext_user_exists(user_id)
            canonical_user = user_info.get("canonical_user_id") or user_id

        # 2. Check User Status (Enabled / Active) using server-side service credentials
        user_info = check_erpnext_user_exists(canonical_user)
        if user_info["exists"] and not user_info["is_enabled"]:
            return {
                "is_valid": False,
                "reason": f"ERPNext account '{canonical_user}' is disabled. Enrollment prohibited.",
                "error_code": "ACCOUNT_DISABLED",
            }
        if user_info.get("full_name"):
            full_name = user_info["full_name"]

        return {
            "is_valid": True,
            "user_id": canonical_user,
            "login_input": user_id,
            "full_name": full_name,
            "session_id": sid,
            "reason": "ERPNext credentials and authenticated session verified",
        }

    except Exception as e:
        return {
            "is_valid": False,
            "reason": f"Failed to contact ERPNext authentication endpoint: {e}",
            "error_code": "CONNECTION_ERROR",
        }
    finally:
        session.close()


def verify_erpnext_session(sid: Optional[str]) -> Dict[str, Any]:
    """
    Validates a Frappe session ID (sid) against Frappe server.
    Ensures client requests cannot forge arbitrary ERPNext identities.
    Returns:
        dict: {"is_authenticated": bool, "user": str, "roles": list}
    """
    if not sid or not sid.strip():
        return {"is_authenticated": False, "user": "Guest", "roles": ["Guest"]}

    try:
        url = f"{settings.erpnext_base_url}/api/method/frappe.auth.get_logged_user"
        cookies = {"sid": sid.strip()}
        resp = requests.get(url, cookies=cookies, timeout=5)
        if resp.status_code == 200:
            data = resp.json()
            user = data.get("message")
            if user and user != "Guest":
                # Get actual user roles from Frappe
                roles = get_user_roles(user)
                return {
                    "is_authenticated": True,
                    "user": user,
                    "roles": roles,
                }
    except Exception:
        pass

    return {"is_authenticated": False, "user": "Guest", "roles": ["Guest"]}


def get_user_roles(user_id: str) -> list[str]:
    """Retrieves assigned Frappe roles for a user using backend API credentials."""
    if not user_id or user_id == "Guest":
        return ["Guest"]

    canonical_user = user_id
    if "@" in user_id:
        user_info = check_erpnext_user_exists(user_id)
        if user_info.get("canonical_user_id"):
            canonical_user = user_info["canonical_user_id"]

    try:
        url = f"{settings.erpnext_base_url}/api/resource/User/{canonical_user}"
        headers = {"Authorization": f"token {settings.erpnext_api_key}:{settings.erpnext_api_secret}"}
        resp = requests.get(url, headers=headers, timeout=5)
        if resp.status_code == 200:
            data = resp.json().get("data", {})
            raw_roles = data.get("roles", [])
            return [r.get("role") for r in raw_roles if isinstance(r, dict) and "role" in r]
    except Exception:
        pass

    return []


class PermissionResult:
    """Boolean-compatible result with explanatory reason."""
    def __init__(self, allowed: bool, reason: str):
        self.allowed = bool(allowed)
        self.reason = reason

    def __bool__(self):
        return self.allowed

    def __iter__(self):
        return iter((self.allowed, self.reason))

    def __repr__(self):
        return f"PermissionResult(allowed={self.allowed}, reason='{self.reason}')"


def _check_active_session_read_permission(user_id: str, session_id: Optional[str], doctypes: list[str]) -> Optional[PermissionResult]:
    """Ask Frappe's own has_permission for the logged-in user; fail closed on API errors."""
    if not session_id:
        return None
    session = verify_erpnext_session(session_id)
    if not session.get("is_authenticated") or session.get("user", "").casefold() != user_id.casefold():
        return PermissionResult(False, "Sorry, you are not authorized to perform this operation with your current ERP role.")
    try:
        response = requests.post(
            f"{settings.erpnext_base_url}/api/method/erpnext.orbis_api.check_read_permissions",
            cookies={"sid": session_id},
            json={"doctypes": doctypes},
            timeout=5,
        )
        if response.status_code != 200:
            return PermissionResult(False, "Sorry, you are not authorized to perform this operation with your current ERP role.")
        result = response.json().get("message", {})
        if result.get("user", "").casefold() != session["user"].casefold():
            return PermissionResult(False, "Sorry, you are not authorized to perform this operation with your current ERP role.")
        permissions = result.get("permissions", {})
        allowed = any(bool(permissions.get(doctype)) for doctype in doctypes)
        return PermissionResult(allowed, "ERPNext read permission granted" if allowed else "Sorry, you are not authorized to perform this operation with your current ERP role.")
    except Exception:
        logger.exception("Frappe read-permission check failed for %s", user_id)
        return PermissionResult(False, "Sorry, you are not authorized to perform this operation with your current ERP role.")


def check_user_stock_permission(user_id: str, session_id: Optional[str] = None) -> PermissionResult:
    """
    Checks if user is authorized to access Stock Balance / Warehouse info.
    Strictly prohibits Guest access.
    """
    actual = _check_active_session_read_permission(user_id, session_id, ["Bin", "Item", "Warehouse", "Stock Ledger Entry"])
    if actual is not None:
        return actual
    if not user_id or user_id == "Guest":
        return PermissionResult(False, "Access denied. User 'Guest' is not authorized to access Stock Balance.")

    canonical_user = user_id
    if "@" in user_id:
        user_info = check_erpnext_user_exists(user_id)
        if user_info.get("canonical_user_id"):
            canonical_user = user_info["canonical_user_id"]

    if canonical_user == "Administrator":
        return PermissionResult(True, "Administrator access granted")

    roles = get_user_roles(canonical_user)
    authorized_roles = {"Stock Manager", "Stock User", "Storekeeper", "System Manager"}

    if any(r in authorized_roles for r in roles):
        return PermissionResult(True, f"Authorized by role: {', '.join(set(roles) & authorized_roles)}")

    return PermissionResult(False, f"Access denied. User '{user_id}' does not have Stock Manager or Stock User roles.")


def check_user_purchase_permission(user_id: str, session_id: Optional[str] = None) -> PermissionResult:
    """
    Checks if user is authorized to access Purchase Orders / Suppliers / Invoices.
    Strictly prohibits Guest access.
    """
    actual = _check_active_session_read_permission(user_id, session_id, ["Purchase Order", "Supplier", "Purchase Invoice", "Material Request"])
    if actual is not None:
        return actual
    if not user_id or user_id == "Guest":
        return PermissionResult(False, "Access denied. User 'Guest' is not authorized to access Purchase records.")

    canonical_user = user_id
    if "@" in user_id:
        user_info = check_erpnext_user_exists(user_id)
        if user_info.get("canonical_user_id"):
            canonical_user = user_info["canonical_user_id"]

    if canonical_user == "Administrator":
        return PermissionResult(True, "Administrator access granted")

    roles = get_user_roles(canonical_user)
    authorized_roles = {"Purchase Manager", "Purchase User", "Purchase Officer", "Purchase Master Manager", "System Manager"}

    if any(r in authorized_roles for r in roles):
        return PermissionResult(True, f"Authorized by role: {', '.join(set(roles) & authorized_roles)}")

    return PermissionResult(False, f"Access denied. User '{user_id}' does not have Purchase Manager or Purchase User roles.")


def check_user_sales_permission(user_id: str, session_id: Optional[str] = None) -> PermissionResult:
    """
    Checks if user is authorized to access Sales Orders / Customers / Quotations.
    Strictly prohibits Guest access.
    """
    actual = _check_active_session_read_permission(user_id, session_id, ["Sales Order", "Customer", "Quotation", "Sales Invoice"])
    if actual is not None:
        return actual
    if not user_id or user_id == "Guest":
        return PermissionResult(False, "Access denied. User 'Guest' is not authorized to access Sales records.")

    canonical_user = user_id
    if "@" in user_id:
        user_info = check_erpnext_user_exists(user_id)
        if user_info.get("canonical_user_id"):
            canonical_user = user_info["canonical_user_id"]

    if canonical_user == "Administrator":
        return PermissionResult(True, "Administrator access granted")

    roles = get_user_roles(canonical_user)
    authorized_roles = {"Sales Manager", "Sales User", "Sales Officer", "Sales Master Manager", "System Manager"}

    if any(r in authorized_roles for r in roles):
        return PermissionResult(True, f"Authorized by role: {', '.join(set(roles) & authorized_roles)}")

    return PermissionResult(False, f"Access denied. User '{user_id}' does not have Sales Manager or Sales User roles.")


def check_user_manufacturing_permission(user_id: str, session_id: Optional[str] = None) -> PermissionResult:
    """
    Checks if user is authorized to access Work Orders / Production / BOMs / Job Cards.
    Strictly prohibits Guest access.
    """
    actual = _check_active_session_read_permission(user_id, session_id, ["Work Order", "BOM", "Job Card", "Workstation"])
    if actual is not None:
        return actual
    if not user_id or user_id == "Guest":
        return PermissionResult(False, "Access denied. User 'Guest' is not authorized to access Manufacturing records.")

    canonical_user = user_id
    if "@" in user_id:
        user_info = check_erpnext_user_exists(user_id)
        if user_info.get("canonical_user_id"):
            canonical_user = user_info["canonical_user_id"]

    if canonical_user == "Administrator":
        return PermissionResult(True, "Administrator access granted")

    roles = get_user_roles(canonical_user)
    authorized_roles = {"Manufacturing Manager", "Manufacturing User", "Production Manager", "Floor Worker", "System Manager"}

    if any(r in authorized_roles for r in roles):
        return PermissionResult(True, f"Authorized by role: {', '.join(set(roles) & authorized_roles)}")

    return PermissionResult(False, f"Access denied. User '{user_id}' does not have Manufacturing Manager or Manufacturing User roles.")


def check_user_quality_permission(user_id: str, session_id: Optional[str] = None) -> PermissionResult:
    """
    Checks if user is authorized to access Quality Inspections / Quality Criteria.
    Strictly prohibits Guest access.
    """
    actual = _check_active_session_read_permission(user_id, session_id, ["Quality Inspection", "Quality Goal"])
    if actual is not None:
        return actual
    if not user_id or user_id == "Guest":
        return PermissionResult(False, "Access denied. User 'Guest' is not authorized to access Quality records.")

    canonical_user = user_id
    if "@" in user_id:
        user_info = check_erpnext_user_exists(user_id)
        if user_info.get("canonical_user_id"):
            canonical_user = user_info["canonical_user_id"]

    if canonical_user == "Administrator":
        return PermissionResult(True, "Administrator access granted")

    roles = get_user_roles(canonical_user)
    authorized_roles = {"Quality Manager", "Quality User", "Manufacturing Manager", "Production Manager", "System Manager"}

    if any(r in authorized_roles for r in roles):
        return PermissionResult(True, f"Authorized by role: {', '.join(set(roles) & authorized_roles)}")

    return PermissionResult(False, f"Access denied. User '{user_id}' does not have Quality Manager roles.")


def check_user_finance_permission(user_id: str, session_id: Optional[str] = None) -> PermissionResult:
    """
    Checks if user is authorized to access Invoices / Payments / Financial Statements.
    Strictly prohibits Guest access.
    """
    actual = _check_active_session_read_permission(user_id, session_id, ["Sales Invoice", "Purchase Invoice", "Payment Entry", "Journal Entry"])
    if actual is not None:
        return actual
    if not user_id or user_id == "Guest":
        return PermissionResult(False, "Access denied. User 'Guest' is not authorized to access Finance records.")

    canonical_user = user_id
    if "@" in user_id:
        user_info = check_erpnext_user_exists(user_id)
        if user_info.get("canonical_user_id"):
            canonical_user = user_info["canonical_user_id"]

    if canonical_user == "Administrator":
        return PermissionResult(True, "Administrator access granted")

    roles = get_user_roles(canonical_user)
    authorized_roles = {"Accounts Manager", "Accounts User", "Finance Officer", "Auditor", "System Manager"}

    if any(r in authorized_roles for r in roles):
        return PermissionResult(True, f"Authorized by role: {', '.join(set(roles) & authorized_roles)}")

    return PermissionResult(False, f"Access denied. User '{user_id}' does not have Accounts Manager or Accounts User roles.")


def check_user_hr_permission(user_id: str, session_id: Optional[str] = None) -> PermissionResult:
    """
    Checks if user is authorized to access Employees / Attendance / Leaves.
    Strictly prohibits Guest access.
    """
    actual = _check_active_session_read_permission(user_id, session_id, ["Employee", "Attendance", "Leave Application"])
    if actual is not None:
        return actual
    if not user_id or user_id == "Guest":
        return PermissionResult(False, "Access denied. User 'Guest' is not authorized to access HR records.")

    canonical_user = user_id
    if "@" in user_id:
        user_info = check_erpnext_user_exists(user_id)
        if user_info.get("canonical_user_id"):
            canonical_user = user_info["canonical_user_id"]

    if canonical_user == "Administrator":
        return PermissionResult(True, "Administrator access granted")

    roles = get_user_roles(canonical_user)
    authorized_roles = {"HR Manager", "HR User", "System Manager"}

    if any(r in authorized_roles for r in roles):
        return PermissionResult(True, f"Authorized by role: {', '.join(set(roles) & authorized_roles)}")

    return PermissionResult(False, f"Access denied. User '{user_id}' does not have HR Manager or HR User roles.")


def get_user_department_summary(user_id: str, session_id: Optional[str] = None) -> Dict[str, Any]:
    """
    Returns structured identity, department, roles, authorized modules, and available operations.
    Used by ORB for voice welcome announcement and UI badge rendering.
    """
    if not user_id or user_id == "Guest":
        return {
            "canonical_user_id": "Guest",
            "username": "Guest",
            "employee_id": None,
            "full_name": "Guest",
            "department": "Unauthenticated",
            "roles": ["Guest"],
            "authorized_modules": [],
            "available_operations": [],
            "description": "Guest user with no authorized operations."
        }

    user_info = check_erpnext_user_exists(user_id)
    canonical = user_info.get("canonical_user_id") or user_id
    full_name = user_info.get("full_name") or canonical
    roles = get_user_roles(canonical)
    active_roles = [r for r in roles if r not in ("All", "Guest", "Blogger", "Customer", "Supplier")]

    employee_id = None
    employee_department = None
    if session_id:
        try:
            response = requests.get(
                f"{settings.erpnext_base_url}/api/resource/Employee",
                cookies={"sid": session_id},
                params={
                    "filters": json.dumps([["Employee", "user_id", "=", canonical]]),
                    "fields": json.dumps(["name", "department"]),
                    "limit_page_length": 1,
                },
                timeout=5,
            )
            if response.status_code == 200:
                employees = response.json().get("data", [])
                if employees:
                    employee_id = employees[0].get("name")
                    employee_department = employees[0].get("department")
        except Exception:
            logger.debug("Current user's linked Employee record was not available", exc_info=True)

    authorized_modules = []
    available_ops = []
    primary_dept = "General Operations"

    if canonical == "Administrator" or "System Manager" in roles:
        primary_dept = "System Administration"
        authorized_modules = [
            "Sales", "Purchase", "Stock", "Manufacturing", "Quality Management", "Accounts & Finance", "Human Resources"
        ]
        available_ops = [
            "Inspect stock balances & warehouse inventory",
            "Manage purchase orders & supplier catalogs",
            "Review sales orders & customer accounts",
            "Monitor work orders & production status",
            "Audit financial statements & invoices",
            "Oversee employee attendance & directory",
            "Full system configuration & administrative control"
        ]
    else:
        # Determine dominant primary department based on active roles
        role_set = set(roles)
        if role_set & {"Quality Manager", "Quality User"}:
            primary_dept = "Quality Management"
        elif role_set & {"Purchase Manager", "Purchase Officer", "Purchase User", "Purchase Master Manager"}:
            primary_dept = "Procurement & Purchase"
        elif role_set & {"Stock Manager", "Storekeeper", "Stock User"}:
            primary_dept = "Stock & Inventory"
        elif role_set & {"Production Manager", "Manufacturing Manager", "Floor Worker", "Manufacturing User"}:
            primary_dept = "Manufacturing & Production"
        elif role_set & {"HR Manager", "HR User"}:
            primary_dept = "Human Resources"
        elif role_set & {"Finance Officer", "Accounts Manager", "Accounts User", "Auditor"}:
            primary_dept = "Finance & Accounts"
        elif role_set & {"Sales Manager", "Sales Officer", "Sales User", "Sales Master Manager"}:
            primary_dept = "Sales & Distribution"

        # Evaluate module permissions and accumulate authorized operations
        if check_user_sales_permission(canonical, session_id).allowed:
            authorized_modules.append("Sales")
            available_ops.extend(["List sales orders", "Check customer accounts", "View quotations"])

        if check_user_purchase_permission(canonical, session_id).allowed:
            authorized_modules.append("Purchase")
            available_ops.extend(["List purchase orders", "Inspect supplier details", "Check pending invoices"])

        if check_user_stock_permission(canonical, session_id).allowed:
            authorized_modules.append("Stock")
            available_ops.extend(["Check stock balance", "Warehouse inventory inspection", "Search automotive parts"])

        if check_user_manufacturing_permission(canonical, session_id).allowed:
            authorized_modules.append("Manufacturing")
            available_ops.extend(["Track work orders", "Monitor production status", "Inspect bills of materials"])

        if check_user_quality_permission(canonical, session_id).allowed:
            authorized_modules.append("Quality")
            available_ops.extend(["Inspect quality inspection records", "Review QA criteria"])

        if check_user_finance_permission(canonical, session_id).allowed:
            authorized_modules.append("Finance")
            available_ops.extend(["Review sales invoices", "Check payment entries", "Summarize total revenue"])

        if check_user_hr_permission(canonical, session_id).allowed:
            authorized_modules.append("Human Resources")
            available_ops.extend(["View employee directory", "Check employee attendance"])

    return {
        "canonical_user_id": canonical,
        "username": canonical,
        "employee_id": employee_id,
        "full_name": full_name,
        "department": employee_department or primary_dept,
        "roles": active_roles if active_roles else ["User"],
        "authorized_modules": authorized_modules,
        "available_operations": available_ops,
        "description": f"{full_name} is assigned to {primary_dept} with authorized access to: {', '.join(authorized_modules) if authorized_modules else 'None'}."
    }


def restore_erpnext_session(user_id: str) -> Optional[str]:
    """
    Restores an authentic Frappe user session for an authorized user via the Orbis API extension.
    Uses backend administrator service credentials to invoke restore_user_session.
    Returns:
        Optional[str]: New valid session ID (sid), or None if restoration fails.
    """
    if not user_id or user_id == "Guest":
        return None

    try:
        url = f"{settings.erpnext_base_url}/api/method/erpnext.orbis_api.restore_user_session"
        headers = {
            "Authorization": f"token {settings.erpnext_api_key}:{settings.erpnext_api_secret}",
            "Content-Type": "application/json",
        }
        resp = requests.post(url, headers=headers, json={"user_id": user_id}, timeout=5)
        if resp.status_code == 200:
            data = resp.json().get("message", {})
            sid = data.get("session_id")
            if sid:
                return str(sid).strip()
    except Exception as e:
        logger.warning(f"Failed to restore ERPNext session for '{user_id}': {e}")

    return None


def resolve_active_user_session(user_id: str, client_sid: Optional[str] = None) -> Optional[str]:
    """
    Validates and resolves a legitimate Frappe session (sid) for the user.
    Never trusts client-supplied sid unless validated against Frappe get_logged_user.
    Never uses a shared Administrator API token to bypass user-level permissions.
    Automatically maintains and restores authorized sessions so users do not repeat login.
    """
    if not user_id or user_id == "Guest":
        return None

    canonical = check_erpnext_user_exists(user_id).get("canonical_user_id", user_id)
    from app.voice.speaker_verifier import DB_PATH
    db_path = DB_PATH

    # 1. If client provided a session ID, verify it strictly belongs to user_id
    if client_sid and client_sid.strip():
        sess_check = verify_erpnext_session(client_sid)
        if sess_check["is_authenticated"]:
            logged_user = sess_check["user"]
            if logged_user.casefold() in {user_id.casefold(), canonical.casefold()}:
                # Update DB with active client session
                try:
                    if db_path.exists():
                        with sqlite3.connect(db_path) as conn:
                            conn.cursor().execute(
                                "UPDATE voice_profiles SET session_id = ? WHERE (lower(user_id) = lower(?) OR lower(user_id) = lower(?)) AND is_active = 1",
                                (client_sid.strip(), user_id, canonical),
                            )
                            conn.commit()
                except Exception:
                    pass
                return client_sid.strip()

    # 2. Check stored session from voice_profiles.db
    try:
        if db_path.exists():
            with sqlite3.connect(db_path) as conn:
                cursor = conn.cursor()
                cursor.execute(
                    "SELECT session_id FROM voice_profiles WHERE (lower(user_id) = lower(?) OR lower(user_id) = lower(?)) AND is_active = 1",
                    (user_id, canonical),
                )
                row = cursor.fetchone()
                if row and row[0]:
                    stored_sid = row[0]
                    sess_check = verify_erpnext_session(stored_sid)
                    if sess_check["is_authenticated"]:
                        logged_user = sess_check["user"]
                        if logged_user.casefold() in {user_id.casefold(), canonical.casefold()}:
                            return stored_sid
    except Exception:
        pass

    # 3. Session missing or expired: restore genuine session via Frappe backend API
    restored_sid = restore_erpnext_session(canonical)
    if restored_sid:
        try:
            if db_path.exists():
                with sqlite3.connect(db_path) as conn:
                    cursor = conn.cursor()
                    cursor.execute(
                        "UPDATE voice_profiles SET session_id = ? WHERE (lower(user_id) = lower(?) OR lower(user_id) = lower(?)) AND is_active = 1",
                        (restored_sid, user_id, canonical),
                    )
                    conn.commit()
        except Exception:
            pass
        return restored_sid

    return None
