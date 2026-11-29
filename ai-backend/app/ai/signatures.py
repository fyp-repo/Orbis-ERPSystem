"""
OrbisERP DSPy Signatures Module
===============================
Defines typed DSPy Signatures for:
1. IntentUnderstanding — Parsing natural questions, entities, and required modules
2. IdentityUnderstanding — Explaining authenticated user role and ERPNext RBAC
3. ERPNextQueryPlanning — Mapping questions to parameterized ERPNext tool calls
4. ResponseGeneration — Synthesizing natural, conversational, female-voiced responses
"""

import dspy


class IntentUnderstanding(dspy.Signature):
    """
    Analyzes the user's natural language question and determines the intent,
    extracted entity (item, warehouse, order, customer name, employee, etc.), and relevant ERP module.
    """
    question: str = dspy.InputField(desc="The user's actual question")
    user_identity: str = dspy.InputField(desc="The authenticated ERPNext username")
    conversation_context: str = dspy.InputField(desc="Recent conversation turns")

    intent: str = dspy.OutputField(desc="One of: list_sales_orders, list_customers, list_quotations, list_purchase_orders, get_pending_purchase_orders, list_suppliers, get_purchase_totals, get_purchase_invoices, check_stock, list_items, check_warehouse, stock_ledger, list_work_orders, get_production_status, list_job_cards, list_boms, list_quality_inspections, list_sales_invoices, get_payment_entries, get_financial_summary, list_employees, get_attendance_records, who_am_i, what_can_i_do, or general_conversation")
    entities: str = dspy.OutputField(desc="Extracted customer name, item code, warehouse, PO number, or empty string")
    relevant_module: str = dspy.OutputField(desc="Sales, Purchase, Stock, Manufacturing, Quality, Finance, HR, Identity, or General")
    requires_live_data: str = dspy.OutputField(desc="'True' for ERP queries, 'False' for general chat")


class IdentityUnderstanding(dspy.Signature):
    """
    Explains the authenticated user account, assigned enterprise roles, and access permissions in natural conversational language.
    """
    user_name: str = dspy.InputField(desc="User's display name or email")
    erpnext_user: str = dspy.InputField(desc="Authenticated Frappe account ID")
    user_roles: str = dspy.InputField(desc="Assigned ERPNext enterprise roles")
    permissions: str = dspy.InputField(desc="Permitted operations and module restrictions")
    question: str = dspy.InputField(desc="The user's question regarding their identity or permissions")

    response: str = dspy.OutputField(desc="Natural, concise conversational response confirming their identity and roles (1-2 sentences, female assistant voice)")


class ERPNextQueryPlanning(dspy.Signature):
    """
    Selects the exact ERPNext tool and parameters based on the user's question and permissions.
    """
    question: str = dspy.InputField(desc="The user's question")
    authenticated_user: str = dspy.InputField(desc="The authenticated ERPNext user ID")
    available_tools: str = dspy.InputField(desc="List of available ERPNext tool names and descriptions")
    permission_context: str = dspy.InputField(desc="User's permitted modules and roles")
    conversation_history: str = dspy.InputField(desc="Recent conversation context")

    tool_name: str = dspy.OutputField(desc="Exact tool name from available_tools")
    arguments_json: str = dspy.OutputField(desc="JSON dictionary of tool arguments, e.g. {'item_code': 'Steel Sheet'}")


class DynamicERPQueryPlanning(dspy.Signature):
    """
    Dynamically analyzes an arbitrary natural language ERP query and plans the target DocType, filters, and fields.
    Resolves:
    - action: 'query_resource', 'create_resource', 'update_resource', 'delete_resource', 'check_stock', 'who_am_i', 'what_can_i_do', 'general_conversation', or 'unsupported_operation'
    - target_doctype: Canonical DocType name (e.g. 'Purchase Invoice', 'Sales Order', 'Delivery Note', 'Purchase Receipt', 'Supplier', 'Customer', 'Department', 'Employee')
    - filters_json: JSON dictionary or list of filters (e.g. '{"status": "Draft"}', '{"supplier": "Steel"}')
    - fields_json: JSON list of requested fields, or '[]' for default fields
    - order_by: Sorting specification, e.g. 'posting_date desc', 'grand_total desc', or empty ''
    - limit: Integer maximum records (1-50, default 10)
    - requires_live_data: 'True' for ERP queries, 'False' for greetings / general conceptual questions
    """
    question: str = dspy.InputField(desc="The user's natural language question")
    user_identity: str = dspy.InputField(desc="Authenticated user ID and roles")
    permission_context: str = dspy.InputField(desc="Permitted modules and operations")
    conversation_history: str = dspy.InputField(desc="Recent conversation turns")

    action: str = dspy.OutputField(desc="query_resource, create_resource, update_resource, delete_resource, check_stock, who_am_i, what_can_i_do, general_conversation, or unsupported_operation")
    target_doctype: str = dspy.OutputField(desc="Canonical ERPNext DocType name, e.g. 'Purchase Invoice', 'Sales Order', 'Delivery Note', 'Department'")
    filters_json: str = dspy.OutputField(desc="JSON dict or list of filters, e.g. {\"status\": \"Paid\"}")
    fields_json: str = dspy.OutputField(desc="JSON list of fields, e.g. [\"name\", \"grand_total\"], or []")
    order_by: str = dspy.OutputField(desc="e.g. 'creation desc', 'grand_total desc', or ''")
    limit: str = dspy.OutputField(desc="Number of records to retrieve, default '10'")
    requires_live_data: str = dspy.OutputField(desc="'True' or 'False'")


class DynamicCRUDPlanning(dspy.Signature):
    """
    Analyzes natural language instructions to create, update, delete, or modify ERPNext records.
    Extracts:
    - operation: 'create', 'update', 'delete', or 'read'
    - target_doctype: Canonical DocType name (e.g. 'Supplier', 'Customer', 'Item', 'Material Request')
    - target_docname: Record identifier / name / title for update or delete (or empty for create)
    - data_json: JSON dictionary of proposed field values to create or update (e.g. {"supplier_name": "Pak Parts", "supplier_group": "Local"})
    - clarification_needed: 'True' if mandatory info is missing, 'False' if sufficient
    - clarification_prompt: Question to ask the user if clarification_needed is 'True'
    """
    instruction: str = dspy.InputField(desc="The user's natural language command")
    user_identity: str = dspy.InputField(desc="Authenticated user ID and roles")
    conversation_history: str = dspy.InputField(desc="Recent conversation turns")

    operation: str = dspy.OutputField(desc="One of: 'create', 'update', 'delete', 'read'")
    target_doctype: str = dspy.OutputField(desc="Canonical DocType name, e.g. 'Supplier', 'Customer', 'Item'")
    target_docname: str = dspy.OutputField(desc="Existing document name or identifier, or empty string")
    data_json: str = dspy.OutputField(desc="JSON dictionary of proposed field values, e.g. {\"supplier_name\": \"Acme\"}")
    clarification_needed: str = dspy.OutputField(desc="'True' or 'False'")
    clarification_prompt: str = dspy.OutputField(desc="Conversational prompt asking for missing mandatory fields if any")


class ResponseGeneration(dspy.Signature):
    """
    Generates an accurate, natural conversational answer from live ERPNext data.
    Directly answers the user's question with facts from the data without repetitive introductory filler.
    """
    question: str = dspy.InputField(desc="The user's original question")
    erp_data_summary: str = dspy.InputField(desc="Live ERPNext data summary or records")
    conversation_history: str = dspy.InputField(desc="Recent conversation turns")
    user_role_context: str = dspy.InputField(desc="User identity and assigned roles")

    answer: str = dspy.OutputField(desc="Accurate, concise conversational answer (1-2 sentences)")
