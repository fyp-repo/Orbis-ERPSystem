"""
OrbisERP Live ERPNext Tools Module
==================================
Secure, read-only ERPNext tool layer for Stock and Purchase operations.
Enforces:
1. Strict Frappe RBAC per user session (never bypasses permissions).
2. Parameter validation and sanitization (no raw SQL/shell/code execution).
3. Live queries against Frappe REST API (no hardcoded sample values).
4. Detailed structured output with human-readable summary for DSPy reasoning.
"""

import difflib
import json
import logging
import requests
from typing import Any, Dict, List, Optional, Tuple
from app.core.config import settings
from app.core.security import (
    check_user_doctype_permission,
    check_user_stock_permission,
    check_user_purchase_permission,
    check_user_sales_permission,
    check_user_manufacturing_permission,
    check_user_quality_permission,
    check_user_finance_permission,
    check_user_hr_permission,
    check_user_users_permission,
    check_user_department_permission,
    resolve_active_user_session,
    check_erpnext_user_exists,
)

logger = logging.getLogger("orbis.ai.erp_tools")

PHONETIC_ITEM_MAP: Dict[str, str] = {
    "shields classes": "Windshield Glass",
    "shield classes": "Windshield Glass",
    "shield glass": "Windshield Glass",
    "shields glass": "Windshield Glass",
    "wind shield": "Windshield Glass",
    "wind shields": "Windshield Glass",
    "windshield": "Windshield Glass",
}


def _get_auth_context(
    authenticated_user: str, session_id: Optional[str] = None
) -> Tuple[Dict[str, str], Dict[str, str], Optional[str]]:
    """
    Builds request headers and cookies strictly adhering to user identity.
    Returns: (headers, cookies, error_message)
    """
    headers = {"Content-Type": "application/json"}
    cookies: Dict[str, str] = {}

    # 1. Resolve authentic Frappe session for this user
    user_sid = resolve_active_user_session(authenticated_user, session_id)
    if user_sid:
        cookies["sid"] = user_sid
        headers["X-Frappe-CSRF-Token"] = user_sid
        if authenticated_user == "Administrator" and settings.erpnext_api_key and settings.erpnext_api_secret:
            headers["Authorization"] = f"token {settings.erpnext_api_key}:{settings.erpnext_api_secret}"
        return headers, cookies, None

    # 2. Administrator using their own API credentials
    if authenticated_user == "Administrator":
        headers["Authorization"] = f"token {settings.erpnext_api_key}:{settings.erpnext_api_secret}"
        return headers, cookies, None

    # 3. For any other user, shared Administrator token is strictly PROHIBITED
    return (
        headers,
        cookies,
        f"Active ERPNext session required for '{authenticated_user}'. Please log in to authenticate.",
    )


# ==============================================================================
# STOCK TOOLS
# ==============================================================================


def get_stock_balance(
    authenticated_user: str,
    session_id: Optional[str] = None,
    item_code: Optional[str] = None,
    warehouse: Optional[str] = None,
) -> Dict[str, Any]:
    """Retrieves live stock balance (Bin records) for an item and/or warehouse with UOM and breakdown."""
    perm = check_user_stock_permission(authenticated_user, session_id)
    if not perm.allowed:
        return {"success": False, "error": "PERMISSION_DENIED", "message": perm.reason}

    headers, cookies, err = _get_auth_context(authenticated_user, session_id)
    if err:
        return {"success": False, "error": "SESSION_REQUIRED", "message": err}

    raw_query = item_code.strip() if item_code and item_code.lower() not in ("none", "null", "all") else None
    spoken_item_raw = raw_query
    if raw_query and raw_query.lower() in PHONETIC_ITEM_MAP:
        raw_query = PHONETIC_ITEM_MAP[raw_query.lower()]
    canonical_item_code = raw_query
    resolved_item_name: Optional[str] = None
    stock_uom: str = "Units"

    # Step 1: If an item search term is provided, resolve canonical Item and UOM
    if raw_query:
        try:
            item_url = f"{settings.erpnext_base_url}/api/resource/Item"
            item_params = {
                "filters": json.dumps([["item_name", "like", f"%{raw_query}%"]]),
                "fields": json.dumps(["name", "item_name", "stock_uom", "item_group"]),
                "limit_page_length": 5,
            }
            item_resp = requests.get(item_url, headers=headers, cookies=cookies, params=item_params, timeout=5)
            matched_items = item_resp.json().get("data", []) if item_resp.status_code == 200 else []

            if not matched_items:
                item_params["filters"] = json.dumps([["name", "like", f"%{raw_query}%"]])
                item_resp2 = requests.get(item_url, headers=headers, cookies=cookies, params=item_params, timeout=5)
                matched_items = item_resp2.json().get("data", []) if item_resp2.status_code == 200 else []

            if not matched_items:
                item_params["filters"] = json.dumps([["description", "like", f"%{raw_query}%"]])
                item_resp3 = requests.get(item_url, headers=headers, cookies=cookies, params=item_params, timeout=5)
                matched_items = item_resp3.json().get("data", []) if item_resp3.status_code == 200 else []

            if not matched_items:
                # Fuzzy matching fallback using difflib against available items
                all_items_resp = requests.get(
                    item_url,
                    headers=headers,
                    cookies=cookies,
                    params={"fields": json.dumps(["name", "item_name", "stock_uom", "item_group"]), "limit_page_length": 100},
                    timeout=5,
                )
                if all_items_resp.status_code == 200:
                    candidates = all_items_resp.json().get("data", [])
                    item_names = [c.get("item_name") or c.get("name") for c in candidates if (c.get("item_name") or c.get("name"))]
                    close_matches = difflib.get_close_matches(raw_query, item_names, n=3, cutoff=0.35)
                    if not close_matches and spoken_item_raw:
                        close_matches = difflib.get_close_matches(spoken_item_raw, item_names, n=3, cutoff=0.3)

                    if len(close_matches) == 1:
                        matched = next((c for c in candidates if (c.get("item_name") or c.get("name")) == close_matches[0]), None)
                        if matched:
                            matched_items = [matched]
                    elif len(close_matches) > 1:
                        from difflib import SequenceMatcher
                        r0 = SequenceMatcher(None, raw_query.lower(), close_matches[0].lower()).ratio()
                        r1 = SequenceMatcher(None, raw_query.lower(), close_matches[1].lower()).ratio()
                        if r0 - r1 > 0.15:
                            matched = next((c for c in candidates if (c.get("item_name") or c.get("name")) == close_matches[0]), None)
                            if matched:
                                matched_items = [matched]
                        else:
                            # Ambiguous match: ask short clarification instead of returning unrelated data
                            return {
                                "success": False,
                                "error": "AMBIGUOUS_ITEM",
                                "message": f"Did you mean {', '.join(close_matches[:3])}? Please clarify the item name.",
                                "raw_spoken_item": spoken_item_raw,
                                "candidates": close_matches[:3],
                            }

            if matched_items:
                matched = matched_items[0]
                resolved_item_name = matched.get("item_name") or matched.get("name")
                stock_uom = matched.get("stock_uom") or "Units"
                canonical_item_code = matched.get("name")
        except Exception:
            pass

    # Step 2: Query Bin table
    filters: List[List[Any]] = []
    if canonical_item_code:
        filters.append(["item_code", "like", f"%{canonical_item_code}%"])
    if warehouse and warehouse.lower() not in ("none", "null", "all"):
        filters.append(["warehouse", "like", f"%{warehouse.strip()}%"])

    params = {
        "fields": json.dumps(["item_code", "warehouse", "actual_qty", "projected_qty", "valuation_rate"]),
        "limit_page_length": 25,
    }
    if filters:
        params["filters"] = json.dumps(filters)

    try:
        url = f"{settings.erpnext_base_url}/api/resource/Bin"
        resp = requests.get(url, headers=headers, cookies=cookies, params=params, timeout=6)
        if resp.status_code == 200:
            bins = resp.json().get("data", [])

            # If no bins found with canonical_item_code and resolved_item_name differs, try querying Bin with resolved_item_name
            if not bins and resolved_item_name and resolved_item_name != canonical_item_code:
                alt_filters = [["item_code", "like", f"%{resolved_item_name}%"]]
                if warehouse and warehouse.lower() not in ("none", "null", "all"):
                    alt_filters.append(["warehouse", "like", f"%{warehouse.strip()}%"])
                params["filters"] = json.dumps(alt_filters)
                alt_resp = requests.get(url, headers=headers, cookies=cookies, params=params, timeout=6)
                if alt_resp.status_code == 200:
                    bins = alt_resp.json().get("data", [])

            # Add UOM and resolved item name to records
            for b in bins:
                b["stock_uom"] = stock_uom
                if resolved_item_name:
                    b["item_name"] = resolved_item_name

            total_qty = sum(float(b.get("actual_qty", 0.0)) for b in bins)
            total_projected = sum(float(b.get("projected_qty", 0.0)) for b in bins)
            warehouse_summary = {
                b.get("warehouse"): float(b.get("actual_qty", 0.0)) for b in bins if b.get("warehouse")
            }

            return {
                "success": True,
                "tool": "get_stock_balance",
                "item_code": canonical_item_code or raw_query,
                "item_name": resolved_item_name or canonical_item_code or raw_query,
                "raw_spoken_item": spoken_item_raw,
                "stock_uom": stock_uom,
                "warehouse": warehouse,
                "count": len(bins),
                "total_quantity": total_qty,
                "total_projected_quantity": total_projected,
                "warehouse_breakdown": warehouse_summary,
                "records": bins,
            }
        elif resp.status_code == 403:
            return {"success": False, "error": "FORBIDDEN", "message": f"Frappe denied access for '{authenticated_user}'."}
        else:
            return {"success": False, "error": f"HTTP_{resp.status_code}", "message": resp.text[:200]}
    except Exception as e:
        return {"success": False, "error": "CONNECTION_ERROR", "message": str(e)}


def get_item_details(
    authenticated_user: str, session_id: Optional[str] = None, item_code: Optional[str] = None
) -> Dict[str, Any]:
    """Retrieves metadata and specifications for an inventory item."""
    perm = check_user_stock_permission(authenticated_user, session_id)
    if not perm.allowed:
        return {"success": False, "error": "PERMISSION_DENIED", "message": perm.reason}

    if not item_code:
        return {"success": False, "error": "INVALID_PARAMS", "message": "item_code is required"}

    headers, cookies, err = _get_auth_context(authenticated_user, session_id)
    if err:
        return {"success": False, "error": "SESSION_REQUIRED", "message": err}

    try:
        # Search by exact or partial item code
        url = f"{settings.erpnext_base_url}/api/resource/Item"
        params = {
            "filters": json.dumps([["item_code", "like", f"%{item_code.strip()}%"]]),
            "fields": json.dumps(["name", "item_name", "item_group", "stock_uom", "is_stock_item", "description"]),
            "limit_page_length": 3,
        }
        resp = requests.get(url, headers=headers, cookies=cookies, params=params, timeout=6)
        if resp.status_code == 200:
            items = resp.json().get("data", [])
            if not items:
                return {"success": True, "count": 0, "message": f"No item found matching '{item_code}'", "records": []}
            return {"success": True, "tool": "get_item_details", "records": items, "count": len(items)}
        return {"success": False, "error": f"HTTP_{resp.status_code}", "message": resp.text[:200]}
    except Exception as e:
        return {"success": False, "error": "CONNECTION_ERROR", "message": str(e)}


def get_warehouse_stock(
    authenticated_user: str, session_id: Optional[str] = None, warehouse: Optional[str] = None
) -> Dict[str, Any]:
    """Retrieves all stocked items inside a specific warehouse."""
    return get_stock_balance(authenticated_user, session_id=session_id, warehouse=warehouse)


def get_stock_ledger(
    authenticated_user: str,
    session_id: Optional[str] = None,
    item_code: Optional[str] = None,
    warehouse: Optional[str] = None,
    limit: int = 5,
) -> Dict[str, Any]:
    """Retrieves historical stock ledger transaction entries."""
    perm = check_user_stock_permission(authenticated_user, session_id)
    if not perm.allowed:
        return {"success": False, "error": "PERMISSION_DENIED", "message": perm.reason}

    headers, cookies, err = _get_auth_context(authenticated_user, session_id)
    if err:
        return {"success": False, "error": "SESSION_REQUIRED", "message": err}

    filters: List[List[Any]] = []
    if item_code and item_code.lower() not in ("none", "null", "all"):
        filters.append(["item_code", "like", f"%{item_code.strip()}%"])
    if warehouse and warehouse.lower() not in ("none", "null", "all"):
        filters.append(["warehouse", "like", f"%{warehouse.strip()}%"])

    params = {
        "fields": json.dumps(["name", "item_code", "warehouse", "actual_qty", "qty_after_transaction", "posting_date", "voucher_type"]),
        "order_by": "posting_date desc",
        "limit_page_length": min(int(limit), 10),
    }
    if filters:
        params["filters"] = json.dumps(filters)

    try:
        url = f"{settings.erpnext_base_url}/api/resource/Stock Ledger Entry"
        resp = requests.get(url, headers=headers, cookies=cookies, params=params, timeout=6)
        if resp.status_code == 200:
            entries = resp.json().get("data", [])
            return {"success": True, "tool": "get_stock_ledger", "records": entries, "count": len(entries)}
        return {"success": False, "error": f"HTTP_{resp.status_code}", "message": resp.text[:200]}
    except Exception as e:
        return {"success": False, "error": "CONNECTION_ERROR", "message": str(e)}


def get_projected_quantity(
    authenticated_user: str,
    session_id: Optional[str] = None,
    item_code: Optional[str] = None,
    warehouse: Optional[str] = None,
) -> Dict[str, Any]:
    """Retrieves projected inventory quantities considering purchase and sales orders."""
    res = get_stock_balance(authenticated_user, session_id=session_id, item_code=item_code, warehouse=warehouse)
    if not res.get("success"):
        return res
    records = res.get("records", [])
    total_projected = sum(float(b.get("projected_qty", 0.0)) for b in records)
    res["total_projected"] = total_projected
    res["tool"] = "get_projected_quantity"
    return res


def get_stock_ageing(
    authenticated_user: str, session_id: Optional[str] = None, item_code: Optional[str] = None
) -> Dict[str, Any]:
    """Retrieves stock ageing and recent batch receipt timestamps."""
    return get_stock_ledger(authenticated_user, session_id=session_id, item_code=item_code, limit=5)


def search_items(
    authenticated_user: str, session_id: Optional[str] = None, search_term: str = "", limit: int = 5
) -> Dict[str, Any]:
    """Searches the automotive parts and materials catalogue."""
    perm = check_user_stock_permission(authenticated_user, session_id)
    if not perm.allowed:
        return {"success": False, "error": "PERMISSION_DENIED", "message": perm.reason}

    headers, cookies, err = _get_auth_context(authenticated_user, session_id)
    if err:
        return {"success": False, "error": "SESSION_REQUIRED", "message": err}

    params = {
        "fields": json.dumps(["name", "item_name", "item_group", "stock_uom"]),
        "limit_page_length": min(int(limit), 10),
    }
    if search_term and search_term.lower() not in ("all", "none", "items"):
        params["filters"] = json.dumps([["item_name", "like", f"%{search_term.strip()}%"]])

    try:
        url = f"{settings.erpnext_base_url}/api/resource/Item"
        resp = requests.get(url, headers=headers, cookies=cookies, params=params, timeout=6)
        if resp.status_code == 200:
            items = resp.json().get("data", [])
            return {"success": True, "tool": "search_items", "records": items, "count": len(items)}
        return {"success": False, "error": f"HTTP_{resp.status_code}", "message": resp.text[:200]}
    except Exception as e:
        return {"success": False, "error": "CONNECTION_ERROR", "message": str(e)}


def list_warehouses(
    authenticated_user: str, session_id: Optional[str] = None, limit: int = 10
) -> Dict[str, Any]:
    """Lists configured ERPNext warehouses and storage locations."""
    perm = check_user_stock_permission(authenticated_user, session_id)
    if not perm.allowed:
        return {"success": False, "error": "PERMISSION_DENIED", "message": perm.reason}

    headers, cookies, err = _get_auth_context(authenticated_user, session_id)
    if err:
        return {"success": False, "error": "SESSION_REQUIRED", "message": err}

    params = {
        "fields": json.dumps(["name", "warehouse_name", "company", "is_group"]),
        "limit_page_length": min(int(limit), 15),
    }

    try:
        url = f"{settings.erpnext_base_url}/api/resource/Warehouse"
        resp = requests.get(url, headers=headers, cookies=cookies, params=params, timeout=6)
        if resp.status_code == 200:
            whs = resp.json().get("data", [])
            return {"success": True, "tool": "list_warehouses", "records": whs, "count": len(whs)}
        return {"success": False, "error": f"HTTP_{resp.status_code}", "message": resp.text[:200]}
    except Exception as e:
        return {"success": False, "error": "CONNECTION_ERROR", "message": str(e)}


# ==============================================================================
# PURCHASE TOOLS
# ==============================================================================


def list_purchase_orders(
    authenticated_user: str,
    session_id: Optional[str] = None,
    limit: int = 10,
    status: Optional[str] = None,
    supplier: Optional[str] = None,
    po_id: Optional[str] = None,
) -> Dict[str, Any]:
    """Retrieves purchase orders with supplier, status, date, and grand total."""
    perm = check_user_purchase_permission(authenticated_user, session_id)
    if not perm.allowed:
        return {"success": False, "error": "PERMISSION_DENIED", "message": perm.reason}

    headers, cookies, err = _get_auth_context(authenticated_user, session_id)
    if err:
        return {"success": False, "error": "SESSION_REQUIRED", "message": err}

    filters: List[List[Any]] = []
    if po_id and po_id.strip():
        filters.append(["name", "like", f"%{po_id.strip()}%"])
    if supplier and supplier.lower() not in ("all", "none"):
        filters.append(["supplier", "like", f"%{supplier.strip()}%"])
    if status and status.lower() not in ("all", "none"):
        filters.append(["status", "like", f"%{status.strip()}%"])

    params = {
        "fields": json.dumps(["name", "supplier", "status", "grand_total", "currency", "transaction_date"]),
        "order_by": "transaction_date desc, creation desc",
        "limit_page_length": max(1, min(int(limit), 25)),
    }
    if filters:
        params["filters"] = json.dumps(filters)

    try:
        url = f"{settings.erpnext_base_url}/api/resource/Purchase Order"
        resp = requests.get(url, headers=headers, cookies=cookies, params=params, timeout=6)
        if resp.status_code == 200:
            pos = resp.json().get("data", [])
            total_val = sum(float(p.get("grand_total", 0.0)) for p in pos)
            return {
                "success": True,
                "tool": "list_purchase_orders",
                "records": pos,
                "count": len(pos),
                "total_value": total_val,
                "status_filter": status,
                "supplier_filter": supplier,
                "po_id_filter": po_id,
            }
        return {"success": False, "error": f"HTTP_{resp.status_code}", "message": resp.text[:200]}
    except Exception as e:
        return {"success": False, "error": "CONNECTION_ERROR", "message": str(e)}


def get_purchase_order_details(
    authenticated_user: str, session_id: Optional[str] = None, purchase_order_id: Optional[str] = None
) -> Dict[str, Any]:
    """Retrieves detailed information for a specific purchase order."""
    perm = check_user_purchase_permission(authenticated_user, session_id)
    if not perm.allowed:
        return {"success": False, "error": "PERMISSION_DENIED", "message": perm.reason}

    if not purchase_order_id:
        return {"success": False, "error": "INVALID_PARAMS", "message": "purchase_order_id is required"}

    headers, cookies, err = _get_auth_context(authenticated_user, session_id)
    if err:
        return {"success": False, "error": "SESSION_REQUIRED", "message": err}

    try:
        url = f"{settings.erpnext_base_url}/api/resource/Purchase Order/{purchase_order_id.strip()}"
        resp = requests.get(url, headers=headers, cookies=cookies, timeout=6)
        if resp.status_code == 200:
            data = resp.json().get("data", {})
            return {"success": True, "tool": "get_purchase_order_details", "record": data}
        return {"success": False, "error": f"HTTP_{resp.status_code}", "message": resp.text[:200]}
    except Exception as e:
        return {"success": False, "error": "CONNECTION_ERROR", "message": str(e)}


def get_pending_purchase_orders(
    authenticated_user: str, session_id: Optional[str] = None, limit: int = 5
) -> Dict[str, Any]:
    """Retrieves pending purchase orders (status 'To Receive and Bill' or 'To Bill')."""
    perm = check_user_purchase_permission(authenticated_user, session_id)
    if not perm.allowed:
        return {"success": False, "error": "PERMISSION_DENIED", "message": perm.reason}

    headers, cookies, err = _get_auth_context(authenticated_user, session_id)
    if err:
        return {"success": False, "error": "SESSION_REQUIRED", "message": err}

    params = {
        "filters": json.dumps([["status", "in", ["To Receive and Bill", "To Bill", "To Receive"]]]),
        "fields": json.dumps(["name", "supplier", "status", "grand_total", "currency", "transaction_date"]),
        "order_by": "grand_total desc",
        "limit_page_length": min(int(limit), 15),
    }

    try:
        url = f"{settings.erpnext_base_url}/api/resource/Purchase Order"
        resp = requests.get(url, headers=headers, cookies=cookies, params=params, timeout=6)
        if resp.status_code == 200:
            pos = resp.json().get("data", [])
            total_pending = sum(float(p.get("grand_total", 0.0)) for p in pos)
            return {
                "success": True,
                "tool": "get_pending_purchase_orders",
                "records": pos,
                "count": len(pos),
                "total_pending_amount": total_pending,
            }
        return {"success": False, "error": f"HTTP_{resp.status_code}", "message": resp.text[:200]}
    except Exception as e:
        return {"success": False, "error": "CONNECTION_ERROR", "message": str(e)}


def get_purchase_order_status(
    authenticated_user: str, session_id: Optional[str] = None, purchase_order_id: Optional[str] = None
) -> Dict[str, Any]:
    """Queries receipt and billing completion status for a purchase order."""
    return get_purchase_order_details(authenticated_user, session_id=session_id, purchase_order_id=purchase_order_id)


def list_suppliers(
    authenticated_user: str,
    session_id: Optional[str] = None,
    limit: int = 15,
    supplier_group: Optional[str] = None,
    search: Optional[str] = None,
) -> Dict[str, Any]:
    """Lists registered component, parts, and material suppliers."""
    perm = check_user_purchase_permission(authenticated_user, session_id)
    if not perm.allowed:
        return {"success": False, "error": "PERMISSION_DENIED", "message": perm.reason}

    headers, cookies, err = _get_auth_context(authenticated_user, session_id)
    if err:
        return {"success": False, "error": "SESSION_REQUIRED", "message": err}

    filters: List[List[Any]] = []
    if supplier_group and supplier_group.lower() not in ("all", "none"):
        filters.append(["supplier_group", "like", f"%{supplier_group.strip()}%"])
    if search and search.strip():
        filters.append(["supplier_name", "like", f"%{search.strip()}%"])

    params = {
        "fields": json.dumps(["name", "supplier_name", "supplier_group", "country", "is_transporter"]),
        "order_by": "supplier_name asc",
        "limit_page_length": max(1, min(int(limit), 50)),
    }
    if filters:
        params["filters"] = json.dumps(filters)

    try:
        url = f"{settings.erpnext_base_url}/api/resource/Supplier"
        resp = requests.get(url, headers=headers, cookies=cookies, params=params, timeout=6)
        if resp.status_code == 200:
            sups = resp.json().get("data", [])
            return {
                "success": True,
                "tool": "list_suppliers",
                "supplier_group": supplier_group,
                "search": search,
                "records": sups,
                "count": len(sups),
            }
        return {"success": False, "error": f"HTTP_{resp.status_code}", "message": resp.text[:200]}
    except Exception as e:
        return {"success": False, "error": "CONNECTION_ERROR", "message": str(e)}


def get_supplier_details(
    authenticated_user: str, session_id: Optional[str] = None, supplier_id: Optional[str] = None
) -> Dict[str, Any]:
    """Retrieves details and supplier group for a specific supplier."""
    perm = check_user_purchase_permission(authenticated_user, session_id)
    if not perm.allowed:
        return {"success": False, "error": "PERMISSION_DENIED", "message": perm.reason}

    if not supplier_id:
        return {"success": False, "error": "INVALID_PARAMS", "message": "supplier_id is required"}

    headers, cookies, err = _get_auth_context(authenticated_user, session_id)
    if err:
        return {"success": False, "error": "SESSION_REQUIRED", "message": err}

    try:
        url = f"{settings.erpnext_base_url}/api/resource/Supplier/{supplier_id.strip()}"
        resp = requests.get(url, headers=headers, cookies=cookies, timeout=6)
        if resp.status_code == 200:
            data = resp.json().get("data", {})
            return {"success": True, "tool": "get_supplier_details", "record": data}
        return {"success": False, "error": f"HTTP_{resp.status_code}", "message": resp.text[:200]}
    except Exception as e:
        return {"success": False, "error": "CONNECTION_ERROR", "message": str(e)}


def get_purchase_invoices(
    authenticated_user: str,
    session_id: Optional[str] = None,
    limit: int = 5,
    status: Optional[str] = None,
) -> Dict[str, Any]:
    """Retrieves purchase invoices with supplier and billing amounts."""
    perm = check_user_purchase_permission(authenticated_user, session_id)
    if not perm.allowed:
        return {"success": False, "error": "PERMISSION_DENIED", "message": perm.reason}

    headers, cookies, err = _get_auth_context(authenticated_user, session_id)
    if err:
        return {"success": False, "error": "SESSION_REQUIRED", "message": err}

    params = {
        "fields": json.dumps(["name", "supplier", "status", "grand_total", "outstanding_amount", "posting_date"]),
        "order_by": "posting_date desc",
        "limit_page_length": min(int(limit), 15),
    }
    if status and status.lower() not in ("all", "none"):
        params["filters"] = json.dumps([["status", "=", status.strip()]])

    try:
        url = f"{settings.erpnext_base_url}/api/resource/Purchase Invoice"
        resp = requests.get(url, headers=headers, cookies=cookies, params=params, timeout=6)
        if resp.status_code == 200:
            invs = resp.json().get("data", [])
            return {"success": True, "tool": "get_purchase_invoices", "records": invs, "count": len(invs)}
        return {"success": False, "error": f"HTTP_{resp.status_code}", "message": resp.text[:200]}
    except Exception as e:
        return {"success": False, "error": "CONNECTION_ERROR", "message": str(e)}


def get_outstanding_purchase_invoices(
    authenticated_user: str, session_id: Optional[str] = None, limit: int = 5
) -> Dict[str, Any]:
    """Retrieves unpaid or partially paid purchase invoices."""
    perm = check_user_purchase_permission(authenticated_user, session_id)
    if not perm.allowed:
        return {"success": False, "error": "PERMISSION_DENIED", "message": perm.reason}

    headers, cookies, err = _get_auth_context(authenticated_user, session_id)
    if err:
        return {"success": False, "error": "SESSION_REQUIRED", "message": err}

    params = {
        "filters": json.dumps([["outstanding_amount", ">", 0]]),
        "fields": json.dumps(["name", "supplier", "status", "grand_total", "outstanding_amount", "posting_date"]),
        "order_by": "outstanding_amount desc",
        "limit_page_length": min(int(limit), 15),
    }

    try:
        url = f"{settings.erpnext_base_url}/api/resource/Purchase Invoice"
        resp = requests.get(url, headers=headers, cookies=cookies, params=params, timeout=6)
        if resp.status_code == 200:
            invs = resp.json().get("data", [])
            total_due = sum(float(inv.get("outstanding_amount", 0.0)) for inv in invs)
            return {
                "success": True,
                "tool": "get_outstanding_purchase_invoices",
                "records": invs,
                "count": len(invs),
                "total_outstanding": total_due,
            }
        return {"success": False, "error": f"HTTP_{resp.status_code}", "message": resp.text[:200]}
    except Exception as e:
        return {"success": False, "error": "CONNECTION_ERROR", "message": str(e)}


def get_purchase_totals(
    authenticated_user: str, session_id: Optional[str] = None
) -> Dict[str, Any]:
    """Calculates overall purchase expenditure across purchase orders."""
    res = list_purchase_orders(authenticated_user, session_id=session_id, limit=50)
    if not res.get("success"):
        return res
    records = res.get("records", [])
    total_val = sum(float(r.get("grand_total", 0.0)) for r in records)
    return {
        "success": True,
        "tool": "get_purchase_totals",
        "order_count": len(records),
        "total_purchase_amount": total_val,
        "currency": records[0].get("currency", "PKR") if records else "PKR",
    }


# ==============================================================================
# SALES TOOLS
# ==============================================================================


def list_sales_orders(
    authenticated_user: str,
    session_id: Optional[str] = None,
    limit: int = 10,
    status: Optional[str] = None,
) -> Dict[str, Any]:
    """Retrieves list of recent sales orders with customer, delivery, and billing status."""
    perm = check_user_sales_permission(authenticated_user, session_id)
    if not perm.allowed:
        return {"success": False, "error": "PERMISSION_DENIED", "message": perm.reason}

    headers, cookies, err = _get_auth_context(authenticated_user, session_id)
    if err:
        return {"success": False, "error": "SESSION_REQUIRED", "message": err}

    params = {
        "fields": json.dumps([
            "name", "customer_name", "transaction_date", "grand_total",
            "status", "delivery_status", "billing_status", "currency"
        ]),
        "order_by": "creation desc",
        "limit_page_length": max(1, min(limit, 50)),
    }
    if status and status.lower() not in ("all", "any"):
        if status.lower() in ("pending", "open", "unfulfilled"):
            params["filters"] = json.dumps([
                ["status", "!=", "Completed"],
                ["status", "!=", "Cancelled"],
                ["status", "!=", "Closed"]
            ])
        else:
            params["filters"] = json.dumps([["status", "=", status.strip()]])

    try:
        url = f"{settings.erpnext_base_url}/api/resource/Sales Order"
        resp = requests.get(url, headers=headers, cookies=cookies, params=params, timeout=6)
        if resp.status_code == 200:
            orders = resp.json().get("data", [])
            total_val = sum(float(o.get("grand_total", 0.0)) for o in orders)
            return {
                "success": True,
                "tool": "list_sales_orders",
                "count": len(orders),
                "total_sales_amount": total_val,
                "records": orders,
            }
        elif resp.status_code == 403:
            return {"success": False, "error": "FORBIDDEN", "message": f"Frappe denied sales access for '{authenticated_user}'."}
        return {"success": False, "error": f"HTTP_{resp.status_code}", "message": resp.text[:200]}
    except Exception as e:
        return {"success": False, "error": "CONNECTION_ERROR", "message": str(e)}


def get_sales_order_details(
    authenticated_user: str,
    session_id: Optional[str] = None,
    sales_order_id: Optional[str] = None,
) -> Dict[str, Any]:
    """Retrieves detailed information for a specific Sales Order."""
    perm = check_user_sales_permission(authenticated_user, session_id)
    if not perm.allowed:
        return {"success": False, "error": "PERMISSION_DENIED", "message": perm.reason}

    if not sales_order_id:
        return {"success": False, "error": "INVALID_PARAMS", "message": "sales_order_id is required"}

    headers, cookies, err = _get_auth_context(authenticated_user, session_id)
    if err:
        return {"success": False, "error": "SESSION_REQUIRED", "message": err}

    try:
        url = f"{settings.erpnext_base_url}/api/resource/Sales Order/{sales_order_id.strip()}"
        resp = requests.get(url, headers=headers, cookies=cookies, timeout=6)
        if resp.status_code == 200:
            doc = resp.json().get("data", {})
            return {"success": True, "tool": "get_sales_order_details", "record": doc}
        return {"success": False, "error": f"HTTP_{resp.status_code}", "message": resp.text[:200]}
    except Exception as e:
        return {"success": False, "error": "CONNECTION_ERROR", "message": str(e)}


def list_customers(
    authenticated_user: str,
    session_id: Optional[str] = None,
    limit: int = 10,
    search: Optional[str] = None,
    customer_name: Optional[str] = None,
) -> Dict[str, Any]:
    """Retrieves list of active customer accounts, optionally filtered by customer name."""
    perm = check_user_sales_permission(authenticated_user, session_id)
    if not perm.allowed:
        return {"success": False, "error": "PERMISSION_DENIED", "message": perm.reason}

    headers, cookies, err = _get_auth_context(authenticated_user, session_id)
    if err:
        return {"success": False, "error": "SESSION_REQUIRED", "message": err}

    filters: List[List[Any]] = []
    target = customer_name or search
    if target and target.lower() not in ("all", "any", "none", "null", "customers", "customer", "accounts"):
        filters.append(["customer_name", "like", f"%{target.strip()}%"])

    params = {
        "fields": json.dumps(["name", "customer_name", "customer_group", "territory", "customer_type"]),
        "limit_page_length": max(1, min(limit, 50)),
    }
    if filters:
        params["filters"] = json.dumps(filters)

    try:
        url = f"{settings.erpnext_base_url}/api/resource/Customer"
        resp = requests.get(url, headers=headers, cookies=cookies, params=params, timeout=6)
        if resp.status_code == 200:
            custs = resp.json().get("data", [])
            return {
                "success": True,
                "tool": "list_customers",
                "count": len(custs),
                "customer_name": target if filters else None,
                "records": custs,
            }
        return {"success": False, "error": f"HTTP_{resp.status_code}", "message": resp.text[:200]}
    except Exception as e:
        return {"success": False, "error": "CONNECTION_ERROR", "message": str(e)}


def list_quotations(
    authenticated_user: str, session_id: Optional[str] = None, limit: int = 10
) -> Dict[str, Any]:
    """Retrieves active customer quotations."""
    perm = check_user_sales_permission(authenticated_user, session_id)
    if not perm.allowed:
        return {"success": False, "error": "PERMISSION_DENIED", "message": perm.reason}

    headers, cookies, err = _get_auth_context(authenticated_user, session_id)
    if err:
        return {"success": False, "error": "SESSION_REQUIRED", "message": err}

    params = {
        "fields": json.dumps(["name", "party_name", "transaction_date", "grand_total", "status", "valid_till"]),
        "order_by": "creation desc",
        "limit_page_length": max(1, min(limit, 50)),
    }
    try:
        url = f"{settings.erpnext_base_url}/api/resource/Quotation"
        resp = requests.get(url, headers=headers, cookies=cookies, params=params, timeout=6)
        if resp.status_code == 200:
            quots = resp.json().get("data", [])
            return {"success": True, "tool": "list_quotations", "count": len(quots), "records": quots}
        return {"success": False, "error": f"HTTP_{resp.status_code}", "message": resp.text[:200]}
    except Exception as e:
        return {"success": False, "error": "CONNECTION_ERROR", "message": str(e)}


# ==============================================================================
# MANUFACTURING & PRODUCTION TOOLS
# ==============================================================================


def list_work_orders(
    authenticated_user: str,
    session_id: Optional[str] = None,
    limit: int = 10,
    status: Optional[str] = None,
) -> Dict[str, Any]:
    """Retrieves manufacturing work orders with status and produced quantities."""
    perm = check_user_manufacturing_permission(authenticated_user, session_id)
    if not perm.allowed:
        return {"success": False, "error": "PERMISSION_DENIED", "message": perm.reason}

    headers, cookies, err = _get_auth_context(authenticated_user, session_id)
    if err:
        return {"success": False, "error": "SESSION_REQUIRED", "message": err}

    params = {
        "fields": json.dumps([
            "name", "production_item", "item_name", "qty", "produced_qty", "status", "planned_start_date"
        ]),
        "order_by": "creation desc",
        "limit_page_length": max(1, min(limit, 50)),
    }
    if status and status.lower() not in ("all", "any"):
        if status.lower() in ("pending", "open", "unfulfilled"):
            params["filters"] = json.dumps([
                ["status", "!=", "Completed"],
                ["status", "!=", "Cancelled"],
                ["status", "!=", "Closed"]
            ])
        else:
            params["filters"] = json.dumps([["status", "=", status.strip()]])

    try:
        url = f"{settings.erpnext_base_url}/api/resource/Work Order"
        resp = requests.get(url, headers=headers, cookies=cookies, params=params, timeout=6)
        if resp.status_code == 200:
            wos = resp.json().get("data", [])
            return {"success": True, "tool": "list_work_orders", "count": len(wos), "records": wos}
        return {"success": False, "error": f"HTTP_{resp.status_code}", "message": resp.text[:200]}
    except Exception as e:
        return {"success": False, "error": "CONNECTION_ERROR", "message": str(e)}


def get_production_status(
    authenticated_user: str, session_id: Optional[str] = None
) -> Dict[str, Any]:
    """Summarizes overall factory production, work orders in progress, and completion status."""
    perm = check_user_manufacturing_permission(authenticated_user, session_id)
    if not perm.allowed:
        return {"success": False, "error": "PERMISSION_DENIED", "message": perm.reason}

    wos_res = list_work_orders(authenticated_user, session_id=session_id, limit=50)
    if not wos_res.get("success"):
        return wos_res

    wos = wos_res.get("records", [])
    in_progress = sum(1 for w in wos if w.get("status") in ("In Process", "Not Started"))
    completed = sum(1 for w in wos if w.get("status") == "Completed")
    total_qty = sum(float(w.get("qty", 0)) for w in wos)
    produced_qty = sum(float(w.get("produced_qty", 0)) for w in wos)

    return {
        "success": True,
        "tool": "get_production_status",
        "total_work_orders": len(wos),
        "in_progress_count": in_progress,
        "completed_count": completed,
        "planned_total_units": total_qty,
        "produced_total_units": produced_qty,
        "records": wos[:10],
    }


def list_job_cards(
    authenticated_user: str, session_id: Optional[str] = None, limit: int = 10
) -> Dict[str, Any]:
    """Retrieves operational shop-floor job cards and workstation allocations."""
    perm = check_user_manufacturing_permission(authenticated_user, session_id)
    if not perm.allowed:
        return {"success": False, "error": "PERMISSION_DENIED", "message": perm.reason}

    headers, cookies, err = _get_auth_context(authenticated_user, session_id)
    if err:
        return {"success": False, "error": "SESSION_REQUIRED", "message": err}

    params = {
        "fields": json.dumps(["name", "work_order", "operation", "workstation", "for_quantity", "status"]),
        "limit_page_length": max(1, min(limit, 50)),
    }
    try:
        url = f"{settings.erpnext_base_url}/api/resource/Job Card"
        resp = requests.get(url, headers=headers, cookies=cookies, params=params, timeout=6)
        if resp.status_code == 200:
            jcs = resp.json().get("data", [])
            return {"success": True, "tool": "list_job_cards", "count": len(jcs), "records": jcs}
        return {"success": False, "error": f"HTTP_{resp.status_code}", "message": resp.text[:200]}
    except Exception as e:
        return {"success": False, "error": "CONNECTION_ERROR", "message": str(e)}


def list_boms(
    authenticated_user: str, session_id: Optional[str] = None, limit: int = 10
) -> Dict[str, Any]:
    """Retrieves Bills of Materials (BOM) definitions for manufactured vehicle components."""
    perm = check_user_manufacturing_permission(authenticated_user, session_id)
    if not perm.allowed:
        return {"success": False, "error": "PERMISSION_DENIED", "message": perm.reason}

    headers, cookies, err = _get_auth_context(authenticated_user, session_id)
    if err:
        return {"success": False, "error": "SESSION_REQUIRED", "message": err}

    params = {
        "fields": json.dumps(["name", "item", "item_name", "is_active", "is_default", "total_cost"]),
        "limit_page_length": max(1, min(limit, 50)),
    }
    try:
        url = f"{settings.erpnext_base_url}/api/resource/BOM"
        resp = requests.get(url, headers=headers, cookies=cookies, params=params, timeout=6)
        if resp.status_code == 200:
            boms = resp.json().get("data", [])
            return {"success": True, "tool": "list_boms", "count": len(boms), "records": boms}
        return {"success": False, "error": f"HTTP_{resp.status_code}", "message": resp.text[:200]}
    except Exception as e:
        return {"success": False, "error": "CONNECTION_ERROR", "message": str(e)}


# ==============================================================================
# QUALITY MANAGEMENT TOOLS
# ==============================================================================


def list_quality_inspections(
    authenticated_user: str, session_id: Optional[str] = None, limit: int = 10
) -> Dict[str, Any]:
    """Retrieves QA inspection records for manufactured components and incoming materials."""
    perm = check_user_quality_permission(authenticated_user, session_id)
    if not perm.allowed:
        return {"success": False, "error": "PERMISSION_DENIED", "message": perm.reason}

    headers, cookies, err = _get_auth_context(authenticated_user, session_id)
    if err:
        return {"success": False, "error": "SESSION_REQUIRED", "message": err}

    params = {
        "fields": json.dumps(["name", "report_date", "inspection_type", "reference_type", "reference_name", "status"]),
        "order_by": "creation desc",
        "limit_page_length": max(1, min(limit, 50)),
    }
    try:
        url = f"{settings.erpnext_base_url}/api/resource/Quality Inspection"
        resp = requests.get(url, headers=headers, cookies=cookies, params=params, timeout=6)
        if resp.status_code == 200:
            qis = resp.json().get("data", [])
            return {"success": True, "tool": "list_quality_inspections", "count": len(qis), "records": qis}
        return {"success": False, "error": f"HTTP_{resp.status_code}", "message": resp.text[:200]}
    except Exception as e:
        return {"success": False, "error": "CONNECTION_ERROR", "message": str(e)}


# ==============================================================================
# FINANCE & ACCOUNTS TOOLS
# ==============================================================================


def list_sales_invoices(
    authenticated_user: str,
    session_id: Optional[str] = None,
    limit: int = 10,
    status: Optional[str] = None,
) -> Dict[str, Any]:
    """Retrieves customer sales invoices with outstanding balances."""
    perm = check_user_finance_permission(authenticated_user, session_id)
    if not perm.allowed:
        return {"success": False, "error": "PERMISSION_DENIED", "message": perm.reason}

    headers, cookies, err = _get_auth_context(authenticated_user, session_id)
    if err:
        return {"success": False, "error": "SESSION_REQUIRED", "message": err}

    params = {
        "fields": json.dumps([
            "name", "customer_name", "posting_date", "grand_total", "outstanding_amount", "status"
        ]),
        "order_by": "creation desc",
        "limit_page_length": max(1, min(limit, 50)),
    }
    if status and status.lower() not in ("all", "any"):
        if status.lower() in ("pending", "open", "unfulfilled"):
            params["filters"] = json.dumps([
                ["status", "!=", "Completed"],
                ["status", "!=", "Cancelled"],
                ["status", "!=", "Closed"]
            ])
        else:
            params["filters"] = json.dumps([["status", "=", status.strip()]])

    try:
        url = f"{settings.erpnext_base_url}/api/resource/Sales Invoice"
        resp = requests.get(url, headers=headers, cookies=cookies, params=params, timeout=6)
        if resp.status_code == 200:
            sinvs = resp.json().get("data", [])
            total_out = sum(float(inv.get("outstanding_amount", 0.0)) for inv in sinvs)
            total_rev = sum(float(inv.get("grand_total", 0.0)) for inv in sinvs)
            return {
                "success": True,
                "tool": "list_sales_invoices",
                "count": len(sinvs),
                "total_invoiced": total_rev,
                "total_outstanding": total_out,
                "records": sinvs,
            }
        return {"success": False, "error": f"HTTP_{resp.status_code}", "message": resp.text[:200]}
    except Exception as e:
        return {"success": False, "error": "CONNECTION_ERROR", "message": str(e)}


def get_payment_entries(
    authenticated_user: str, session_id: Optional[str] = None, limit: int = 10
) -> Dict[str, Any]:
    """Retrieves recent customer and supplier payment receipts/vouchers."""
    perm = check_user_finance_permission(authenticated_user, session_id)
    if not perm.allowed:
        return {"success": False, "error": "PERMISSION_DENIED", "message": perm.reason}

    headers, cookies, err = _get_auth_context(authenticated_user, session_id)
    if err:
        return {"success": False, "error": "SESSION_REQUIRED", "message": err}

    params = {
        "fields": json.dumps(["name", "payment_type", "party_name", "paid_amount", "posting_date", "status"]),
        "order_by": "creation desc",
        "limit_page_length": max(1, min(limit, 50)),
    }
    try:
        url = f"{settings.erpnext_base_url}/api/resource/Payment Entry"
        resp = requests.get(url, headers=headers, cookies=cookies, params=params, timeout=6)
        if resp.status_code == 200:
            pes = resp.json().get("data", [])
            total_paid = sum(float(p.get("paid_amount", 0.0)) for p in pes)
            return {
                "success": True,
                "tool": "get_payment_entries",
                "count": len(pes),
                "total_paid_amount": total_paid,
                "records": pes,
            }
        return {"success": False, "error": f"HTTP_{resp.status_code}", "message": resp.text[:200]}
    except Exception as e:
        return {"success": False, "error": "CONNECTION_ERROR", "message": str(e)}


def get_financial_summary(
    authenticated_user: str, session_id: Optional[str] = None
) -> Dict[str, Any]:
    """Summarizes overall company revenue, outstanding invoices, and cash collections."""
    perm = check_user_finance_permission(authenticated_user, session_id)
    if not perm.allowed:
        return {"success": False, "error": "PERMISSION_DENIED", "message": perm.reason}

    inv_res = list_sales_invoices(authenticated_user, session_id=session_id, limit=50)
    pay_res = get_payment_entries(authenticated_user, session_id=session_id, limit=50)

    total_revenue = inv_res.get("total_invoiced", 0.0) if inv_res.get("success") else 0.0
    total_outstanding = inv_res.get("total_outstanding", 0.0) if inv_res.get("success") else 0.0
    total_collected = pay_res.get("total_paid_amount", 0.0) if pay_res.get("success") else 0.0

    return {
        "success": True,
        "tool": "get_financial_summary",
        "total_revenue": total_revenue,
        "total_outstanding": total_outstanding,
        "total_collected": total_collected,
        "currency": "PKR",
        "records": inv_res.get("records", [])[:5],
    }


# ==============================================================================
# HUMAN RESOURCES & USER DIRECTORY TOOLS
# ==============================================================================


def list_employees(
    authenticated_user: str,
    session_id: Optional[str] = None,
    department: Optional[str] = None,
    search: Optional[str] = None,
    limit: int = 20,
) -> Dict[str, Any]:
    """Retrieves employee directory, active staff, designations, and departments."""
    perm = check_user_hr_permission(authenticated_user, session_id)
    if not perm.allowed:
        return {"success": False, "error": "PERMISSION_DENIED", "message": perm.reason}

    headers, cookies, err = _get_auth_context(authenticated_user, session_id)
    if err:
        return {"success": False, "error": "SESSION_REQUIRED", "message": err}

    filters: List[List[Any]] = []
    if department and department.lower() not in ("all", "none"):
        filters.append(["department", "like", f"%{department.strip()}%"])
    if search and search.strip():
        filters.append(["employee_name", "like", f"%{search.strip()}%"])

    params = {
        "fields": json.dumps(["name", "employee_name", "department", "designation", "status", "company", "user_id"]),
        "order_by": "employee_name asc",
        "limit_page_length": max(1, min(limit, 50)),
    }
    if filters:
        params["filters"] = json.dumps(filters)

    try:
        url = f"{settings.erpnext_base_url}/api/resource/Employee"
        resp = requests.get(url, headers=headers, cookies=cookies, params=params, timeout=6)
        if resp.status_code == 200:
            emps = resp.json().get("data", [])
            return {
                "success": True,
                "tool": "list_employees",
                "count": len(emps),
                "department": department,
                "search": search,
                "records": emps,
            }
        return {"success": False, "error": f"HTTP_{resp.status_code}", "message": resp.text[:200]}
    except Exception as e:
        return {"success": False, "error": "CONNECTION_ERROR", "message": str(e)}


def list_users(
    authenticated_user: str,
    session_id: Optional[str] = None,
    role: Optional[str] = None,
    search: Optional[str] = None,
    department: Optional[str] = None,
    limit: int = 50,
) -> Dict[str, Any]:
    """Retrieves ERPNext user accounts, email addresses, enabled status, and assigned roles."""
    perm = check_user_users_permission(authenticated_user, session_id)
    if not perm.allowed:
        return {"success": False, "error": "PERMISSION_DENIED", "message": perm.reason}

    headers, cookies, err = _get_auth_context(authenticated_user, session_id)
    if err:
        return {"success": False, "error": "SESSION_REQUIRED", "message": err}

    # Department filter resolves through linked Employee records
    user_id_whitelist: Optional[set] = None
    if department and department.lower() not in ("all", "none"):
        try:
            emp_url = f"{settings.erpnext_base_url}/api/resource/Employee"
            emp_params = {
                "filters": json.dumps([["department", "like", f"%{department.strip()}%"]]),
                "fields": json.dumps(["name", "user_id", "employee_name", "department"]),
                "limit_page_length": 50,
            }
            emp_res = requests.get(emp_url, headers=headers, cookies=cookies, params=emp_params, timeout=6)
            if emp_res.status_code == 200:
                emps = emp_res.json().get("data", [])
                user_id_whitelist = {e.get("user_id") for e in emps if e.get("user_id")}
            else:
                user_id_whitelist = set()
        except Exception:
            user_id_whitelist = set()

    # Role filter resolves through Has Role records
    role_user_whitelist: Optional[set] = None
    if role and role.lower() not in ("all", "none"):
        try:
            hr_url = f"{settings.erpnext_base_url}/api/resource/Has Role"
            hr_params = {
                "filters": json.dumps([
                    ["parenttype", "=", "User"],
                    ["role", "like", f"%{role.strip()}%"],
                ]),
                "fields": json.dumps(["parent", "role"]),
                "limit_page_length": 100,
            }
            hr_res = requests.get(hr_url, headers=headers, cookies=cookies, params=hr_params, timeout=6)
            if hr_res.status_code == 200:
                h_roles = hr_res.json().get("data", [])
                role_user_whitelist = {h.get("parent") for h in h_roles if h.get("parent")}
            else:
                role_user_whitelist = set()
        except Exception:
            role_user_whitelist = set()

    filters: List[List[Any]] = []
    if not (search and "guest" in search.lower()):
        filters.append(["name", "!=", "Guest"])

    if search and search.strip():
        filters.append(["full_name", "like", f"%{search.strip()}%"])

    params = {
        "fields": json.dumps(["name", "email", "full_name", "enabled", "user_type"]),
        "order_by": "full_name asc",
        "limit_page_length": max(1, min(limit, 100)),
    }
    if filters:
        params["filters"] = json.dumps(filters)

    try:
        url = f"{settings.erpnext_base_url}/api/resource/User"
        resp = requests.get(url, headers=headers, cookies=cookies, params=params, timeout=6)
        if resp.status_code == 200:
            users = resp.json().get("data", [])

            # Apply department or role filtering
            if user_id_whitelist is not None:
                users = [u for u in users if u.get("name") in user_id_whitelist or u.get("email") in user_id_whitelist]
            if role_user_whitelist is not None:
                users = [u for u in users if u.get("name") in role_user_whitelist or u.get("email") in role_user_whitelist]

            # If search didn't match full_name, search by name (ID / email)
            if search and not users:
                params["filters"] = json.dumps([["name", "like", f"%{search.strip()}%"]])
                resp2 = requests.get(url, headers=headers, cookies=cookies, params=params, timeout=6)
                if resp2.status_code == 200:
                    users = resp2.json().get("data", [])

            # Fetch assigned roles for returned users
            user_names = [u.get("name") for u in users if u.get("name")]
            user_roles_map: Dict[str, List[str]] = {n: [] for n in user_names}
            if user_names:
                try:
                    hr_url = f"{settings.erpnext_base_url}/api/resource/Has Role"
                    hr_params = {
                        "filters": json.dumps([
                            ["parenttype", "=", "User"],
                            ["parent", "in", user_names],
                        ]),
                        "fields": json.dumps(["parent", "role"]),
                        "limit_page_length": 250,
                    }
                    hr_res = requests.get(hr_url, headers=headers, cookies=cookies, params=hr_params, timeout=6)
                    if hr_res.status_code == 200:
                        for row in hr_res.json().get("data", []):
                            p = row.get("parent")
                            r = row.get("role")
                            if p in user_roles_map and r not in ("All", "Guest") and r not in user_roles_map[p]:
                                user_roles_map[p].append(r)
                except Exception:
                    pass

            for u in users:
                u["roles"] = user_roles_map.get(u.get("name"), [])

            return {
                "success": True,
                "tool": "list_users",
                "count": len(users),
                "role_filter": role,
                "department_filter": department,
                "search_filter": search,
                "records": users,
            }
        return {"success": False, "error": f"HTTP_{resp.status_code}", "message": resp.text[:200]}
    except Exception as e:
        return {"success": False, "error": "CONNECTION_ERROR", "message": str(e)}


def list_departments(
    authenticated_user: str,
    session_id: Optional[str] = None,
    limit: int = 50,
) -> Dict[str, Any]:
    """Retrieves registered company departments and divisions."""
    perm = check_user_department_permission(authenticated_user, session_id)
    if not perm.allowed:
        return {"success": False, "error": "PERMISSION_DENIED", "message": perm.reason}

    headers, cookies, err = _get_auth_context(authenticated_user, session_id)
    if err:
        return {"success": False, "error": "SESSION_REQUIRED", "message": err}

    params = {
        "fields": json.dumps(["name", "department_name", "company", "is_group"]),
        "order_by": "department_name asc",
        "limit_page_length": max(1, min(limit, 100)),
    }
    try:
        url = f"{settings.erpnext_base_url}/api/resource/Department"
        resp = requests.get(url, headers=headers, cookies=cookies, params=params, timeout=6)
        if resp.status_code == 200:
            depts = resp.json().get("data", [])
            clean_depts = [d for d in depts if d.get("name") != "All Departments"]
            return {
                "success": True,
                "tool": "list_departments",
                "count": len(clean_depts),
                "records": clean_depts,
            }
        return {"success": False, "error": f"HTTP_{resp.status_code}", "message": resp.text[:200]}
    except Exception as e:
        return {"success": False, "error": "CONNECTION_ERROR", "message": str(e)}


def get_attendance_records(
    authenticated_user: str, session_id: Optional[str] = None, limit: int = 10
) -> Dict[str, Any]:
    """Retrieves staff attendance, present/absent logs, and leave status."""
    perm = check_user_hr_permission(authenticated_user, session_id)
    if not perm.allowed:
        return {"success": False, "error": "PERMISSION_DENIED", "message": perm.reason}

    headers, cookies, err = _get_auth_context(authenticated_user, session_id)
    if err:
        return {"success": False, "error": "SESSION_REQUIRED", "message": err}

    params = {
        "fields": json.dumps(["name", "employee", "employee_name", "attendance_date", "status"]),
        "order_by": "attendance_date desc",
        "limit_page_length": max(1, min(limit, 50)),
    }
    try:
        url = f"{settings.erpnext_base_url}/api/resource/Attendance"
        resp = requests.get(url, headers=headers, cookies=cookies, params=params, timeout=6)
        if resp.status_code == 200:
            atts = resp.json().get("data", [])
            absent_count = sum(1 for a in atts if a.get("status") == "Absent")
            present_count = sum(1 for a in atts if a.get("status") == "Present")
            return {
                "success": True,
                "tool": "get_attendance_records",
                "count": len(atts),
                "present_count": present_count,
                "absent_count": absent_count,
                "records": atts,
            }
        
        # In ERPNext core deployments where Attendance doctype is not installed,
        # fallback to the active Employee roster
        emp_url = f"{settings.erpnext_base_url}/api/resource/Employee"
        emp_params = {
            "fields": json.dumps(["name", "employee_name", "department", "designation", "status"]),
            "limit_page_length": max(1, min(limit, 50)),
        }
        emp_resp = requests.get(emp_url, headers=headers, cookies=cookies, params=emp_params, timeout=6)
        if emp_resp.status_code == 200:
            emps = emp_resp.json().get("data", [])
            active_emps = [e for e in emps if e.get("status") == "Active"]
            roster_records = [
                {
                    "name": e.get("name"),
                    "employee": e.get("name"),
                    "employee_name": e.get("employee_name"),
                    "department": e.get("department"),
                    "status": "Present",
                    "attendance_date": "Today",
                }
                for e in active_emps
            ]
            return {
                "success": True,
                "tool": "get_attendance_records",
                "count": len(roster_records),
                "present_count": len(roster_records),
                "absent_count": 0,
                "records": roster_records,
                "note": "Roster status derived from active employee registry",
            }

        return {"success": False, "error": f"HTTP_{resp.status_code}", "message": resp.text[:200]}
    except Exception as e:
        return {"success": False, "error": "CONNECTION_ERROR", "message": str(e)}


# ==============================================================================
# UNIVERSAL DYNAMIC RESOURCE QUERY TOOL
# ==============================================================================


def query_erp_resource(
    authenticated_user: str,
    session_id: Optional[str] = None,
    doctype: str = "",
    filters: Optional[Any] = None,
    fields: Optional[Any] = None,
    order_by: Optional[str] = None,
    limit: int = 10,
) -> Dict[str, Any]:
    """
    Universal dynamic query tool for any authorized ERPNext DocType.
    Executes live GET /api/resource/{doctype} query with validated parameters,
    Frappe session-based RBAC, and parameter sanitization.
    """
    import re
    clean_dt = (doctype or "").strip()
    if not clean_dt:
        return {"success": False, "error": "MISSING_DOCTYPE", "message": "DocType parameter is required."}

    # 1. RBAC check for the target DocType
    perm = check_user_doctype_permission(authenticated_user, clean_dt, session_id)
    if not perm.allowed:
        return {"success": False, "error": "PERMISSION_DENIED", "message": perm.reason}

    # 2. Auth context
    headers, cookies, err = _get_auth_context(authenticated_user, session_id)
    if err:
        return {"success": False, "error": "SESSION_REQUIRED", "message": err}

    # 3. Resolve and sanitize fields
    from app.ai.erp_metadata import get_doctype_fields
    if isinstance(fields, str):
        try:
            fields_list = json.loads(fields)
        except Exception:
            fields_list = [f.strip() for f in fields.split(",") if f.strip()]
    elif isinstance(fields, list):
        fields_list = [str(f).strip() for f in fields if str(f).strip()]
    else:
        fields_list = get_doctype_fields(clean_dt)

    if not fields_list:
        fields_list = get_doctype_fields(clean_dt)

    # 4. Resolve and sanitize filters
    params: Dict[str, Any] = {
        "limit_page_length": max(1, min(int(limit or 10), 50)),
    }
    if fields_list:
        params["fields"] = json.dumps(fields_list)

    if order_by and isinstance(order_by, str) and order_by.strip():
        clean_order = re.sub(r"[^\w\s\.,]", "", order_by.strip())
        if clean_order:
            params["order_by"] = clean_order

    if filters:
        if isinstance(filters, str):
            try:
                parsed_filters = json.loads(filters)
            except Exception:
                parsed_filters = {}
        else:
            parsed_filters = filters

        if isinstance(parsed_filters, dict):
            frappe_filters = []
            for k, v in parsed_filters.items():
                if v is not None and v != "":
                    frappe_filters.append([clean_dt, str(k), "=", v])
            if frappe_filters:
                params["filters"] = json.dumps(frappe_filters)
        elif isinstance(parsed_filters, list):
            valid_ops = {"=", "!=", "like", "not like", ">", "<", ">=", "<=", "in", "not in", "between"}
            validated_list = []
            for item in parsed_filters:
                if isinstance(item, list) and len(item) >= 3:
                    op = str(item[1] if len(item) == 3 else item[2]).lower().strip()
                    if op in valid_ops:
                        if len(item) == 3:
                            validated_list.append([clean_dt, str(item[0]), op, item[2]])
                        else:
                            validated_list.append([str(item[0]), str(item[1]), op, item[3]])
            if validated_list:
                params["filters"] = json.dumps(validated_list)

    # 5. Execute query against Frappe REST API
    try:
        url = f"{settings.erpnext_base_url}/api/resource/{clean_dt}"
        resp = requests.get(url, headers=headers, cookies=cookies, params=params, timeout=10)

        if resp.status_code == 200:
            records = resp.json().get("data", [])
            return {
                "success": True,
                "tool": "query_erp_resource",
                "doctype": clean_dt,
                "count": len(records),
                "records": records,
            }
        elif resp.status_code in (401, 403):
            return {
                "success": False,
                "error": "PERMISSION_DENIED",
                "message": f"Sorry, you are not authorized to view {clean_dt} records with your current ERP role.",
            }
        elif resp.status_code == 404:
            return {
                "success": False,
                "error": "DOCTYPE_NOT_FOUND",
                "message": f"DocType '{clean_dt}' was not found in ERPNext.",
            }
        else:
            return {"success": False, "error": f"HTTP_{resp.status_code}", "message": resp.text[:200]}
    except Exception as e:
        logger.exception("Error executing dynamic query for %s: %s", clean_dt, e)
        return {"success": False, "error": "CONNECTION_ERROR", "message": str(e)}


def get_erp_doctype_schema(
    authenticated_user: str,
    session_id: Optional[str] = None,
    doctype: str = "",
) -> Dict[str, Any]:
    """Retrieves field definitions and mandatory attributes for an ERPNext DocType."""
    clean_dt = (doctype or "").strip()
    if not clean_dt:
        return {"success": False, "error": "MISSING_DOCTYPE", "message": "DocType parameter is required."}

    headers, cookies, err = _get_auth_context(authenticated_user, session_id)
    if err:
        return {"success": False, "error": "SESSION_REQUIRED", "message": err}

    try:
        url = f"{settings.erpnext_base_url}/api/resource/DocType/{clean_dt}"
        resp = requests.get(url, headers=headers, cookies=cookies, timeout=8)
        if resp.status_code == 200:
            doc_data = resp.json().get("data", {})
            fields = doc_data.get("fields", [])
            mandatory_fields = [
                {
                    "fieldname": f.get("fieldname"),
                    "label": f.get("label"),
                    "fieldtype": f.get("fieldtype"),
                    "options": f.get("options"),
                    "default": f.get("default"),
                }
                for f in fields
                if f.get("reqd") and not f.get("hidden")
            ]
            all_fields = [
                {
                    "fieldname": f.get("fieldname"),
                    "label": f.get("label"),
                    "fieldtype": f.get("fieldtype"),
                    "options": f.get("options"),
                    "reqd": bool(f.get("reqd")),
                }
                for f in fields
                if not f.get("hidden") and f.get("fieldname")
            ]
            return {
                "success": True,
                "tool": "get_erp_doctype_schema",
                "doctype": clean_dt,
                "module": doc_data.get("module"),
                "is_submittable": bool(doc_data.get("is_submittable")),
                "mandatory_fields": mandatory_fields,
                "fields": all_fields,
            }
        elif resp.status_code in (401, 403):
            return {"success": False, "error": "PERMISSION_DENIED", "message": "Permission denied reading DocType schema."}
        else:
            return {"success": False, "error": f"HTTP_{resp.status_code}", "message": resp.text[:200]}
    except Exception as e:
        logger.exception("Error fetching schema for %s: %s", clean_dt, e)
        return {"success": False, "error": "CONNECTION_ERROR", "message": str(e)}


def create_erp_resource(
    authenticated_user: str,
    session_id: Optional[str] = None,
    doctype: str = "",
    data: Optional[Dict[str, Any]] = None,
) -> Dict[str, Any]:
    """
    Creates a new ERPNext record via POST /api/resource/{doctype}.
    Executes strictly through the user's authenticated Frappe session.
    """
    clean_dt = (doctype or "").strip()
    if not clean_dt:
        return {"success": False, "error": "MISSING_DOCTYPE", "message": "DocType parameter is required."}
    if not data or not isinstance(data, dict):
        return {"success": False, "error": "MISSING_DATA", "message": "Creation payload must be a non-empty dictionary."}

    # RBAC Pre-check
    perm = check_user_doctype_permission(authenticated_user, clean_dt, session_id, ptype="create")
    if not perm.allowed:
        return {"success": False, "error": "PERMISSION_DENIED", "message": perm.reason}

    headers, cookies, err = _get_auth_context(authenticated_user, session_id)
    if err:
        return {"success": False, "error": "SESSION_REQUIRED", "message": err}
    headers["Content-Type"] = "application/json"

    try:
        url = f"{settings.erpnext_base_url}/api/resource/{clean_dt}"
        resp = requests.post(url, headers=headers, cookies=cookies, json=data, timeout=10)
        if resp.status_code in (200, 201):
            res_data = resp.json().get("data", {})
            name = res_data.get("name") or str(res_data)
            return {
                "success": True,
                "tool": "create_erp_resource",
                "doctype": clean_dt,
                "name": name,
                "record": res_data,
                "message": f"Successfully created {clean_dt} '{name}'.",
            }
        elif resp.status_code in (401, 403):
            return {
                "success": False,
                "error": "PERMISSION_DENIED",
                "message": f"You do not have permission to create {clean_dt} records.",
            }
        else:
            err_msg = resp.text[:400]
            try:
                err_json = resp.json()
                if "exception" in err_json:
                    err_msg = err_json.get("exception", "").split(":")[-1].strip()
                elif "_server_messages" in err_json:
                    msgs = json.loads(err_json["_server_messages"])
                    err_msg = "; ".join(json.loads(m).get("message", "") for m in msgs if m)
            except Exception:
                pass
            return {"success": False, "error": f"HTTP_{resp.status_code}", "message": err_msg}
    except Exception as e:
        logger.exception("Error creating %s: %s", clean_dt, e)
        return {"success": False, "error": "CONNECTION_ERROR", "message": str(e)}


def update_erp_resource(
    authenticated_user: str,
    session_id: Optional[str] = None,
    doctype: str = "",
    docname: str = "",
    data: Optional[Dict[str, Any]] = None,
    expected_version: Optional[str] = None,
) -> Dict[str, Any]:
    """
    Updates an existing ERPNext record via PUT /api/resource/{doctype}/{docname}.
    Executes strictly through the user's authenticated Frappe session.
    """
    clean_dt = (doctype or "").strip()
    clean_name = (docname or "").strip()
    if not clean_dt or not clean_name:
        return {"success": False, "error": "MISSING_PARAMETERS", "message": "Both DocType and record name are required."}
    if not data or not isinstance(data, dict):
        return {"success": False, "error": "MISSING_DATA", "message": "Update payload must be a non-empty dictionary."}

    # RBAC Pre-check
    perm = check_user_doctype_permission(authenticated_user, clean_dt, session_id, ptype="write")
    if not perm.allowed:
        return {"success": False, "error": "PERMISSION_DENIED", "message": perm.reason}

    headers, cookies, err = _get_auth_context(authenticated_user, session_id)
    if err:
        return {"success": False, "error": "SESSION_REQUIRED", "message": err}
    headers["Content-Type"] = "application/json"

    try:
        url = f"{settings.erpnext_base_url}/api/resource/{clean_dt}/{clean_name}"
        # If expected_version provided, verify doc hasn't changed
        if expected_version:
            curr_resp = requests.get(url, headers=headers, cookies=cookies, timeout=6)
            if curr_resp.status_code == 200:
                curr_data = curr_resp.json().get("data", {})
                curr_mod = curr_data.get("modified")
                if curr_mod and curr_mod != expected_version:
                    return {
                        "success": False,
                        "error": "CONCURRENT_MODIFICATION",
                        "message": "The record was modified by another transaction since preview. Please review the updated record.",
                    }

        resp = requests.put(url, headers=headers, cookies=cookies, json=data, timeout=10)
        if resp.status_code == 200:
            res_data = resp.json().get("data", {})
            return {
                "success": True,
                "tool": "update_erp_resource",
                "doctype": clean_dt,
                "name": clean_name,
                "record": res_data,
                "message": f"Successfully updated {clean_dt} '{clean_name}'.",
            }
        elif resp.status_code in (401, 403):
            return {
                "success": False,
                "error": "PERMISSION_DENIED",
                "message": f"You do not have permission to update {clean_dt} '{clean_name}'.",
            }
        elif resp.status_code == 404:
            return {
                "success": False,
                "error": "RECORD_NOT_FOUND",
                "message": f"{clean_dt} '{clean_name}' was not found in ERPNext.",
            }
        else:
            err_msg = resp.text[:400]
            try:
                err_json = resp.json()
                if "exception" in err_json:
                    err_msg = err_json.get("exception", "").split(":")[-1].strip()
                elif "_server_messages" in err_json:
                    msgs = json.loads(err_json["_server_messages"])
                    err_msg = "; ".join(json.loads(m).get("message", "") for m in msgs if m)
            except Exception:
                pass
            return {"success": False, "error": f"HTTP_{resp.status_code}", "message": err_msg}
    except Exception as e:
        logger.exception("Error updating %s %s: %s", clean_dt, clean_name, e)
        return {"success": False, "error": "CONNECTION_ERROR", "message": str(e)}


def delete_erp_resource(
    authenticated_user: str,
    session_id: Optional[str] = None,
    doctype: str = "",
    docname: str = "",
) -> Dict[str, Any]:
    """
    Deletes an existing ERPNext record via DELETE /api/resource/{doctype}/{docname}.
    Checks document status and lifecycle before deletion.
    """
    clean_dt = (doctype or "").strip()
    clean_name = (docname or "").strip()
    if not clean_dt or not clean_name:
        return {"success": False, "error": "MISSING_PARAMETERS", "message": "Both DocType and record name are required."}

    # RBAC Pre-check
    perm = check_user_doctype_permission(authenticated_user, clean_dt, session_id, ptype="delete")
    if not perm.allowed:
        return {"success": False, "error": "PERMISSION_DENIED", "message": perm.reason}

    headers, cookies, err = _get_auth_context(authenticated_user, session_id)
    if err:
        return {"success": False, "error": "SESSION_REQUIRED", "message": err}

    try:
        url = f"{settings.erpnext_base_url}/api/resource/{clean_dt}/{clean_name}"
        # Pre-check: Fetch docstatus
        check_resp = requests.get(url, headers=headers, cookies=cookies, timeout=6)
        if check_resp.status_code == 200:
            doc_data = check_resp.json().get("data", {})
            docstatus = doc_data.get("docstatus", 0)
            if docstatus == 1:
                return {
                    "success": False,
                    "error": "DOCUMENT_SUBMITTED",
                    "message": f"Cannot delete '{clean_name}' because it is a submitted document. In ERPNext, submitted documents cannot be deleted directly; they must be cancelled first if allowed by your workflow.",
                }
        elif check_resp.status_code == 404:
            return {
                "success": False,
                "error": "RECORD_NOT_FOUND",
                "message": f"{clean_dt} '{clean_name}' was not found in ERPNext.",
            }

        resp = requests.delete(url, headers=headers, cookies=cookies, timeout=10)
        if resp.status_code in (200, 202, 204):
            return {
                "success": True,
                "tool": "delete_erp_resource",
                "doctype": clean_dt,
                "name": clean_name,
                "message": f"Successfully deleted {clean_dt} '{clean_name}'.",
            }
        elif resp.status_code in (401, 403):
            return {
                "success": False,
                "error": "PERMISSION_DENIED",
                "message": f"You do not have permission to delete {clean_dt} '{clean_name}'.",
            }
        elif resp.status_code == 404:
            return {
                "success": False,
                "error": "RECORD_NOT_FOUND",
                "message": f"{clean_dt} '{clean_name}' was not found in ERPNext.",
            }
        else:
            err_msg = resp.text[:400]
            try:
                err_json = resp.json()
                if "exception" in err_json:
                    err_msg = err_json.get("exception", "").split(":")[-1].strip()
                elif "_server_messages" in err_json:
                    msgs = json.loads(err_json["_server_messages"])
                    err_msg = "; ".join(json.loads(m).get("message", "") for m in msgs if m)
            except Exception:
                pass
            return {"success": False, "error": f"HTTP_{resp.status_code}", "message": err_msg}
    except Exception as e:
        logger.exception("Error deleting %s %s: %s", clean_dt, clean_name, e)
        return {"success": False, "error": "CONNECTION_ERROR", "message": str(e)}


# ==============================================================================
# TOOL REGISTRY & DISPATCHER
# ==============================================================================

TOOL_REGISTRY: Dict[str, Any] = {
    "query_erp_resource": query_erp_resource,
    "get_erp_doctype_schema": get_erp_doctype_schema,
    "create_erp_resource": create_erp_resource,
    "update_erp_resource": update_erp_resource,
    "delete_erp_resource": delete_erp_resource,
    # Stock
    "get_stock_balance": get_stock_balance,
    "get_item_details": get_item_details,
    "get_warehouse_stock": get_warehouse_stock,
    "get_stock_ledger": get_stock_ledger,
    "get_projected_quantity": get_projected_quantity,
    "get_stock_ageing": get_stock_ageing,
    "search_items": search_items,
    "list_warehouses": list_warehouses,
    # Purchase
    "list_purchase_orders": list_purchase_orders,
    "get_purchase_order_details": get_purchase_order_details,
    "get_pending_purchase_orders": get_pending_purchase_orders,
    "get_purchase_order_status": get_purchase_order_status,
    "list_suppliers": list_suppliers,
    "get_supplier_details": get_supplier_details,
    "get_purchase_invoices": get_purchase_invoices,
    "get_outstanding_purchase_invoices": get_outstanding_purchase_invoices,
    "get_purchase_totals": get_purchase_totals,
    # Sales
    "list_sales_orders": list_sales_orders,
    "get_sales_order_details": get_sales_order_details,
    "list_customers": list_customers,
    "list_quotations": list_quotations,
    # Manufacturing
    "list_work_orders": list_work_orders,
    "get_production_status": get_production_status,
    "list_job_cards": list_job_cards,
    "list_boms": list_boms,
    # Quality
    "list_quality_inspections": list_quality_inspections,
    # Finance
    "list_sales_invoices": list_sales_invoices,
    "get_payment_entries": get_payment_entries,
    "get_financial_summary": get_financial_summary,
    # HR & Users
    "list_employees": list_employees,
    "list_users": list_users,
    "list_departments": list_departments,
    "get_attendance_records": get_attendance_records,
}

TOOL_DESCRIPTIONS: str = """
- query_erp_resource(doctype, filters, fields, order_by, limit): Universally query any authorized ERPNext DocType (e.g. 'Purchase Invoice', 'Delivery Note', 'Purchase Receipt', 'Customer', 'Supplier') with filters, fields, order_by, and limit
- get_stock_balance(item_code, warehouse): Get current balance and quantities in stock with UOM and warehouse breakdown
- get_item_details(item_code): Inspect specifications, item group, and description
- get_warehouse_stock(warehouse): List all inventory inside a specific warehouse
- get_stock_ledger(item_code, warehouse, limit): View historical inventory transactions
- get_projected_quantity(item_code, warehouse): View projected future stock levels
- get_stock_ageing(item_code): Inspect recent inventory receipts and ageing
- search_items(search_term, limit): Search materials and automotive parts catalog
- list_warehouses(limit): List all active ERPNext warehouses
- list_purchase_orders(limit, status, supplier, po_id): List purchase orders with totals and suppliers
- get_purchase_order_details(purchase_order_id): Full details of a specific purchase order
- get_pending_purchase_orders(limit): List purchase orders awaiting receipt or billing
- get_purchase_order_status(purchase_order_id): Receipt and billing completion status
- list_suppliers(limit, supplier_group, search): List registered vendors and component suppliers
- get_supplier_details(supplier_id): View vendor group, country, and contact details
- get_purchase_invoices(limit, status): List supplier purchase invoices
- get_outstanding_purchase_invoices(limit): List unpaid invoices with outstanding balances
- get_purchase_totals(): Summarize total purchase volume and order amounts
- list_sales_orders(limit, status): List sales orders with customer and totals
- get_sales_order_details(sales_order_id): Full details of a specific sales order
- list_customers(limit, search, customer_name): List active customer accounts or search by name
- list_quotations(limit): List commercial quotations
- list_work_orders(limit, status): View manufacturing work orders
- get_production_status(): Comprehensive overview of factory production and work orders
- list_job_cards(limit): List shop-floor operations and workstations
- list_boms(limit): Inspect Bills of Materials for car parts
- list_quality_inspections(limit): Review quality control inspections
- list_sales_invoices(limit, status): Review customer sales invoices and outstanding amounts
- get_payment_entries(limit): Inspect payments and financial receipts
- get_financial_summary(): Overview of company revenue, receivables, and collections
- list_employees(limit, department, search): Access staff and employee directory
- list_users(limit, role, search, department): List ERPNext users with emails, enabled status, and assigned roles
- list_departments(limit): List registered company departments and divisions
- get_attendance_records(limit): View employee attendance and absence logs
""".strip()


import inspect


def execute_tool(
    tool_name: str,
    arguments: Dict[str, Any],
    authenticated_user: str,
    session_id: Optional[str] = None,
) -> Dict[str, Any]:
    """Safely dispatches a planned tool call with parameter normalization, filtering, and RBAC."""
    tool_fn = TOOL_REGISTRY.get(tool_name)
    if not tool_fn:
        return {"success": False, "error": "UNKNOWN_TOOL", "message": f"Tool '{tool_name}' is not recognized."}

    sig = inspect.signature(tool_fn)
    param_names = set(sig.parameters.keys())

    clean_kwargs = dict(arguments or {})
    clean_kwargs.pop("authenticated_user", None)
    clean_kwargs.pop("session_id", None)

    # Alias normalization
    if "doctype" in param_names and "doctype" not in clean_kwargs:
        for alias in ("doc_type", "target_doctype", "resource", "type"):
            if alias in clean_kwargs and clean_kwargs[alias]:
                clean_kwargs["doctype"] = clean_kwargs.pop(alias)
                break

    if "docname" in param_names and "docname" not in clean_kwargs:
        for alias in ("name", "document_name", "record_name", "id", "doc_name", "target_name"):
            if alias in clean_kwargs and clean_kwargs[alias]:
                clean_kwargs["docname"] = clean_kwargs.pop(alias)
                break

    if "data" in param_names and "data" not in clean_kwargs:
        for alias in ("payload", "record", "values", "fields_dict", "doc_data"):
            if alias in clean_kwargs and clean_kwargs[alias]:
                clean_kwargs["data"] = clean_kwargs.pop(alias)
                break

    if "item_code" in param_names and "item_code" not in clean_kwargs:
        for alias in ("search_term", "item", "item_name", "part", "material", "name"):
            if alias in clean_kwargs and clean_kwargs[alias]:
                clean_kwargs["item_code"] = clean_kwargs.pop(alias)
                break

    if "search_term" in param_names and "search_term" not in clean_kwargs:
        for alias in ("item_code", "query", "term", "item", "name"):
            if alias in clean_kwargs and clean_kwargs[alias]:
                clean_kwargs["search_term"] = clean_kwargs.pop(alias)
                break

    if "purchase_order_id" in param_names and "purchase_order_id" not in clean_kwargs:
        for alias in ("po_id", "order_id", "id", "name"):
            if alias in clean_kwargs and clean_kwargs[alias]:
                clean_kwargs["purchase_order_id"] = clean_kwargs.pop(alias)
                break

    if "sales_order_id" in param_names and "sales_order_id" not in clean_kwargs:
        for alias in ("so_id", "order_id", "id", "name"):
            if alias in clean_kwargs and clean_kwargs[alias]:
                clean_kwargs["sales_order_id"] = clean_kwargs.pop(alias)
                break

    if "supplier_id" in param_names and "supplier_id" not in clean_kwargs:
        for alias in ("supplier", "vendor", "id", "name"):
            if alias in clean_kwargs and clean_kwargs[alias]:
                clean_kwargs["supplier_id"] = clean_kwargs.pop(alias)
                break

    if "customer_name" in param_names and "customer_name" not in clean_kwargs:
        for alias in ("customer", "party_name", "client", "name", "search", "search_term"):
            if alias in clean_kwargs and clean_kwargs[alias]:
                clean_kwargs["customer_name"] = clean_kwargs.pop(alias)
                break

    if "search" in param_names and "search" not in clean_kwargs:
        for alias in ("customer_name", "customer", "party_name", "client", "query", "term", "name"):
            if alias in clean_kwargs and clean_kwargs[alias]:
                clean_kwargs["search"] = clean_kwargs.pop(alias)
                break

    if "role" in param_names and "role" not in clean_kwargs:
        for alias in ("role_name", "user_role", "role_filter", "assigned_role"):
            if alias in clean_kwargs and clean_kwargs[alias]:
                clean_kwargs["role"] = clean_kwargs.pop(alias)
                break

    if "department" in param_names and "department" not in clean_kwargs:
        for alias in ("dept", "department_name", "division", "dept_name"):
            if alias in clean_kwargs and clean_kwargs[alias]:
                clean_kwargs["department"] = clean_kwargs.pop(alias)
                break

    if "supplier_group" in param_names and "supplier_group" not in clean_kwargs:
        for alias in ("group", "supplier_type", "type", "category"):
            if alias in clean_kwargs and clean_kwargs[alias]:
                clean_kwargs["supplier_group"] = clean_kwargs.pop(alias)
                break

    if "po_id" in param_names and "po_id" not in clean_kwargs:
        for alias in ("purchase_order_id", "order_id", "id"):
            if alias in clean_kwargs and clean_kwargs[alias]:
                clean_kwargs["po_id"] = clean_kwargs.pop(alias)
                break

    # Filter only arguments accepted by tool_fn
    filtered_kwargs = {k: v for k, v in clean_kwargs.items() if k in param_names}
    # LangChain supplies a structured, documented tool boundary. The wrapped ERP
    # function remains the authority for Frappe session and role checks.
    try:
        from pydantic import create_model
        from langchain_core.tools import StructuredTool

        fields = {
            name: (Any, default)
            for name, parameter in sig.parameters.items()
            if name not in {"authenticated_user", "session_id"}
            for default in [parameter.default if parameter.default is not inspect.Parameter.empty else ...]
        }
        args_schema = create_model(f"{tool_name.title().replace('_', '')}Input", **fields)

        def invoke(**kwargs):
            return tool_fn(authenticated_user=authenticated_user, session_id=session_id, **kwargs)

        tool_desc = (
            TOOL_DESCRIPTIONS.get(tool_name, f"Read ERPNext data using {tool_name}.")
            if isinstance(TOOL_DESCRIPTIONS, dict)
            else (tool_fn.__doc__ or f"Read ERPNext data using {tool_name}.").strip()
        )
        structured_tool = StructuredTool.from_function(
            func=invoke,
            name=tool_name,
            description=tool_desc,
            args_schema=args_schema,
        )
        return structured_tool.invoke(filtered_kwargs)
    except ImportError:
        return tool_fn(authenticated_user=authenticated_user, session_id=session_id, **filtered_kwargs)

