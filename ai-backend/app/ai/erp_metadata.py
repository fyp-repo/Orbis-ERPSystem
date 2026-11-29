"""
OrbisERP Dynamic ERPNext Metadata & DocType Registry
====================================================
Provides dynamic resolution, synonym mapping, and schema metadata for
universal natural language ERP queries across all ERPNext modules.
"""

import logging
import re
import requests
from typing import Any, Dict, List, Optional, Set, Tuple

logger = logging.getLogger("orbis.ai.erp_metadata")

# Supported ERPNext Modules and their primary DocTypes
ERP_MODULES: Dict[str, List[str]] = {
    "Accounts": [
        "Sales Invoice",
        "Purchase Invoice",
        "Payment Entry",
        "Journal Entry",
        "Account",
        "Cost Center",
    ],
    "Buying": [
        "Purchase Order",
        "Supplier",
        "Purchase Receipt",
        "Material Request",
        "Supplier Quotation",
    ],
    "Selling": [
        "Sales Order",
        "Customer",
        "Quotation",
        "Delivery Note",
        "Sales Partner",
    ],
    "Stock": [
        "Item",
        "Bin",
        "Warehouse",
        "Stock Entry",
        "Stock Ledger Entry",
        "Serial No",
        "Batch",
    ],
    "Manufacturing": [
        "Work Order",
        "BOM",
        "Job Card",
        "Workstation",
        "Operation",
    ],
    "Quality Management": [
        "Quality Inspection",
        "Quality Goal",
        "Quality Procedure",
    ],
    "HR": [
        "Employee",
        "Department",
        "Designation",
        "Attendance",
        "Leave Application",
    ],
    "Core": [
        "User",
        "Role",
    ],
}

# DocType to primary module reverse mapping
DOCTYPE_TO_MODULE: Dict[str, str] = {
    doctype: module
    for module, doctypes in ERP_MODULES.items()
    for doctype in doctypes
}

# Common default readable fields for tabular and speech presentation
DOCTYPE_DEFAULT_FIELDS: Dict[str, List[str]] = {
    "Purchase Invoice": ["name", "supplier", "posting_date", "grand_total", "status", "outstanding_amount"],
    "Sales Invoice": ["name", "customer", "posting_date", "grand_total", "status", "outstanding_amount"],
    "Purchase Order": ["name", "supplier", "transaction_date", "grand_total", "status"],
    "Sales Order": ["name", "customer", "transaction_date", "grand_total", "status", "delivery_status"],
    "Delivery Note": ["name", "customer", "posting_date", "status", "grand_total"],
    "Purchase Receipt": ["name", "supplier", "posting_date", "status", "grand_total"],
    "Material Request": ["name", "material_request_type", "status", "schedule_date"],
    "Supplier": ["name", "supplier_name", "supplier_group", "country"],
    "Customer": ["name", "customer_name", "customer_group", "territory"],
    "Item": ["name", "item_name", "item_group", "stock_uom"],
    "Warehouse": ["name", "warehouse_name", "company", "is_group"],
    "Bin": ["item_code", "warehouse", "actual_qty", "projected_qty", "stock_uom"],
    "Stock Ledger Entry": ["name", "item_code", "warehouse", "actual_qty", "posting_date"],
    "Work Order": ["name", "production_item", "qty", "produced_qty", "status", "planned_start_date"],
    "Job Card": ["name", "work_order", "operation", "workstation", "status"],
    "BOM": ["name", "item", "item_name", "quantity", "is_active", "is_default"],
    "Quality Inspection": ["name", "inspection_type", "reference_type", "reference_name", "status"],
    "Payment Entry": ["name", "payment_type", "party_type", "party", "paid_amount", "posting_date"],
    "Department": ["name", "department_name", "company"],
    "Employee": ["name", "employee_name", "department", "designation", "status"],
    "User": ["name", "full_name", "email", "enabled"],
    "Attendance": ["name", "employee", "employee_name", "attendance_date", "status"],
}

# Synonyms and keywords mapped to canonical DocTypes
# Order matters: more specific compound terms first
DOCTYPE_SYNONYMS: List[Tuple[str, str]] = [
    # Purchase Invoices
    ("purchase invoice", "Purchase Invoice"),
    ("purchase invoices", "Purchase Invoice"),
    ("vendor bill", "Purchase Invoice"),
    ("vendor bills", "Purchase Invoice"),
    ("vendor invoice", "Purchase Invoice"),
    ("vendor invoices", "Purchase Invoice"),
    ("supplier invoice", "Purchase Invoice"),
    ("supplier invoices", "Purchase Invoice"),
    ("supplier bill", "Purchase Invoice"),
    ("supplier bills", "Purchase Invoice"),
    ("unpaid bills", "Purchase Invoice"),
    ("pending invoices", "Purchase Invoice"),

    # Sales Invoices
    ("sales invoice", "Sales Invoice"),
    ("sales invoices", "Sales Invoice"),
    ("customer invoice", "Sales Invoice"),
    ("customer invoices", "Sales Invoice"),
    ("customer bill", "Sales Invoice"),
    ("customer bills", "Sales Invoice"),
    ("billing", "Sales Invoice"),

    # Purchase Orders
    ("purchase order", "Purchase Order"),
    ("purchase orders", "Purchase Order"),
    ("pending purchase orders", "Purchase Order"),
    ("po orders", "Purchase Order"),

    # Sales Orders
    ("sales order", "Sales Order"),
    ("sales orders", "Sales Order"),
    ("pending sales orders", "Sales Order"),
    ("recent sales", "Sales Order"),

    # Delivery & Dispatch
    ("delivery note", "Delivery Note"),
    ("delivery notes", "Delivery Note"),
    ("dispatch note", "Delivery Note"),
    ("dispatch notes", "Delivery Note"),
    ("dispatches", "Delivery Note"),

    # Purchase Receipts / GRN
    ("purchase receipt", "Purchase Receipt"),
    ("purchase receipts", "Purchase Receipt"),
    ("goods receipt", "Purchase Receipt"),
    ("goods receipts", "Purchase Receipt"),
    ("grn", "Purchase Receipt"),

    # Material Requests
    ("material request", "Material Request"),
    ("material requests", "Material Request"),
    ("indent", "Material Request"),
    ("indents", "Material Request"),
    ("requisition", "Material Request"),

    # Quotations
    ("quotation", "Quotation"),
    ("quotations", "Quotation"),
    ("sales quote", "Quotation"),
    ("sales quotes", "Quotation"),

    # Suppliers / Vendors
    ("supplier", "Supplier"),
    ("suppliers", "Supplier"),
    ("vendor", "Supplier"),
    ("vendors", "Supplier"),
    ("raw material suppliers", "Supplier"),

    # Customers
    ("customer", "Customer"),
    ("customers", "Customer"),
    ("client", "Customer"),
    ("clients", "Customer"),

    # Stock Reconciliation & Entries
    ("stock reconciliation", "Stock Reconciliation"),
    ("stock reconciliations", "Stock Reconciliation"),
    ("stock entry", "Stock Entry"),
    ("stock entries", "Stock Entry"),

    # Inventory & Items
    ("stock balance", "Bin"),
    ("inventory balance", "Bin"),
    ("stock level", "Bin"),
    ("stock levels", "Bin"),
    ("how many in stock", "Bin"),
    ("units in stock", "Bin"),
    ("available stock", "Bin"),
    ("stock of", "Bin"),
    ("stock for", "Bin"),
    ("check stock", "Bin"),
    ("in stock", "Bin"),
    ("windshield glass", "Bin"),
    ("shields classes", "Bin"),
    ("car-bumper", "Bin"),
    ("stock", "Bin"),
    ("inventory", "Bin"),
    ("item", "Item"),
    ("items", "Item"),
    ("products", "Item"),
    ("materials", "Item"),
    ("spare parts", "Item"),
    ("catalog", "Item"),
    ("warehouse", "Warehouse"),
    ("warehouses", "Warehouse"),
    ("stock ledger", "Stock Ledger Entry"),
    ("inventory transactions", "Stock Ledger Entry"),

    # Manufacturing
    ("work order", "Work Order"),
    ("work orders", "Work Order"),
    ("production order", "Work Order"),
    ("production orders", "Work Order"),
    ("job card", "Job Card"),
    ("job cards", "Job Card"),
    ("bill of materials", "BOM"),
    ("bills of materials", "BOM"),
    ("bom", "BOM"),
    ("boms", "BOM"),
    ("production status", "Work Order"),

    # Quality
    ("quality inspection", "Quality Inspection"),
    ("quality inspections", "Quality Inspection"),
    ("inspection results", "Quality Inspection"),
    ("qa inspection", "Quality Inspection"),

    # Finance & Payments
    ("financial revenue", "Sales Invoice"),
    ("revenue records", "Sales Invoice"),
    ("financial records", "Sales Invoice"),
    ("financial performance", "Sales Invoice"),
    ("revenue", "Sales Invoice"),
    ("payment entry", "Payment Entry"),
    ("payment entries", "Payment Entry"),
    ("payments", "Payment Entry"),
    ("receipts", "Payment Entry"),
    ("collections", "Payment Entry"),
    ("journal entry", "Journal Entry"),
    ("journal entries", "Journal Entry"),

    # HR & Users
    ("department", "Department"),
    ("departments", "Department"),
    ("divisions", "Department"),
    ("employee", "Employee"),
    ("employees", "Employee"),
    ("staff", "Employee"),
    ("attendance", "Attendance"),
    ("attendance record", "Attendance"),
    ("attendance records", "Attendance"),
    ("user", "User"),
    ("users", "User"),
    ("user account", "User"),
    ("user accounts", "User"),
]


# Pre-sort synonyms by length descending so longer/more specific phrases take precedence
# (e.g. "purchase invoice" matches before "invoice", "stock reconciliation" before "stock")
SORTED_DOCTYPE_SYNONYMS: List[Tuple[str, str]] = sorted(
    DOCTYPE_SYNONYMS, key=lambda x: len(x[0]), reverse=True
)


def resolve_canonical_doctype(query_text: str) -> Optional[str]:
    """
    Dynamically identifies the canonical ERPNext DocType from a natural language query.
    Matches multi-word specific phrases first (e.g. 'purchase invoice' before 'invoice' or 'purchase').
    """
    if not query_text:
        return None
    q = query_text.lower().strip()

    # Match longest/most specific synonym first
    for phrase, canonical in SORTED_DOCTYPE_SYNONYMS:
        if phrase in q:
            return canonical

    return None


def get_doctype_fields(doctype: str) -> List[str]:
    """Returns sensible default fields for a DocType."""
    return DOCTYPE_DEFAULT_FIELDS.get(doctype, ["name", "creation", "modified", "status"])


# Canonical mandatory/required fields for dynamic creation validation
DOCTYPE_MANDATORY_FIELDS: Dict[str, List[Dict[str, Any]]] = {
    "Supplier": [
        {"fieldname": "supplier_name", "label": "Supplier Name", "fieldtype": "Data", "required": True},
        {"fieldname": "supplier_group", "label": "Supplier Group", "fieldtype": "Link", "required": True, "default": "Local"},
    ],
    "Customer": [
        {"fieldname": "customer_name", "label": "Customer Name", "fieldtype": "Data", "required": True},
        {"fieldname": "customer_group", "label": "Customer Group", "fieldtype": "Link", "required": True, "default": "Individual"},
        {"fieldname": "territory", "label": "Territory", "fieldtype": "Link", "required": True, "default": "Pakistan"},
    ],
    "Item": [
        {"fieldname": "item_code", "label": "Item Code", "fieldtype": "Data", "required": True},
        {"fieldname": "item_name", "label": "Item Name", "fieldtype": "Data", "required": False},
        {"fieldname": "item_group", "label": "Item Group", "fieldtype": "Link", "required": True, "default": "Products"},
        {"fieldname": "stock_uom", "label": "Default Unit of Measure", "fieldtype": "Link", "required": True, "default": "Nos"},
    ],
    "Warehouse": [
        {"fieldname": "warehouse_name", "label": "Warehouse Name", "fieldtype": "Data", "required": True},
        {"fieldname": "company", "label": "Company", "fieldtype": "Link", "required": True, "default": "Orbis Car Manufacturing (Pvt.) Ltd."},
    ],
    "Department": [
        {"fieldname": "department_name", "label": "Department Name", "fieldtype": "Data", "required": True},
        {"fieldname": "company", "label": "Company", "fieldtype": "Link", "required": True, "default": "Orbis Car Manufacturing (Pvt.) Ltd."},
    ],
    "Material Request": [
        {"fieldname": "material_request_type", "label": "Material Request Type", "fieldtype": "Select", "required": True, "default": "Purchase"},
        {"fieldname": "schedule_date", "label": "Required By Date", "fieldtype": "Date", "required": True},
    ],
}


_DYNAMIC_DOCTYPE_CACHE: Dict[str, Dict[str, Any]] = {}


def fetch_live_doctype_schema(doctype: str) -> Optional[Dict[str, Any]]:
    """Dynamically fetches DocType schema from ERPNext REST API with thread-safe caching."""
    if not doctype or not isinstance(doctype, str):
        return None
    clean_dt = doctype.strip()
    if clean_dt in _DYNAMIC_DOCTYPE_CACHE:
        return _DYNAMIC_DOCTYPE_CACHE[clean_dt]
    try:
        from app.core.config import settings
        headers = {}
        if settings.erpnext_api_key and settings.erpnext_api_secret:
            headers["Authorization"] = f"token {settings.erpnext_api_key}:{settings.erpnext_api_secret}"
        resp = requests.get(
            f"{settings.erpnext_base_url}/api/resource/DocType/{clean_dt}",
            headers=headers,
            timeout=4,
        )
        if resp.status_code == 200:
            doc_data = resp.json().get("data", {})
            fields = doc_data.get("fields", [])
            mandatory: List[Dict[str, Any]] = []
            optional: List[Dict[str, Any]] = []
            for f in fields:
                if f.get("hidden"):
                    continue
                fn = f.get("fieldname")
                if not fn:
                    continue
                opts = f.get("options")
                opts_list = None
                if opts and isinstance(opts, str) and "\n" in opts:
                    opts_list = [o.strip() for o in opts.split("\n") if o.strip()]
                elif isinstance(opts, list):
                    opts_list = opts

                field_obj = {
                    "fieldname": fn,
                    "label": f.get("label") or fn.replace("_", " ").title(),
                    "fieldtype": f.get("fieldtype", "Data"),
                    "options": opts_list or opts,
                    "default": f.get("default"),
                    "required": bool(f.get("reqd")),
                }
                if f.get("reqd"):
                    mandatory.append(field_obj)
                else:
                    optional.append(field_obj)

            schema = {
                "doctype": clean_dt,
                "module": DOCTYPE_TO_MODULE.get(clean_dt) or doc_data.get("module") or "General",
                "mandatory_fields": mandatory,
                "optional_fields": optional[:20],
            }
            _DYNAMIC_DOCTYPE_CACHE[clean_dt] = schema
            return schema
    except Exception as e:
        logger.debug("Live DocType schema lookup for '%s' unavailable: %s", clean_dt, e)
    return None


def get_doctype_mandatory_fields(doctype: str) -> List[Dict[str, Any]]:
    """Returns mandatory creation fields for a canonical DocType."""
    live = fetch_live_doctype_schema(doctype)
    if live and live.get("mandatory_fields"):
        return live["mandatory_fields"]
    return DOCTYPE_MANDATORY_FIELDS.get(doctype, [
        {"fieldname": "name", "label": "Identifier / Name", "fieldtype": "Data", "required": True}
    ])


# Common optional fields for interactive detail collection
DOCTYPE_COMMON_OPTIONAL_FIELDS: Dict[str, List[Dict[str, Any]]] = {
    "Supplier": [
        {"fieldname": "country", "label": "Country", "fieldtype": "Data", "required": False, "default": "Pakistan"},
        {"fieldname": "email_id", "label": "Email Address", "fieldtype": "Data", "required": False},
        {"fieldname": "mobile_no", "label": "Mobile / Phone Number", "fieldtype": "Data", "required": False},
        {"fieldname": "tax_id", "label": "Tax ID / NTN", "fieldtype": "Data", "required": False},
        {"fieldname": "website", "label": "Website", "fieldtype": "Data", "required": False},
    ],
    "Customer": [
        {"fieldname": "customer_type", "label": "Customer Type", "fieldtype": "Select", "required": False, "options": ["Company", "Individual"], "default": "Company"},
        {"fieldname": "email_id", "label": "Email Address", "fieldtype": "Data", "required": False},
        {"fieldname": "mobile_no", "label": "Mobile / Phone Number", "fieldtype": "Data", "required": False},
        {"fieldname": "tax_id", "label": "Tax ID / NTN", "fieldtype": "Data", "required": False},
    ],
    "Item": [
        {"fieldname": "item_name", "label": "Item Name", "fieldtype": "Data", "required": False},
        {"fieldname": "description", "label": "Description", "fieldtype": "Text", "required": False},
        {"fieldname": "standard_rate", "label": "Standard Selling Rate", "fieldtype": "Currency", "required": False, "default": 0.0},
        {"fieldname": "opening_stock", "label": "Opening Stock", "fieldtype": "Float", "required": False, "default": 0},
    ],
    "Warehouse": [
        {"fieldname": "parent_warehouse", "label": "Parent Warehouse", "fieldtype": "Link", "required": False},
        {"fieldname": "is_group", "label": "Is Group Warehouse", "fieldtype": "Check", "required": False, "default": 0},
    ],
    "Department": [
        {"fieldname": "parent_department", "label": "Parent Department", "fieldtype": "Link", "required": False},
    ],
    "Material Request": [
        {"fieldname": "set_warehouse", "label": "Target Warehouse", "fieldtype": "Link", "required": False},
    ],
    "Employee": [
        {"fieldname": "first_name", "label": "First Name", "fieldtype": "Data", "required": True},
        {"fieldname": "department", "label": "Department", "fieldtype": "Link", "required": False},
        {"fieldname": "designation", "label": "Designation", "fieldtype": "Link", "required": False},
        {"fieldname": "cell_number", "label": "Cell Number", "fieldtype": "Data", "required": False},
        {"fieldname": "company_email", "label": "Company Email", "fieldtype": "Data", "required": False},
    ],
    "Purchase Order": [
        {"fieldname": "supplier", "label": "Supplier", "fieldtype": "Link", "required": True},
        {"fieldname": "schedule_date", "label": "Required By Date", "fieldtype": "Date", "required": False},
    ],
    "Sales Order": [
        {"fieldname": "customer", "label": "Customer", "fieldtype": "Link", "required": True},
        {"fieldname": "delivery_date", "label": "Delivery Date", "fieldtype": "Date", "required": False},
    ],
    "Work Order": [
        {"fieldname": "production_item", "label": "Production Item", "fieldtype": "Link", "required": True},
        {"fieldname": "qty", "label": "Quantity to Produce", "fieldtype": "Float", "required": True},
        {"fieldname": "bom_no", "label": "BOM No", "fieldtype": "Link", "required": False},
        {"fieldname": "planned_start_date", "label": "Planned Start Date", "fieldtype": "Date", "required": False},
    ],
}


def get_universal_doctype_fields(doctype: str) -> Dict[str, Any]:
    """
    Returns complete field schema for interactive forms:
    mandatory fields, optional fields, module, and doctype label.
    """
    live = fetch_live_doctype_schema(doctype)
    if live:
        return {
            "doctype": live["doctype"],
            "module": live["module"],
            "mandatory_fields": live["mandatory_fields"],
            "optional_fields": live["optional_fields"],
        }
    mandatory = get_doctype_mandatory_fields(doctype)
    optional = DOCTYPE_COMMON_OPTIONAL_FIELDS.get(doctype, [])
    module = DOCTYPE_TO_MODULE.get(doctype, "General")
    return {
        "doctype": doctype,
        "module": module,
        "mandatory_fields": mandatory,
        "optional_fields": optional,
    }


def resolve_operation_type(query_text: str) -> str:
    """
    Identifies the requested CRUD operation type: 'create', 'update', 'delete', or 'read'.
    Supports natural English and Urdu/Roman-Urdu variations.
    """
    if not query_text:
        return "read"
    q = query_text.lower().strip()

    # 1. DELETE check
    delete_patterns = [
        r"\b(delete|remove|erase|trash|discard|destroy|drop\s+record|purge|hatao|mitao|khatam\s+karo)\b",
    ]
    for pat in delete_patterns:
        if re.search(pat, q):
            # Guard against read questions like "what was deleted" or "can i delete"
            if not any(w in q for w in ("what was deleted", "show deleted", "list deleted", "how to delete", "can i delete")):
                return "delete"

    # 2. CREATE check
    create_patterns = [
        r"\b(create|add|register|make|insert|record\s+new|banao|darj\s+karo|add\s+karo)\b",
        r"\bnew\s+(?:supplier|customer|item|warehouse|department|invoice|order|quote|lead|entry|record)\b",
    ]
    for pat in create_patterns:
        if re.search(pat, q):
            # Guard against read queries like "what is new", "newest orders", "show newly created"
            if not any(w in q for w in ("what is new", "what's new", "newest", "show new", "list new", "newly", "how to create", "can i create")):
                return "create"

    # 3. UPDATE check
    update_patterns = [
        r"\b(update|change|modify|edit|set|correct|alter|replace|rename|revise|adjust|mark|switch|badlo|tabdeel|update\s+karo)\b",
    ]
    for pat in update_patterns:
        if re.search(pat, q):
            # Guard against read queries like "what changed", "show changes"
            if not any(w in q for w in ("what changed", "show changes", "list changes", "how to update", "can i update")):
                return "update"

    return "read"


def get_supported_doctypes_summary() -> str:
    """Returns a concise description of all supported ERPNext DocTypes and their modules."""
    lines = []
    for module, doctypes in ERP_MODULES.items():
        lines.append(f"{module}: {', '.join(doctypes)}")
    return "\n".join(lines)
