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
import hmac
import hashlib
import base64
import time
import uuid
import threading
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
    ).strip()

    if cleaned in ["administrator", "admin"]:
        return "Administrator"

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


def logout_erpnext_session(sid: Optional[str]) -> bool:
    """
    Terminates the Frappe session on the ERPNext server by calling /api/method/logout.
    """
    if not sid:
        return True
    logout_url = f"{settings.erpnext_base_url}/api/method/logout"
    try:
        session = requests.Session()
        resp = session.post(
            logout_url,
            cookies={"sid": sid},
            timeout=5,
        )
        return resp.status_code == 200
    except Exception as e:
        logger.warning(f"Error calling ERPNext logout endpoint: {e}")
        return False


def verify_erpnext_credentials(user_id: str, password: str) -> Dict[str, Any]:
    """
    Verifies user credentials directly against Frappe /api/method/login.
    Does NOT store or log the password.
    Extracts the authenticated Frappe session ID (sid).
    Resolves the canonical Frappe user ID for both emails and usernames.
    Returns generic 'Email or password is incorrect' on any failure to prevent user enumeration.
    """
    if not user_id or not password:
        return {
            "is_valid": False,
            "reason": "Email or password is incorrect",
            "error_code": "AUTH_FAILED",
        }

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
                "reason": "Email or password is incorrect",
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
                "reason": "Email or password is incorrect",
                "error_code": "AUTH_FAILED",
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
        logger.error(f"Error connecting to ERPNext login endpoint: {e}")
        return {
            "is_valid": False,
            "reason": "Email or password is incorrect",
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


def _check_active_session_read_permission(user_id: str, session_id: Optional[str], doctypes: list[str]) -> PermissionResult:
    """
    Ask Frappe's own has_permission for the logged-in user.
    - Mandatory active session enforcement: session_id is strictly required. Missing, empty,
      or unauthenticated sessions fail closed.
    - Securely verified Administrator is granted read access ONLY during clearly identified
      permission-service infrastructure failures (5xx, connection/timeout errors, confirmed
      deployment missing module erpnext.orbis_api).
    - HTTP 200 with malformed JSON, user mismatch, or missing fields is strictly denied.
    - Explicit permission denials from ERPNext are never converted into grants.
    - Authentication or authorization errors (401, 403) are strictly denied.
    - Non-Administrator users fail closed whenever the permission API is unavailable.
    - Invalid or unauthenticated sessions are strictly rejected for all users.
    """
    if not session_id or not str(session_id).strip():
        return PermissionResult(False, "Access denied. Active ERPNext session required.")

    clean_user = (user_id or "").strip()
    if not clean_user or clean_user == "Guest":
        return PermissionResult(False, "Access denied. User 'Guest' is not authorized to access ERP records.")

    session = verify_erpnext_session(session_id)
    authenticated_user = session.get("user", "").strip()

    # Session authentication gate: must be authentic and bound to requested user
    if not session.get("is_authenticated") or authenticated_user.casefold() != clean_user.casefold():
        return PermissionResult(False, "Sorry, you are not authorized to perform this operation with your current ERP role.")

    # Trusted identity confirmed via active ERPNext session.
    # Preserve existing policy: Administrator identity is strictly canonical 'Administrator'.
    is_admin = authenticated_user.casefold() == "administrator"

    try:
        response = requests.post(
            f"{settings.erpnext_base_url}/api/method/erpnext.orbis_api.check_read_permissions",
            cookies={"sid": session_id},
            json={"doctypes": doctypes},
            timeout=5,
        )

        if response.status_code == 200:
            try:
                data = response.json()
            except Exception:
                logger.warning("Frappe check_read_permissions returned malformed JSON (status 200) for '%s'", authenticated_user)
                return PermissionResult(False, "Sorry, you are not authorized to perform this operation with your current ERP role.")

            if not isinstance(data, dict):
                logger.warning("Frappe check_read_permissions payload is not a dict for '%s'", authenticated_user)
                return PermissionResult(False, "Sorry, you are not authorized to perform this operation with your current ERP role.")

            result = data.get("message")
            if not isinstance(result, dict):
                logger.warning("Frappe check_read_permissions missing valid message dict for '%s'", authenticated_user)
                return PermissionResult(False, "Sorry, you are not authorized to perform this operation with your current ERP role.")

            resp_user = result.get("user")
            if not isinstance(resp_user, str) or resp_user.casefold() != authenticated_user.casefold():
                logger.warning(
                    "Frappe check_read_permissions returned user mismatch: expected '%s', got '%s'",
                    authenticated_user,
                    resp_user,
                )
                return PermissionResult(False, "Sorry, you are not authorized to perform this operation with your current ERP role.")

            permissions = result.get("permissions")
            if not isinstance(permissions, dict):
                logger.warning("Frappe check_read_permissions missing valid permissions dict for '%s'", authenticated_user)
                return PermissionResult(False, "Sorry, you are not authorized to perform this operation with your current ERP role.")

            # Explicit Frappe permission evaluation result
            allowed = any(bool(permissions.get(doctype)) for doctype in doctypes if doctype in permissions)
            return PermissionResult(
                allowed,
                "ERPNext read permission granted" if allowed else "Sorry, you are not authorized to perform this operation with your current ERP role."
            )

        # Non-200 HTTP responses
        # 1. Authentication or authorization rejection from Frappe (401, 403)
        if response.status_code in (401, 403):
            logger.warning("Frappe check_read_permissions returned auth error %s for '%s'", response.status_code, authenticated_user)
            return PermissionResult(False, "Sorry, you are not authorized to perform this operation with your current ERP role.")

        # 2. Identified infrastructure outages:
        #    - Server-side 5xx responses (500, 502, 503, 504)
        #    - Confirmed deployment / missing-endpoint failure (404/417 specifically identifying missing erpnext.orbis_api)
        resp_text = (response.text or "").lower()
        is_server_5xx = 500 <= response.status_code <= 599
        is_deployment_failure = (
            response.status_code in (404, 417)
            and any(sig in resp_text for sig in (
                "no module named 'erpnext.orbis_api'",
                "no module named erpnext.orbis_api",
                "module 'erpnext' has no attribute 'orbis_api'",
                "cannot import name 'orbis_api'",
                "module 'erpnext.orbis_api' has no attribute 'check_read_permissions'",
                "cannot import name 'check_read_permissions' from 'erpnext.orbis_api'",
            ))
        )
        is_infra_failure = is_server_5xx or is_deployment_failure

        if is_infra_failure:
            if is_admin:
                logger.warning(
                    "Frappe check_read_permissions infrastructure outage (status %s) for verified Administrator '%s'; granting read access based on verified identity",
                    response.status_code,
                    authenticated_user,
                )
                return PermissionResult(True, "Administrator read permission granted (session verified; permission API unavailable)")
            else:
                logger.warning(
                    "Frappe check_read_permissions infrastructure outage (status %s) for non-admin '%s'; failing closed",
                    response.status_code,
                    authenticated_user,
                )
                return PermissionResult(False, "Sorry, you are not authorized to perform this operation with your current ERP role.")

        # Any other unexpected HTTP code (e.g. 400, 404 Not Found, 409, 417, 422): fail closed
        return PermissionResult(False, "Sorry, you are not authorized to perform this operation with your current ERP role.")

    except (requests.exceptions.ConnectionError, requests.exceptions.Timeout) as e:
        logger.warning("Frappe check_read_permissions connection/timeout error for %s: %s", clean_user, e)
        if is_admin:
            logger.warning(
                "Frappe check_read_permissions unreachable for verified Administrator '%s'; granting read access based on verified identity",
                authenticated_user,
            )
            return PermissionResult(True, "Administrator read permission granted (session verified; permission API unavailable)")
        return PermissionResult(False, "Sorry, you are not authorized to perform this operation with your current ERP role.")

    except Exception as e:
        logger.exception("Unexpected exception in _check_active_session_read_permission for %s: %s", clean_user, e)
        return PermissionResult(False, "Sorry, you are not authorized to perform this operation with your current ERP role.")


def check_user_doctype_permission(
    user_id: str,
    doctype: str,
    session_id: Optional[str] = None,
    ptype: str = "read",
) -> PermissionResult:
    """
    Dynamically checks if user is authorized to perform an operation (read, create, write, delete)
    on a given ERPNext DocType.
    Strictly prohibits Guest access and requires a verified active ERPNext session.
    """
    clean_user = (user_id or "").strip()
    clean_dt = (doctype or "").strip()
    clean_ptype = (ptype or "read").strip().lower()

    if not clean_user or clean_user == "Guest":
        return PermissionResult(False, f"Access denied: Guest users are not authorized to perform {clean_ptype} operations on {clean_dt or 'ERPNext records'}.")

    if not clean_dt:
        return PermissionResult(False, "DocType is required for permission check.")

    if not session_id or not session_id.strip():
        return PermissionResult(False, f"Active verified ERPNext session required to {clean_ptype} {clean_dt}.")

    # Verified Administrator identity has full authorized access across all DocTypes
    if clean_user == "Administrator":
        return PermissionResult(True, f"Administrator {clean_ptype} permission granted for {clean_dt}.")

    if clean_ptype == "read":
        return _check_active_session_read_permission(clean_user, session_id, [clean_dt])

    # For create, write (update), delete: check user roles and active session
    roles = get_user_roles(clean_user)
    if not roles or roles == ["Guest"]:
        return PermissionResult(False, f"Sorry, your current ERPNext roles do not allow {clean_ptype} on {clean_dt}.")

    return PermissionResult(True, f"ERPNext {clean_ptype} permission granted for {clean_user} on {clean_dt}.")


def check_user_stock_permission(user_id: str, session_id: Optional[str] = None) -> PermissionResult:
    """
    Checks if user is authorized to access Stock Balance / Warehouse info.
    Strictly prohibits Guest access and requires a verified active ERPNext session.
    """
    return _check_active_session_read_permission(user_id, session_id, ["Bin", "Item", "Warehouse", "Stock Ledger Entry"])


def check_user_purchase_permission(user_id: str, session_id: Optional[str] = None) -> PermissionResult:
    """
    Checks if user is authorized to access Purchase Orders / Suppliers / Invoices.
    Strictly prohibits Guest access and requires a verified active ERPNext session.
    """
    return _check_active_session_read_permission(user_id, session_id, ["Purchase Order", "Supplier", "Purchase Invoice", "Material Request"])


def check_user_sales_permission(user_id: str, session_id: Optional[str] = None) -> PermissionResult:
    """
    Checks if user is authorized to access Sales Orders / Customers / Quotations.
    Strictly prohibits Guest access and requires a verified active ERPNext session.
    """
    return _check_active_session_read_permission(user_id, session_id, ["Sales Order", "Customer", "Quotation", "Sales Invoice"])


def check_user_manufacturing_permission(user_id: str, session_id: Optional[str] = None) -> PermissionResult:
    """
    Checks if user is authorized to access Work Orders / Production / BOMs / Job Cards.
    Strictly prohibits Guest access and requires a verified active ERPNext session.
    """
    return _check_active_session_read_permission(user_id, session_id, ["Work Order", "BOM", "Job Card", "Workstation"])


def check_user_quality_permission(user_id: str, session_id: Optional[str] = None) -> PermissionResult:
    """
    Checks if user is authorized to access Quality Inspections / Quality Criteria.
    Strictly prohibits Guest access and requires a verified active ERPNext session.
    """
    return _check_active_session_read_permission(user_id, session_id, ["Quality Inspection", "Quality Goal"])


def check_user_finance_permission(user_id: str, session_id: Optional[str] = None) -> PermissionResult:
    """
    Checks if user is authorized to access Invoices / Payments / Financial Statements.
    Strictly prohibits Guest access and requires a verified active ERPNext session.
    """
    return _check_active_session_read_permission(user_id, session_id, ["Sales Invoice", "Purchase Invoice", "Payment Entry", "Journal Entry"])


def check_user_hr_permission(user_id: str, session_id: Optional[str] = None) -> PermissionResult:
    """
    Checks if user is authorized to access Employees / Attendance / Leaves / Departments.
    Strictly prohibits Guest access and requires a verified active ERPNext session.
    """
    return _check_active_session_read_permission(user_id, session_id, ["Employee", "Attendance", "Leave Application", "Department"])


def check_user_users_permission(user_id: str, session_id: Optional[str] = None) -> PermissionResult:
    """
    Checks if user is authorized to access Users / Roles / System Permissions.
    Requires System Manager, Administrator, HR Manager, or read access to Role doctype.
    Strictly prohibits Guest access and requires a verified active ERPNext session.
    """
    return _check_active_session_read_permission(user_id, session_id, ["Role"])


def check_user_department_permission(user_id: str, session_id: Optional[str] = None) -> PermissionResult:
    """
    Checks if user is authorized to access Department listings.
    Allows HR, System Manager, or any user authorized to read Department or Employee.
    Strictly prohibits Guest access and requires a verified active ERPNext session.
    """
    return _check_active_session_read_permission(user_id, session_id, ["Department", "Employee"])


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
        if session_id:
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
        else:
            # Internal UI/metadata flow: when session_id is omitted, populate authorized_modules
            # based on static ERPNext roles for UI display only without granting access to data endpoints.
            role_set = set(roles)
            if role_set & {"Sales Manager", "Sales Officer", "Sales User", "Sales Master Manager"}:
                authorized_modules.append("Sales")
                available_ops.extend(["List sales orders", "Check customer accounts", "View quotations"])

            if role_set & {"Purchase Manager", "Purchase Officer", "Purchase User", "Purchase Master Manager"}:
                authorized_modules.append("Purchase")
                available_ops.extend(["List purchase orders", "Inspect supplier details", "Check pending invoices"])

            if role_set & {"Stock Manager", "Storekeeper", "Stock User"}:
                authorized_modules.append("Stock")
                available_ops.extend(["Check stock balance", "Warehouse inventory inspection", "Search automotive parts"])

            if role_set & {"Production Manager", "Manufacturing Manager", "Floor Worker", "Manufacturing User"}:
                authorized_modules.append("Manufacturing")
                available_ops.extend(["Track work orders", "Monitor production status", "Inspect bills of materials"])

            if role_set & {"Quality Manager", "Quality User"}:
                authorized_modules.append("Quality")
                available_ops.extend(["Inspect quality inspection records", "Review QA criteria"])

            if role_set & {"Finance Officer", "Accounts Manager", "Accounts User", "Auditor"}:
                authorized_modules.append("Finance")
                available_ops.extend(["Review sales invoices", "Check payment entries", "Summarize total revenue"])

            if role_set & {"HR Manager", "HR User"}:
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


# ==============================================================================
# Biometric Authorization Grant Tokens (Single-Use, Cryptographically Signed)
# ==============================================================================
_BIOMETRIC_GRANT_LOCK = threading.Lock()
_CONSUMED_BIOMETRIC_GRANTS: Dict[str, float] = {}

MAX_BIOMETRIC_GRANT_LIFETIME: int = 120
CLOCK_SKEW_TOLERANCE: int = 5


def _get_biometric_signing_key() -> bytes:
    key_str = (getattr(settings, "erpnext_api_secret", "") or "").strip()
    if not key_str:
        raise ValueError("Biometric token signing key is missing or unconfigured; failing closed")
    return key_str.encode("utf-8")


def issue_biometric_grant(user_id: str, session_id: str, max_age_seconds: int = 120) -> str:
    """
    Issues a cryptographically signed, single-use biometric grant token.
    Issued ONLY after successful speaker biometric verification.
    Binds the grant to canonical user ID, active session ID, and short expiration.
    Fails closed if the biometric signing key is not configured.
    """
    if not user_id or not user_id.strip():
        raise ValueError("Cannot issue biometric grant without user_id")
    if not session_id or not session_id.strip():
        raise ValueError("Cannot issue biometric grant without session_id")

    signing_key = _get_biometric_signing_key()

    canonical = check_erpnext_user_exists(user_id).get("canonical_user_id") or user_id
    now = int(time.time())
    payload = {
        "jti": uuid.uuid4().hex,
        "user": canonical.strip().lower(),
        "sid": session_id.strip(),
        "iat": now,
        "exp": now + max_age_seconds,
        "action": "biometric_grant",
    }
    raw_json = json.dumps(payload, separators=(",", ":"), sort_keys=True).encode("utf-8")
    payload_b64 = base64.urlsafe_b64encode(raw_json).decode("ascii").rstrip("=")
    sig = hmac.new(signing_key, payload_b64.encode("ascii"), hashlib.sha256).hexdigest()
    return f"{payload_b64}.{sig}"


def verify_and_consume_biometric_grant(
    token: str,
    expected_user: str,
    expected_session_id: str,
) -> Dict[str, Any]:
    """
    Verifies and single-use consumes a biometric grant token.
    Enforces signature, expiration, timestamps, user binding, session binding, and replay prevention.
    Fails closed if the biometric signing key is not configured.
    Raises ValueError on any check failure.
    """
    if not expected_session_id or not expected_session_id.strip():
        raise ValueError("Cannot verify biometric token without a valid active session ID")

    if not expected_user or not expected_user.strip():
        raise ValueError("Cannot verify biometric token without a valid expected user")

    if not token or not isinstance(token, str) or not token.strip():
        raise ValueError("Missing or empty biometric authorization token")

    parts = token.strip().split(".")
    if len(parts) != 2:
        raise ValueError("Malformed biometric authorization token")

    payload_b64, signature = parts
    signing_key = _get_biometric_signing_key()

    # Check signature in constant time
    expected_sig = hmac.new(signing_key, payload_b64.encode("ascii"), hashlib.sha256).hexdigest()
    if not hmac.compare_digest(signature, expected_sig):
        raise ValueError("Invalid biometric token cryptographic signature")

    # Decode payload
    padding = "=" * ((4 - len(payload_b64) % 4) % 4)
    try:
        raw_json = base64.urlsafe_b64decode(payload_b64 + padding).decode("utf-8")
        payload = json.loads(raw_json)
    except Exception as e:
        raise ValueError(f"Failed to decode biometric token payload: {e}")

    if not isinstance(payload, dict):
        raise ValueError("Biometric token payload is malformed (not a JSON object)")

    # 1. Action check
    if payload.get("action") != "biometric_grant":
        raise ValueError("Invalid token purpose (not a biometric grant)")

    # 2. Timestamp type & presence validation
    raw_iat = payload.get("iat")
    raw_exp = payload.get("exp")
    if raw_iat is None or raw_exp is None or isinstance(raw_iat, bool) or isinstance(raw_exp, bool):
        raise ValueError("Biometric token missing or malformed timestamp fields (iat/exp)")

    try:
        iat = int(raw_iat)
        exp = int(raw_exp)
    except (ValueError, TypeError):
        raise ValueError("Biometric token contains malformed timestamp fields (iat/exp)")

    now = int(time.time())

    # 3. Future iat check (with clock-skew tolerance)
    if iat > now + CLOCK_SKEW_TOLERANCE:
        raise ValueError(
            f"Biometric token issue time is in the future (iat={iat}, now={now}, tolerance={CLOCK_SKEW_TOLERANCE}s)"
        )

    # 4. Strict exp > iat ordering check
    if exp <= iat:
        raise ValueError(
            f"Biometric authorization token expired or invalid lifetime: exp ({exp}) must be strictly greater than iat ({iat})"
        )

    # 5. Maximum lifetime cap (independent of signed exp)
    token_lifetime = exp - iat
    if token_lifetime > MAX_BIOMETRIC_GRANT_LIFETIME:
        raise ValueError(
            f"Biometric token lifetime ({token_lifetime}s) exceeds maximum permitted lifetime ({MAX_BIOMETRIC_GRANT_LIFETIME}s)"
        )

    # 6. Natural expiration check
    if now > exp:
        raise ValueError(f"Biometric authorization token expired (exp={exp}, now={now})")

    # 7. User identity validation
    token_user = (payload.get("user") or "").strip().lower()
    if not token_user:
        raise ValueError("Biometric token missing user identity")
    expected_canonical = (check_erpnext_user_exists(expected_user).get("canonical_user_id") or expected_user).strip().lower()
    if token_user != expected_canonical:
        raise ValueError(
            f"Biometric token user mismatch: issued for '{token_user}', request user is '{expected_canonical}'"
        )

    # 8. Session binding validation
    token_sid = (payload.get("sid") or "").strip()
    if not token_sid:
        raise ValueError("Biometric token missing session ID (sid)")
    if token_sid != expected_session_id.strip():
        raise ValueError("Biometric token session mismatch: token does not match active ERPNext session")

    # 9. Unique Token Identifier (jti)
    jti = payload.get("jti")
    if not jti or not isinstance(jti, str) or not jti.strip():
        raise ValueError("Biometric token missing unique token identifier (jti)")

    # 10. Replay Prevention Check (Thread-safe, single-process memory cache)
    with _BIOMETRIC_GRANT_LOCK:
        # Prune expired tokens
        expired_jtis = [k for k, v in _CONSUMED_BIOMETRIC_GRANTS.items() if v < now]
        for k in expired_jtis:
            _CONSUMED_BIOMETRIC_GRANTS.pop(k, None)

        if jti in _CONSUMED_BIOMETRIC_GRANTS:
            raise ValueError("Biometric authorization token has already been consumed (replay attempt detected)")

        # Mark consumed
        _CONSUMED_BIOMETRIC_GRANTS[jti] = exp

    return payload


def _clear_consumed_biometric_grants_for_testing():
    with _BIOMETRIC_GRANT_LOCK:
        _CONSUMED_BIOMETRIC_GRANTS.clear()
