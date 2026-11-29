"""
OrbisERP AI Layer — Dynamic CRUD Intent & Parameter Parser
===========================================================
Parses natural language requests for ERP record creation, update, and deletion.
Extracts target DocType, record identifiers, field assignments, and detects missing mandatory fields.
"""

import datetime
import json
import re
from typing import Any, Dict, List, Optional, Tuple

MONTHS = {
    "january": 1, "jan": 1,
    "february": 2, "feb": 2,
    "march": 3, "mar": 3,
    "april": 4, "apr": 4,
    "may": 5,
    "june": 6, "jun": 6,
    "july": 7, "jul": 7,
    "august": 8, "aug": 8,
    "september": 9, "sep": 9, "sept": 9,
    "october": 10, "oct": 10,
    "november": 11, "nov": 11,
    "december": 12, "dec": 12,
}

MONTH_NAMES = {
    1: "January", 2: "February", 3: "March", 4: "April", 5: "May", 6: "June",
    7: "July", 8: "August", 9: "September", 10: "October", 11: "November", 12: "December"
}

WORD_DAYS = {
    "first": 1, "1st": 1, "one": 1,
    "second": 2, "2nd": 2, "two": 2,
    "third": 3, "3rd": 3, "three": 3,
    "fourth": 4, "4th": 4, "four": 4,
    "fifth": 5, "5th": 5, "five": 5,
    "sixth": 6, "6th": 6, "six": 6,
    "seventh": 7, "7th": 7, "seven": 7,
    "eighth": 8, "8th": 8, "eight": 8,
    "ninth": 9, "9th": 9, "nine": 9,
    "tenth": 10, "10th": 10, "ten": 10,
    "eleventh": 11, "11th": 11,
    "twelfth": 12, "12th": 12,
    "thirteenth": 13, "13th": 13,
    "fourteenth": 14, "14th": 14,
    "fifteenth": 15, "15th": 15,
    "sixteenth": 16, "16th": 16,
    "seventeenth": 17, "17th": 17,
    "eighteenth": 18, "18th": 18,
    "nineteenth": 19, "19th": 19,
    "twentieth": 20, "20th": 20,
    "twenty first": 21, "21st": 21,
    "twenty second": 22, "22nd": 22,
    "twenty third": 23, "23rd": 23,
    "twenty fourth": 24, "24th": 24,
    "twenty fifth": 25, "25th": 25,
    "twenty sixth": 26, "26th": 26,
    "twenty seventh": 27, "27th": 27,
    "twenty eighth": 28, "28th": 28,
    "twenty ninth": 29, "29th": 29,
    "thirtieth": 30, "30th": 30,
    "thirty first": 31, "31st": 31,
}


def parse_spoken_date(text: str) -> Tuple[Optional[str], Optional[str]]:
    """
    Parses spoken natural language dates into ISO format (YYYY-MM-DD).
    Returns (iso_date, clarification_needed_msg).
    If the date is ambiguous (e.g. '10 08 2005' where both components <= 12 and different),
    returns (None, clarification_message) asking user to clarify with month name.
    """
    if not text:
        return None, None
    t = text.strip()

    # 1. Day Month Year (word days: 'tenth of December 2005', 'first of January 2024')
    for w_day, d_val in sorted(WORD_DAYS.items(), key=lambda x: -len(x[0])):
        pat = rf'\b{re.escape(w_day)}(?:\s+of)?\s+([a-zA-Z]+)[,\s]+(\d{{4}})\b'
        m = re.search(pat, t, re.IGNORECASE)
        if m:
            m_name = m.group(1).lower()
            if m_name in MONTHS:
                try:
                    return datetime.date(int(m.group(2)), MONTHS[m_name], d_val).strftime("%Y-%m-%d"), None
                except ValueError:
                    return None, "Invalid day for that month."

    # 1b. Numeric Day Month Year (e.g. '10 December 2005', '10th of December 2005', '10-Dec-2005')
    m = re.search(r'\b(\d{1,2})(?:st|nd|rd|th)?(?:\s+of)?[\s\-]+([a-zA-Z]+)[,\s\-]+(\d{4})\b', t, re.IGNORECASE)
    if m:
        d, m_name, y = int(m.group(1)), m.group(2).lower(), int(m.group(3))
        if m_name in MONTHS:
            try:
                return datetime.date(y, MONTHS[m_name], d).strftime("%Y-%m-%d"), None
            except ValueError:
                return None, "Invalid day for that month."

    # 2. Month Day Year (e.g. 'December 10 2005', 'December 10th, 2005', 'Dec 10 2005')
    m = re.search(r'\b([a-zA-Z]+)[\s\-]+(\d{1,2})(?:st|nd|rd|th)?[,\s\-]+(\d{4})\b', t, re.IGNORECASE)
    if m:
        m_name, d, y = m.group(1).lower(), int(m.group(2)), int(m.group(3))
        if m_name in MONTHS:
            try:
                return datetime.date(y, MONTHS[m_name], d).strftime("%Y-%m-%d"), None
            except ValueError:
                return None, "Invalid day for that month."

    # 3. ISO format YYYY-MM-DD or YYYY/MM/DD
    m = re.search(r'\b(\d{4})[-/](\d{1,2})[-/](\d{1,2})\b', t)
    if m:
        y, mo, d = int(m.group(1)), int(m.group(2)), int(m.group(3))
        try:
            return datetime.date(y, mo, d).strftime("%Y-%m-%d"), None
        except ValueError:
            return None, "Invalid date."

    # 4. Numeric formats with 3 components (e.g. '10 08 2005', '10/08/2005', '10-08-2005', '25 08 2005')
    m = re.search(r'\b(\d{1,2})[-/\s\.]+(\d{1,2})[-/\s\.]+(\d{4})\b', t)
    if m:
        p1, p2, y = int(m.group(1)), int(m.group(2)), int(m.group(3))
        # Case A: p1 > 12 -> p1 must be day, p2 must be month (unambiguous)
        if p1 > 12 and 1 <= p2 <= 12:
            try:
                return datetime.date(y, p2, p1).strftime("%Y-%m-%d"), None
            except ValueError:
                return None, "Invalid day."
        # Case B: p2 > 12 -> p2 must be day, p1 must be month (unambiguous)
        elif p2 > 12 and 1 <= p1 <= 12:
            try:
                return datetime.date(y, p1, p2).strftime("%Y-%m-%d"), None
            except ValueError:
                return None, "Invalid day."
        # Case C: p1 == p2 (e.g. 05 05 2005 -> May 5, unambiguous)
        elif p1 == p2 and 1 <= p1 <= 12:
            try:
                return datetime.date(y, p1, p2).strftime("%Y-%m-%d"), None
            except ValueError:
                return None, "Invalid date."
        # Case D: Both <= 12 and different (e.g. 10 08 2005 -> August 10 vs October 8)
        elif 1 <= p1 <= 12 and 1 <= p2 <= 12:
            m1 = MONTH_NAMES.get(p2, str(p2))
            m2 = MONTH_NAMES.get(p1, str(p1))
            return None, f"Did you mean {p1} {m1} {y} or {p2} {m2} {y}? Please speak the date with the month name (for example, {p1} {m1} {y})."

    return None, None

from app.ai.erp_metadata import (
    DOCTYPE_TO_MODULE,
    get_doctype_mandatory_fields,
    resolve_canonical_doctype,
    resolve_operation_type,
)


FORBIDDEN_IDENTIFIERS = {
    "number", "phone", "email", "address", "country", "city", "status",
    "tax", "name", "group", "details", "record", "contact", "date",
    "price", "rate", "quantity", "qty", "territory", "uom", "category",
    "type", "description", "code", "id", "all", "the", "a", "an", "this", "that",
    "supplier", "customer", "employee", "user", "item", "warehouse", "department",
    "invoice", "order", "quotation", "receipt", "delivery note", "sales order", "purchase order",
    "material request", "purchase receipt", "stock entry",
    "records", "suppliers", "customers", "employees", "users", "items", "warehouses", "departments",
    "orders", "invoices", "quotations"
}


def extract_record_identifier(query: str, doctype: Optional[str] = None) -> Optional[str]:
    """
    Extracts document identifier or name from an update or delete query.
    Examples:
    - 'delete supplier Pak Auto Parts' -> 'Pak Auto Parts'
    - 'update customer Cust-0001 and set ...' -> 'Cust-0001'
    - 'change phone number of supplier Ahmed Motors' -> 'Ahmed Motors'
    - "change supplier ABC's phone number to 03001234567" -> 'ABC'
    - 'delete customer named John Doe' -> 'John Doe'
    - 'update supplier Live F14 Auto, change country to Japan' -> 'Live F14 Auto'
    - 'Change the supplier number' -> None (distinguishes field word from record ID)
    """
    q = query.strip()

    def _is_valid_id(cand: Optional[str]) -> bool:
        if not cand:
            return False
        c_low = cand.strip().lower()
        if not c_low or c_low in FORBIDDEN_IDENTIFIERS:
            return False
        if doctype and (c_low == doctype.lower() or c_low == f"{doctype.lower()}s"):
            return False
        return True

    # Pattern 0: Explicit document code format (e.g. CUST-0001, PINV-2026-0001, ACC-PINV-2026-00001, SUPP-001)
    m_code = re.search(r'\b([A-Z]{2,8}(?:-[A-Z0-9]+)+)\b', q)
    if m_code:
        code_cand = m_code.group(1).strip()
        if _is_valid_id(code_cand):
            return code_cand

    dt_phrase = re.escape(doctype.lower()) if doctype else r'(?:supplier|customer|employee|item|warehouse|department|invoice|order|quote|receipt|delivery note)'
    field_words = r'(?:and|to|set|with|change|update|modify|country|phone|email|address|city|territory|status|group|tax_id|details|number|contact)'
    boundary = rf'(?:\s*[,:;]|\s+{field_words}\b|\.|\?|$)'

    # Pattern 1: Possessive format: "supplier ABC's phone number" or "customer XYZ's address"
    m_poss = re.search(rf"\b{dt_phrase}\s+(['\"]?)([a-zA-Z0-9\s\-]+?)\1(?:'s|\b's|\s+'s)\b", q, re.IGNORECASE)
    if m_poss:
        name = m_poss.group(2).strip()
        name = re.sub(r'^(?:the|an|a)\s+', '', name, flags=re.IGNORECASE).strip()
        if _is_valid_id(name):
            return name

    # Pattern 2: 'named <name>' or 'called <name>'
    m_named = re.search(rf'\b(?:named|called)\s+([\'"]?)([a-zA-Z0-9\s\-]+?)\1{boundary}', q, re.IGNORECASE)
    if m_named:
        name = m_named.group(2).strip()
        if _is_valid_id(name):
            return name

    # Pattern 3: '<verb> [the] <doctype> <identifier> [boundary]'
    pat = rf'\b(?:delete|remove|erase|update|modify|edit|change|set)\s+(?:the\s+)?{dt_phrase}\s+([\'"]?)([a-zA-Z0-9\s\-]+?)\1{boundary}'
    m = re.search(pat, q, re.IGNORECASE)
    if m:
        name = m.group(2).strip()
        name = re.sub(r'^(?:the|an|a)\s+', '', name, flags=re.IGNORECASE).strip()
        name = re.sub(rf'\s+{field_words}$', '', name, flags=re.IGNORECASE).strip()
        if _is_valid_id(name):
            return name

    # Pattern 4: 'of/for [the] <doctype> <identifier> [boundary]'
    pat_of = rf'\b(?:of|for)\s+(?:the\s+)?{dt_phrase}\s+([\'"]?)([a-zA-Z0-9\s\-]+?)\1{boundary}'
    m_of = re.search(pat_of, q, re.IGNORECASE)
    if m_of:
        name = m_of.group(2).strip()
        name = re.sub(r'^(?:the|an|a)\s+', '', name, flags=re.IGNORECASE).strip()
        name = re.sub(rf'\s+{field_words}$', '', name, flags=re.IGNORECASE).strip()
        if _is_valid_id(name):
            return name

    # Pattern 5: Direct '[the] <doctype> <identifier> [boundary]'
    pat_direct = rf'\b(?:the\s+)?{dt_phrase}\s+([\'"]?)([a-zA-Z0-9\s\-]+?)\1{boundary}'
    m_dir = re.search(pat_direct, q, re.IGNORECASE)
    if m_dir:
        name = m_dir.group(2).strip()
        name = re.sub(r'^(?:the|an|a)\s+', '', name, flags=re.IGNORECASE).strip()
        name = re.sub(rf'\s+{field_words}$', '', name, flags=re.IGNORECASE).strip()
        if _is_valid_id(name):
            return name

    return None


def extract_target_field_term(query: str, doctype: Optional[str] = None) -> Optional[str]:
    """
    Extracts the target field or property the user wants to inspect or update when the record
    identifier or new value is not fully specified.
    Examples:
    - 'Change the supplier number' -> 'number'
    - 'Change customer phone' -> 'phone'
    - 'Update supplier ABC address' -> 'address'
    """
    q = query.lower().strip()
    field_keywords = [
        "phone number", "contact number", "mobile number", "mobile", "phone",
        "tax id", "tax number", "ntn", "vat", "email address", "email",
        "supplier group", "customer group", "item group", "group",
        "country", "city", "address", "location", "territory",
        "number", "contact", "status", "rate", "price", "uom", "unit"
    ]
    for kw in field_keywords:
        if re.search(rf'\b{re.escape(kw)}\b', q):
            return kw
    return None

    return None


def extract_field_assignments(query: str, doctype: Optional[str] = None) -> Dict[str, Any]:
    """
    Extracts field-value assignments from natural language commands dynamically
    using live ERPNext DocType metadata when doctype is provided.
    Supports multiple field/value pairs in a single utterance.
    """
    fields: Dict[str, Any] = {}
    q = query.strip()
    if not q:
        return fields

    # Base fallback synonyms
    field_synonyms: Dict[str, List[str]] = {
        "phone": ["phone number", "phone", "contact number", "mobile", "telephone", "cell number"],
        "email": ["email address", "email", "mail"],
        "country": ["country"],
        "city": ["city"],
        "address": ["address", "location"],
        "territory": ["territory", "region"],
        "supplier_group": ["supplier group", "vendor group", "group"],
        "customer_group": ["customer group", "client group"],
        "supplier_name": ["supplier name", "vendor name"],
        "customer_name": ["customer name", "client name"],
        "item_name": ["item name", "product name"],
        "item_code": ["item code", "part number", "code"],
        "item_group": ["item group", "category"],
        "stock_uom": ["unit of measure", "uom", "unit"],
        "warehouse_name": ["warehouse name"],
        "department_name": ["department name"],
        "status": ["status"],
        "tax_id": ["tax id", "ntn", "vat number", "tax number"],
    }

    field_specs: Dict[str, Dict[str, Any]] = {}
    if doctype:
        try:
            from app.ai.erp_metadata import get_universal_doctype_fields
            doc_fields = get_universal_doctype_fields(doctype)
            all_specs = doc_fields.get("mandatory_fields", []) + doc_fields.get("optional_fields", [])
            for spec in all_specs:
                fn = spec.get("fieldname")
                lbl = spec.get("label") or fn
                if not fn:
                    continue
                field_specs[fn] = spec
                syns = set(field_synonyms.get(fn, []))
                syns.add(fn.lower())
                syns.add(fn.replace("_", " ").lower())
                syns.add(lbl.lower())
                if fn == "date_of_birth":
                    syns.update(["dob", "birth date", "birthday", "birthdate"])
                elif fn == "date_of_joining":
                    syns.update(["joining date", "join date", "hire date", "start date"])
                elif fn == "supplier_name":
                    syns.update(["supplier", "vendor", "vendor name"])
                elif fn == "customer_name":
                    syns.update(["customer", "client", "client name"])
                elif fn == "supplier_type":
                    syns.update(["vendor type", "supplier type"])
                field_synonyms[fn] = sorted(list(syns), key=lambda x: -len(x))
        except Exception:
            pass

    def _normalize_value(fn: str, val: str) -> Any:
        spec = field_specs.get(fn, {})
        ftype = spec.get("fieldtype", "Data")
        opts = spec.get("options")
        if ftype == "Select" and isinstance(opts, list):
            for opt in opts:
                if str(opt).lower() == val.lower():
                    return opt
        elif ftype == "Link" and opts == "Gender":
            v_low = val.lower()
            if v_low in ("male", "m"):
                return "Male"
            if v_low in ("female", "f"):
                return "Female"
            if v_low in ("other", "non-binary"):
                return "Other"
        elif ftype == "Link" and (opts == "Company" or fn == "company"):
            if "orbis" in val.lower() or "car" in val.lower():
                return "Orbis Car Manufacturing (Pvt.) Ltd."
        elif ftype in ("Int", "Float", "Currency"):
            cleaned_num = re.sub(r'[^\d\.\-]', '', val)
            if cleaned_num:
                try:
                    return int(cleaned_num) if ftype == "Int" else float(cleaned_num)
                except ValueError:
                    pass
        elif ftype == "Date":
            iso_d, _ = parse_spoken_date(val)
            if iso_d:
                return iso_d
        return val

    # 1. Clause-based extraction for multi-pair utterances
    clauses = re.split(r'[,;\.]|\s+\band\b\s+', q, flags=re.IGNORECASE)
    for cl in clauses:
        cl_clean = cl.strip()
        if not cl_clean:
            continue

        # Check Pattern A: 'change <field> of/for <target> to <val>'
        best_prep = None
        best_prep_len = 0
        for target_field, synonyms in field_synonyms.items():
            for syn in synonyms:
                pat_prep = rf'\b(?:set\s+|change\s+|update\s+)?{re.escape(syn)}\s+(?:of|for)\s+[a-zA-Z0-9\s\-]+?\s+(?:to\s+|=|as\s+|is\s+|:\s*)\s*([\'"]?)([a-zA-Z0-9\s\-@\.\+]+?)\1(?:\s+and|\s+with|,|\.|\?|$)'
                m_prep = re.search(pat_prep, cl_clean, re.IGNORECASE)
                if m_prep:
                    val = m_prep.group(2).strip()
                    if val and val.lower() not in ("the", "a", "an", "record", "supplier", "customer", "item"):
                        if len(syn) > best_prep_len:
                            best_prep = (target_field, val)
                            best_prep_len = len(syn)
        if best_prep:
            fields[best_prep[0]] = _normalize_value(best_prep[0], best_prep[1])
            continue

        # Check Pattern B: '<field> is <val>', 'set <field> to <val>', '<field>: <val>'
        best_match = None
        best_syn_len = 0
        for target_field, synonyms in field_synonyms.items():
            for syn in synonyms:
                pat = rf'^(?:the\s+|its\s+|their\s+)?(?:set\s+|change\s+|update\s+)?{re.escape(syn)}\s*(?:to\s+|=|as\s+|is\s+|:\s*|should\s+be\s+)\s*([\'"]?)([a-zA-Z0-9\s\-@\.\+:/]+?)\1$'
                m = re.match(pat, cl_clean, re.IGNORECASE)
                if m:
                    val = m.group(2).strip()
                    if val and val.lower() not in ("the", "a", "an", "record", "is"):
                        if len(syn) > best_syn_len:
                            best_match = (target_field, val)
                            best_syn_len = len(syn)
        if best_match:
            fields[best_match[0]] = _normalize_value(best_match[0], best_match[1])

    # 2. Fallback regex across full string for un-split inline phrases
    if not fields:
        for target_field, synonyms in field_synonyms.items():
            for syn in synonyms:
                pat = rf'\b(?:the\s+|its\s+|their\s+)?(?:set\s+|change\s+|update\s+)?{re.escape(syn)}\s*(?:to\s+|=|as\s+|is\s+|:\s*|should\s+be\s+)\s*([\'"]?)([a-zA-Z0-9\s\-@\.\+:/]+?)\1(?:\s+and|\s+with|,|\.|\?|$)'
                m = re.search(pat, q, re.IGNORECASE)
                if m:
                    val = m.group(2).strip()
                    if val and val.lower() not in ("the", "a", "an", "record"):
                        fields[target_field] = _normalize_value(target_field, val)
                        break

    # 3. Bare "name" conversational match if applicable
    m_bare_name = re.search(r'\b(?:the\s+|its\s+)?name\s*(?:is|:|=|\s+to)\s*([\'"]?)([a-zA-Z0-9\s\-]+?)\1(?:\s+and|,|\.|\?|$)', q, re.IGNORECASE)
    if m_bare_name:
        bare_name_val = m_bare_name.group(2).strip()
        if bare_name_val and bare_name_val.lower() not in ("the", "a", "an", "is"):
            if doctype == "Supplier" and "supplier_name" not in fields:
                fields["supplier_name"] = bare_name_val
            elif doctype == "Customer" and "customer_name" not in fields:
                fields["customer_name"] = bare_name_val
            elif doctype == "Item" and "item_code" not in fields:
                fields["item_code"] = bare_name_val
                fields["item_name"] = bare_name_val
            elif doctype == "Warehouse" and "warehouse_name" not in fields:
                fields["warehouse_name"] = bare_name_val
            elif doctype == "Department" and "department_name" not in fields:
                fields["department_name"] = bare_name_val

    # 4. Creation specific extractions: 'create a new <doctype> named <name>'
    m_create_name = re.search(
        r'\b(?:create|add|register|make)\s+(?:a\s+new\s+|new\s+|a\s+)?(?:supplier|customer|item|warehouse|department)\s+(?:named|called)\s+([\'"]?)([a-zA-Z0-9\s\-]+?)\1(?:\s+in|\s+with|\s+under|\.|\?|$)',
        q,
        re.IGNORECASE,
    )
    if m_create_name:
        extracted_name = m_create_name.group(2).strip()
        if doctype == "Supplier" and "supplier_name" not in fields:
            fields["supplier_name"] = extracted_name
        elif doctype == "Customer" and "customer_name" not in fields:
            fields["customer_name"] = extracted_name
        elif doctype == "Item" and "item_code" not in fields:
            fields["item_code"] = extracted_name
            fields["item_name"] = extracted_name
        elif doctype == "Warehouse" and "warehouse_name" not in fields:
            fields["warehouse_name"] = extracted_name
        elif doctype == "Department" and "department_name" not in fields:
            fields["department_name"] = extracted_name

    # 5. Check for group in creation: 'in <group> group' or 'under <group>'
    m_grp = re.search(r'\b(?:in|under)\s+([a-zA-Z0-9\s]+?)\s+(?:group|category)\b', q, re.IGNORECASE)
    if m_grp:
        grp_val = m_grp.group(1).strip()
        if doctype == "Supplier" and "supplier_group" not in fields:
            fields["supplier_group"] = grp_val
        elif doctype == "Customer" and "customer_group" not in fields:
            fields["customer_group"] = grp_val
        elif doctype == "Item" and "item_group" not in fields:
            fields["item_group"] = grp_val

    return fields


def extract_field_value_for_target(query: str, doctype: str, target_fieldname: str) -> Optional[Any]:
    """
    Extracts the value intended for target_fieldname from natural sentences or standalone spoken input.
    Examples:
    - target: first_name, query: 'The first name is Ali' -> 'Ali'
    - target: first_name, query: 'Ali' -> 'Ali'
    - target: first_name, query: 'Ayesha' -> 'Ayesha'
    - target: gender, query: 'male' -> 'Male'
    - target: supplier_name, query: 'Pak Auto Parts' -> 'Pak Auto Parts'
    - target: supplier_type, query: 'Company' -> 'Company'
    """
    q = query.strip()
    if not q:
        return None

    # 1. First attempt full assignment extraction
    assignments = extract_field_assignments(q, doctype)
    if target_fieldname in assignments:
        return assignments[target_fieldname]

    # 2. Retrieve metadata spec for target_fieldname
    from app.ai.erp_metadata import get_universal_doctype_fields
    meta = get_universal_doctype_fields(doctype)
    all_specs = meta.get("mandatory_fields", []) + meta.get("optional_fields", [])
    target_spec = next((s for s in all_specs if s.get("fieldname") == target_fieldname), None)
    if not target_spec:
        return None

    lbl = target_spec.get("label") or target_fieldname
    lbl_lower = lbl.lower()
    fn_lower = target_fieldname.lower()

    # Clean leading conversational prefixes like "the first name is", "first name is", "my first name is", "it is", "it's"
    cleaned = q
    prefix_patterns = [
        rf'^(?:the\s+|its\s+|my\s+)?(?:{re.escape(lbl_lower)}|{re.escape(fn_lower)}|field|value|name)\s*(?:is\s+|to\s+|as\s+|:\s*|=\s*|should\s+be\s+)',
        rf'^(?:set|change|update)\s+(?:the\s+)?(?:{re.escape(lbl_lower)}|{re.escape(fn_lower)})\s*(?:to\s+|as\s+|is\s+|:\s*|=\s*)',
        r'^(?:it\s+is|it\'s|its|is|the)\s+',
    ]
    for pat in prefix_patterns:
        cleaned = re.sub(pat, '', cleaned, flags=re.IGNORECASE).strip()

    # Strip trailing punctuation and quotes
    cleaned = re.sub(r'[\.,;!\?\'\"]+$', '', cleaned).strip()
    cleaned = re.sub(r'^[\'\"]+', '', cleaned).strip()

    if not cleaned:
        return None

    # Check for cancellation, continue words, operational intent words, or conversational questions
    if cleaned.lower() in ("cancel", "abort", "stop", "skip", "continue", "next", "proceed", "no", "yes", "create", "new", "update", "delete"):
        return None
    if re.match(r'^(?:create|new|add|update|delete|remove|modify)\s+\w+', cleaned, re.IGNORECASE):
        return None
    if re.match(r'^(?:what|who|where|when|why|how|can\s+you|could\s+you|tell\s+me)\b', cleaned, re.IGNORECASE):
        return None

    # Normalize value according to fieldtype
    ftype = target_spec.get("fieldtype", "Data")
    opts = target_spec.get("options")
    if ftype == "Select" and isinstance(opts, list):
        for opt in opts:
            if str(opt).lower() == cleaned.lower():
                return opt
        return None
    elif ftype == "Link" and opts == "Gender":
        v_low = cleaned.lower()
        if v_low in ("male", "m"):
            return "Male"
        if v_low in ("female", "f"):
            return "Female"
        if v_low in ("other", "non-binary"):
            return "Other"
        return None
    elif ftype == "Link" and (opts == "Company" or target_fieldname == "company"):
        if "orbis" in cleaned.lower() or "car" in cleaned.lower():
            return "Orbis Car Manufacturing (Pvt.) Ltd."
        return cleaned
    elif ftype in ("Int", "Float", "Currency"):
        cleaned_num = re.sub(r'[^\d\.\-]', '', cleaned)
        if cleaned_num:
            try:
                return int(cleaned_num) if ftype == "Int" else float(cleaned_num)
            except ValueError:
                return None
        return None
    elif ftype == "Date":
        iso_d, clarify = parse_spoken_date(cleaned)
        if iso_d:
            return iso_d
        if clarify:
            return ("__CLARIFICATION__", clarify)
        return ("__CLARIFICATION__", f"I could not understand '{cleaned}' as a valid date. Please state the {lbl} with month name (for example, 10 December 2005).")

    return cleaned



def validate_creation_payload(
    doctype: str, payload: Dict[str, Any]
) -> Tuple[bool, Dict[str, Any], List[str]]:
    """
    Validates creation payload against mandatory fields for the canonical DocType.
    Applies safe defaults where configured.
    Returns (is_valid, final_payload, missing_mandatory_fields).
    """
    mandatory_specs = get_doctype_mandatory_fields(doctype)
    final_payload = dict(payload)
    missing: List[str] = []

    for spec in mandatory_specs:
        fn = spec.get("fieldname")
        req = spec.get("required")
        default_val = spec.get("default")

        if fn not in final_payload or final_payload[fn] is None or final_payload[fn] == "":
            if default_val is not None:
                final_payload[fn] = default_val
            elif req:
                missing.append(spec.get("label") or fn)

    return (len(missing) == 0), final_payload, missing


def get_missing_field_specs(doctype: str, payload: Dict[str, Any]) -> List[Dict[str, Any]]:
    """Returns the full specification dicts of all missing mandatory fields."""
    mandatory_specs = get_doctype_mandatory_fields(doctype)
    missing_specs: List[Dict[str, Any]] = []
    for spec in mandatory_specs:
        fn = spec.get("fieldname")
        req = spec.get("required")
        default_val = spec.get("default")
        if fn not in payload or payload[fn] is None or payload[fn] == "":
            if default_val is None and req:
                missing_specs.append(dict(spec))
    return missing_specs


def safe_parse_crud_json(raw_json: Optional[str]) -> Tuple[Dict[str, Any], bool]:
    """
    Safely parses JSON strings produced by DSPy/LLM outputs.
    Detects if the output was truncated (unclosed braces, unclosed quotes, incomplete syntax).
    Returns (data_dict, is_truncated).
    Ensures that the engine never executes mutations from incomplete model output.
    """
    if not raw_json or not isinstance(raw_json, str) or not raw_json.strip():
        return {}, False

    text = raw_json.strip()
    if text.startswith("```"):
        text = re.sub(r"^```(?:json)?\s*", "", text)
        text = re.sub(r"\s*```$", "", text)
        text = text.strip()

    # Attempt exact object match
    match = re.search(r"\{.*\}", text, re.DOTALL)
    if match:
        try:
            parsed = json.loads(match.group(0))
            if isinstance(parsed, dict):
                return parsed, False
        except Exception:
            pass

    # Detect signs of truncation
    is_truncated = False
    if "{" in text and not text.rstrip().endswith("}"):
        is_truncated = True
    quote_count = text.count('"') - text.count(r'\"')
    if quote_count % 2 != 0:
        is_truncated = True

    return {}, is_truncated
