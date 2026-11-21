"""
OrbisERP DSPy Conversational Reasoning Engine
=============================================
Orchestrates:
1. ModelRouter for Groq cloud and Ollama local inference with fallback.
2. ConversationManager for per-session memory and follow-up reference resolution.
3. DSPy Modules (Intent, Identity, QueryPlanning, ResponseGeneration, GeneralConversation).
4. ERPNext Live Tools with strict user-bound Frappe RBAC validation.
5. Natural conversational responses without robotic or generic repetition.
"""

import json
import logging
import re
from typing import Any, Dict, List, Optional
from app.core.config import settings
from app.core.security import (
    check_user_stock_permission,
    check_user_purchase_permission,
    check_user_sales_permission,
    check_user_manufacturing_permission,
    check_user_quality_permission,
    check_user_finance_permission,
    check_user_hr_permission,
    get_user_department_summary,
    get_user_roles,
    check_erpnext_user_exists,
)
from app.ai.model_router import ModelRouter, ReasoningServiceUnavailableError
from app.ai.conversation_manager import conversation_manager
from app.ai.modules import (
    IntentModule,
    IdentityModule,
    QueryPlanningModule,
    ResponseGenerationModule,
    GeneralConversationModule,
)
from app.ai.erp_tools import TOOL_REGISTRY, TOOL_DESCRIPTIONS, execute_tool

logger = logging.getLogger("orbis.ai.reasoning_engine")


def _format_table_records_for_speech(
    tool_name: str, records: List[Dict[str, Any]], max_rows: int = 8, max_fields: int = 5
) -> str:
    """Describe the same visible rows and columns rendered by the portal table."""
    if not records:
        return ""

    fields = [key for key in records[0] if not key.startswith("_")][:max_fields]
    rows = records[:max_rows]
    if not fields or not rows:
        return ""

    labels = {
        "name": "sales order" if tool_name == "list_sales_orders" else "record",
        "customer_name": "customer",
        "transaction_date": "transaction date",
        "grand_total": "grand total",
        "delivery_status": "delivery status",
        "billing_status": "billing status",
    }
    spoken_rows = []
    for index, record in enumerate(rows, start=1):
        parts = []
        for key in fields:
            value = record.get(key)
            if value is None or value == "":
                value_text = "not provided"
            elif isinstance(value, (int, float)):
                value_text = f"{value:,.2f}".rstrip("0").rstrip(".")
            else:
                value_text = str(value)

            if key == "grand_total" and value is not None:
                currency = record.get("currency") or "PKR"
                value_text = f"{currency} {value_text}"
            label = labels.get(key, key.replace("_", " "))
            parts.append(f"{label}: {value_text}")
        spoken_rows.append(f"Row {index}: " + "; ".join(parts) + ".")

    table_intro = (
        f"The table below shows {len(rows)} sales order{'s' if len(rows) != 1 else ''}."
        if tool_name == "list_sales_orders"
        else f"The table below shows {len(rows)} record{'s' if len(rows) != 1 else ''}."
    )
    if len(records) > max_rows:
        table_intro += f" Reading the first {max_rows} rows shown."
    return table_intro + " " + " ".join(spoken_rows)


class ReasoningEngine:
    """Central conversational reasoning coordinator powered by DSPy."""

    def __init__(self):
        self.router = ModelRouter()
        self.intent_module = IntentModule()
        self.identity_module = IdentityModule()
        self.query_planner = QueryPlanningModule()
        self.response_generator = ResponseGenerationModule()
        self.general_chat = GeneralConversationModule()

    def _get_user_permission_summary(self, user_id: str, roles: List[str], session_id: Optional[str] = None) -> str:
        """Constructs an accurate permission summary based on actual Frappe roles."""
        if not user_id or user_id == "Guest":
            return "Unauthenticated Guest. No ERP operations permitted."

        dept_sum = get_user_department_summary(user_id, session_id=session_id)
        modules = dept_sum.get("authorized_modules", [])
        ops = dept_sum.get("available_operations", [])
        dept = dept_sum.get("department", "General")

        return f"Department: {dept}. Authorized modules: {', '.join(modules) if modules else 'None'}. Allowed operations: {'; '.join(ops) if ops else 'None'}."

    def process_query(
        self,
        query_text: str,
        authenticated_user: str,
        session_id: Optional[str] = None,
    ) -> Dict[str, Any]:
        from app.ai.workflow import run_orbis_workflow
        return run_orbis_workflow(self, query_text, authenticated_user, session_id)

    def _process_query_core(
        self,
        query_text: str,
        authenticated_user: str,
        session_id: Optional[str] = None,
        long_term_context: str = "",
    ) -> Dict[str, Any]:
        """
        Executes full DSPy Conversational AI pipeline:
        1. Contextual session resolution
        2. Natural Language Intent & Entity extraction
        3. Identity Reasoning or Live ERPNext Tool Planning & Execution
        4. Conversational Response Generation
        """
        query_clean = (query_text or "").strip()
        # Strip leading wake words ("Orbis", "Hey Orbis", "Hi Orbis", etc.)
        query_clean = re.sub(
            r"^(?:hey|hi|hello|ok|okay)?\s*(?:orbis|orbi|albis|orbiss|aurbis|orvis|or\s+be|orb\s+is)[,\s:\-]*",
            "",
            query_clean,
            flags=re.IGNORECASE,
        ).strip()
        if not query_clean:
            return {
                "intent": "wake_word_activated",
                "response_text": "Hello! I am listening. How can I assist you with Orbis ERP?",
                "data": None,
                "is_authenticated": bool(authenticated_user and authenticated_user != "Guest"),
                "provider_used": "wake_greeter",
            }

        # 1. Resolve User and Role Context
        session_key = session_id or f"user:{authenticated_user}"
        user_info = check_erpnext_user_exists(authenticated_user)
        full_name = user_info.get("full_name") or authenticated_user
        roles = get_user_roles(authenticated_user)
        filtered_roles = [r for r in roles if r not in ("All", "Guest", "Blogger", "Customer", "Supplier")]
        roles_str = ", ".join(filtered_roles) if filtered_roles else "User"
        perm_summary = self._get_user_permission_summary(authenticated_user, roles, session_id)

        # 2. Retrieve Conversation Context
        session_ctx = conversation_manager.get_or_create_session(session_key, authenticated_user)
        history_summary = session_ctx.get_history_summary(limit=4)
        if long_term_context:
            history_summary = f"{history_summary}\nUser communication preferences (non-sensitive): {long_term_context}".strip()
        follow_up_data = session_ctx.resolve_follow_up(query_clean)

        provider_used = "dspy"

        try:
            # 3. Fast Deterministic Intent Pre-check for Identity & Permissions
            # (Allows instant zero-latency routing for standard identity queries, but generates natural responses via DSPy)
            q_lower = query_clean.lower()
            is_identity_query = any(
                p in q_lower
                for p in (
                    "who am i",
                    "who is speaking",
                    "my identity",
                    "recognize my voice",
                    "do you recognize me",
                    "what is my name",
                    "identify me",
                )
            )
            is_role_or_perm_query = any(
                p in q_lower
                for p in (
                    "what is my role",
                    "what are my roles",
                    "what can i do",
                    "what am i allowed to access",
                    "what are my permissions",
                    "what is my authorization",
                    "my access level",
                    "can i access purchase",
                    "can i access stock",
                )
            )

            # ==================================================================
            # BRANCH 1: Identity & Permission Understanding
            # ==================================================================
            if is_identity_query or is_role_or_perm_query:
                if not authenticated_user or authenticated_user == "Guest":
                    spoken = (
                        "I do not recognize your voice identity. You are currently connected as Guest. "
                        "Please complete voice enrollment or log in to access your ERPNext account."
                    )
                    return {
                        "intent": "who_am_i" if is_identity_query else "what_can_i_do",
                        "response_text": spoken,
                        "data": {"user": "Guest", "is_authenticated": False},
                        "is_authenticated": False,
                        "provider_used": "security_guardrail",
                    }

                # Generate personalized natural explanation using IdentityModule
                def _run_identity():
                    return self.identity_module(
                        user_name=full_name,
                        erpnext_user=authenticated_user,
                        user_roles=roles_str,
                        permissions=perm_summary,
                        question=query_clean,
                    )

                id_res, provider_used = self.router.execute_with_fallback(_run_identity)
                answer = getattr(id_res, "response", None) or getattr(id_res, "conversational_response", "")

                # Clean up answer
                if not answer or len(answer.strip()) < 10:
                    answer = f"I recognize your enrolled voice. You are logged in as {full_name}, and your ERPNext account has the {roles_str} roles. {perm_summary}"

                intent_name = "who_am_i" if is_identity_query else "what_can_i_do"
                conversation_manager.add_interaction(
                    session_key, authenticated_user, query_clean, answer, tool_used=intent_name
                )
                return {
                    "intent": intent_name,
                    "response_text": answer,
                    "data": {
                        "user_id": authenticated_user,
                        "full_name": full_name,
                        "roles": filtered_roles,
                        "permissions": perm_summary,
                    },
                    "is_authenticated": True,
                    "provider_used": provider_used,
                }

            # ==================================================================
            # BRANCH 2: Conversational Follow-Up over Cached Records
            # (e.g. "which supplier has the highest order value among these?")
            # ==================================================================
            if follow_up_data and ("highest" in q_lower or "lowest" in q_lower or "which supplier" in q_lower or "total" in q_lower):
                records = follow_up_data.get("records", [])
                if records:
                    # Sort or aggregate based on query
                    if "highest" in q_lower and any("grand_total" in r for r in records):
                        highest_rec = max(records, key=lambda x: float(x.get("grand_total", 0.0)))
                        sup = highest_rec.get("supplier") or highest_rec.get("name")
                        amt = float(highest_rec.get("grand_total", 0.0))
                        curr = highest_rec.get("currency", "PKR")
                        answer = f"Among the previously retrieved purchase orders, {sup} has the highest order value of {amt:,.2f} {curr}."
                        conversation_manager.add_interaction(
                            session_key, authenticated_user, query_clean, answer, tool_used="follow_up", records=records
                        )
                        return {
                            "intent": "follow_up_query",
                            "response_text": answer,
                            "data": {"highest_record": highest_rec, "records": records},
                            "is_authenticated": True,
                            "provider_used": "conversational_memory",
                        }

            # ==================================================================
            # BRANCH 3: Intent Classification & Routing
            # ==================================================================
            # Fast pattern rules (Specific Module intents strictly prioritized)
            # Sales Orders (Pending / Open)
            if any(w in q_lower for w in (
                "pending sales order", "pending sales orders", "sales orders are pending",
                "sales orders are still pending", "open sales order", "open sales orders",
                "pending sales", "sales pending"
            )) or ("pending orders" in q_lower and ("sales" in q_lower or "sales.officer" in (authenticated_user or ""))):
                predicted_intent = "list_sales_orders"
                requires_live_data = True
                relevant_module = "Sales"
                provider_used = "pattern_router"
            # Sales Orders (General / Recent / My / List)
            elif any(w in q_lower for w in (
                "sales order", "sales orders", "recent sales", "show sales orders", "list sales orders",
                "my sales orders", "show my sales orders", "check sales orders", "all sales orders",
                "view sales orders", "sales order list"
            )):
                predicted_intent = "list_sales_orders"
                requires_live_data = True
                relevant_module = "Sales"
                provider_used = "pattern_router"
            # Quotations
            elif any(w in q_lower for w in (
                "quotation", "quotations", "sales quotes", "show all quotations", "list quotations",
                "all quotations", "my quotations", "view quotations", "check quotations"
            )):
                predicted_intent = "list_quotations"
                requires_live_data = True
                relevant_module = "Sales"
                provider_used = "pattern_router"
            # Customers
            elif any(w in q_lower for w in (
                "customer", "customers", "customer list", "active customers", "customer accounts",
                "check customer accounts", "find customer", "search customer", "lookup customer",
                "show customers", "list customers"
            )):
                predicted_intent = "list_customers"
                requires_live_data = True
                relevant_module = "Sales"
                provider_used = "pattern_router"
            # Purchase
            elif any(w in q_lower for w in (
                "pending purchase order", "pending purchase orders", "purchase orders are pending",
                "purchase orders are still pending", "orders are still pending", "orders pending",
                "pending orders", "orders are pending"
            )):
                predicted_intent = "get_pending_purchase_orders"
                requires_live_data = True
                relevant_module = "Purchase"
                provider_used = "pattern_router"
            elif any(w in q_lower for w in (
                "purchase orders", "purchase order", "show purchase orders", "list purchase orders", "all purchase orders"
            )):
                predicted_intent = "list_purchase_orders"
                requires_live_data = True
                relevant_module = "Purchase"
                provider_used = "pattern_router"
            elif any(w in q_lower for w in ("active suppliers", "list suppliers", "all suppliers", "suppliers", "vendor", "vendors")):
                predicted_intent = "list_suppliers"
                requires_live_data = True
                relevant_module = "Purchase"
                provider_used = "pattern_router"
            elif any(w in q_lower for w in ("total purchase", "purchase amount", "purchase total", "total spent on purchase", "purchase expenditure")):
                predicted_intent = "get_purchase_totals"
                requires_live_data = True
                relevant_module = "Purchase"
                provider_used = "pattern_router"
            elif any(w in q_lower for w in ("purchase invoice", "purchase invoices", "pending invoices")):
                predicted_intent = "get_purchase_invoices"
                requires_live_data = True
                relevant_module = "Purchase"
                provider_used = "pattern_router"
            # Manufacturing
            elif any(w in q_lower for w in ("work order", "work orders", "production orders", "in progress work orders")):
                predicted_intent = "list_work_orders"
                requires_live_data = True
                relevant_module = "Manufacturing"
                provider_used = "pattern_router"
            elif any(w in q_lower for w in ("production status", "factory status", "manufacturing status", "production progress")):
                predicted_intent = "get_production_status"
                requires_live_data = True
                relevant_module = "Manufacturing"
                provider_used = "pattern_router"
            elif any(w in q_lower for w in ("job card", "job cards", "shop floor", "workstations")):
                predicted_intent = "list_job_cards"
                requires_live_data = True
                relevant_module = "Manufacturing"
                provider_used = "pattern_router"
            elif any(w in q_lower for w in ("bom", "boms", "bill of materials", "bills of materials")):
                predicted_intent = "list_boms"
                requires_live_data = True
                relevant_module = "Manufacturing"
                provider_used = "pattern_router"
            # Quality
            elif any(w in q_lower for w in (
                "quality inspection", "quality inspections", "qa inspection", "quality records",
                "show quality", "quality status", "inspection results", "rejected materials"
            )):
                predicted_intent = "list_quality_inspections"
                requires_live_data = True
                relevant_module = "Quality"
                provider_used = "pattern_router"
            # Finance
            elif any(w in q_lower for w in ("sales invoice", "sales invoices", "invoices", "invoice list", "outstanding invoices", "show invoices")):
                predicted_intent = "list_sales_invoices"
                requires_live_data = True
                relevant_module = "Finance"
                provider_used = "pattern_router"
            elif any(w in q_lower for w in ("payment entry", "payment entries", "payments", "receipts", "cash collections")):
                predicted_intent = "get_payment_entries"
                requires_live_data = True
                relevant_module = "Finance"
                provider_used = "pattern_router"
            elif any(w in q_lower for w in ("total revenue", "revenue", "financial summary", "financial status", "outstanding revenue", "total turnover", "show financial summary")):
                predicted_intent = "get_financial_summary"
                requires_live_data = True
                relevant_module = "Finance"
                provider_used = "pattern_router"
            # HR
            elif any(w in q_lower for w in (
                "employee list", "employees", "staff list", "employee directory", "show employees",
                "list employees", "find employee", "search employee", "employee records"
            )):
                predicted_intent = "list_employees"
                requires_live_data = True
                relevant_module = "HR"
                provider_used = "pattern_router"
            elif any(w in q_lower for w in (
                "attendance", "absent", "who is absent", "who is present", "attendance records",
                "check attendance", "view attendance", "attendance status"
            )):
                predicted_intent = "get_attendance_records"
                requires_live_data = True
                relevant_module = "HR"
                provider_used = "pattern_router"
            # Stock
            elif any(w in q_lower for w in ("warehouses", "which warehouse", "warehouse list", "list warehouses", "all warehouses", "show warehouses")):
                predicted_intent = "list_warehouses"
                requires_live_data = True
                relevant_module = "Stock"
                provider_used = "pattern_router"
            elif any(w in q_lower for w in ("stock ledger", "stock entry", "stock movement", "stock transactions")):
                predicted_intent = "stock_ledger"
                requires_live_data = True
                relevant_module = "Stock"
                provider_used = "pattern_router"
            elif any(w in q_lower for w in (
                "stock balance", "in stock", "stock level", "quantity of", "inventory of",
                "how many items", "how many units", "check stock", "stock of", "stock for",
                "store level", "store levels", "check store", "store inventory", "store balance",
                "warehouse level", "warehouse levels", "inventory level", "inventory levels",
                "available stock", "show stock", "check inventory", "show inventory", "low stock"
            )):
                predicted_intent = "check_stock"
                requires_live_data = True
                relevant_module = "Stock"
                provider_used = "pattern_router"
            elif any(w in q_lower for w in ("what is a stock reconciliation", "explain stock reconciliation", "what is stock reconciliation", "what is a purchase order", "can you explain", "explain what")):
                predicted_intent = "general_conversation"
                requires_live_data = False
                provider_used = "conversational_router"
            elif any(w in q_lower for w in ("good morning", "good afternoon", "good evening", "hello", "hi orbis", "hey orbis")):
                predicted_intent = "general_conversation"
                requires_live_data = False
                provider_used = "conversational_router"
            elif "stock" in q_lower or "store level" in q_lower or ("how many" in q_lower and "order" not in q_lower and "supplier" not in q_lower):
                predicted_intent = "check_stock"
                requires_live_data = True
                relevant_module = "Stock"
                provider_used = "pattern_router"
            else:
                # Fallback to DSPy IntentModule
                def _run_intent():
                    return self.intent_module(
                        question=query_clean,
                        user_identity=f"{full_name} ({authenticated_user})",
                        conversation_context=history_summary,
                    )
                intent_pred, provider_used = self.router.execute_with_fallback(_run_intent)
                predicted_intent = (getattr(intent_pred, "intent", "") or "general_conversation").lower().strip()
                relevant_module = getattr(intent_pred, "relevant_module", "General").capitalize()
                requires_live_data = getattr(intent_pred, "requires_live_data", "False").lower() in ("true", "1", "yes")

            # ==================================================================
            # BRANCH 4: General Conversation / Greetings / Conceptual ERP Explanations
            # ==================================================================
            if predicted_intent in ("general_conversation", "clarification") and not requires_live_data:
                # Fast greeting dispatch to eliminate latency
                if any(w in q_lower for w in ("good morning", "good afternoon", "good evening", "hello", "hi orbis", "hey orbis")):
                    greeting_text = f"Good day, {full_name}. I am Orbis, your voice assistant for Orbis Automobile Manufacturing. How can I assist you with your operations today?"
                    conversation_manager.add_interaction(
                        session_key, authenticated_user, query_clean, greeting_text, tool_used="general_chat"
                    )
                    return {
                        "intent": "general_conversation",
                        "response_text": greeting_text,
                        "data": None,
                        "is_authenticated": (authenticated_user != "Guest"),
                        "provider_used": "direct_conversational_response",
                    }

                def _run_general():
                    return self.general_chat(
                        question=query_clean,
                        user_context=f"{full_name}, {roles_str}",
                        conversation_history=history_summary,
                    )

                chat_res, provider_used = self.router.execute_with_fallback(_run_general)
                answer = getattr(chat_res, "response", "") or "I am Orbis, your ERP assistant. How can I assist you with your operations today?"
                conversation_manager.add_interaction(
                    session_key, authenticated_user, query_clean, answer, tool_used="general_chat"
                )
                return {
                    "intent": "general_conversation",
                    "response_text": answer,
                    "data": None,
                    "is_authenticated": (authenticated_user != "Guest"),
                    "provider_used": provider_used,
                }

            # ==================================================================
            # BRANCH 5: Live ERPNext Tool Planning & Execution (All Modules)
            # ==================================================================
            # 5a. RBAC Verification
            def _deny_permission(module_name: str, reason: str):
                dept_sum = get_user_department_summary(authenticated_user, session_id=session_id)
                allowed_ops = dept_sum.get("available_operations", [])
                ops_str = "; ".join(allowed_ops[:3]) if allowed_ops else "basic operations"
                spoken = (
                    f"You do not have permission to access {module_name}. "
                    f"Your role only allows {ops_str}. Please contact your administrator for additional access."
                )
                return {
                    "status": "permission_denied",
                    "intent": predicted_intent,
                    "response_text": spoken,
                    "data": {"error": "RBAC_RESTRICTED", "message": reason, "allowed_operations": allowed_ops},
                    "is_authenticated": (authenticated_user != "Guest"),
                    "provider_used": provider_used,
                }

            if relevant_module == "Stock" or predicted_intent in ("check_stock", "list_items", "check_warehouse", "stock_ledger"):
                perm = check_user_stock_permission(authenticated_user, session_id)
                if not perm.allowed:
                    return _deny_permission("Stock & Inventory", perm.reason)

            if relevant_module == "Purchase" or predicted_intent in ("list_purchase_orders", "get_pending_purchase_orders", "list_suppliers", "get_purchase_totals", "get_purchase_invoices"):
                perm = check_user_purchase_permission(authenticated_user, session_id)
                if not perm.allowed:
                    return _deny_permission("Purchase & Procurement", perm.reason)

            if relevant_module == "Sales" or predicted_intent in ("list_sales_orders", "list_customers", "list_quotations"):
                perm = check_user_sales_permission(authenticated_user, session_id)
                if not perm.allowed:
                    return _deny_permission("Sales & Distribution", perm.reason)

            if relevant_module == "Manufacturing" or predicted_intent in ("list_work_orders", "get_production_status", "list_job_cards", "list_boms"):
                perm = check_user_manufacturing_permission(authenticated_user, session_id)
                if not perm.allowed:
                    return _deny_permission("Manufacturing & Production", perm.reason)

            if relevant_module == "Quality" or predicted_intent in ("list_quality_inspections",):
                perm = check_user_quality_permission(authenticated_user, session_id)
                if not perm.allowed:
                    return _deny_permission("Quality Management", perm.reason)

            if relevant_module == "Finance" or predicted_intent in ("list_sales_invoices", "get_payment_entries", "get_financial_summary"):
                perm = check_user_finance_permission(authenticated_user, session_id)
                if not perm.allowed:
                    return _deny_permission("Finance & Accounts", perm.reason)

            if relevant_module == "HR" or predicted_intent in ("list_employees", "get_attendance_records"):
                perm = check_user_hr_permission(authenticated_user, session_id)
                if not perm.allowed:
                    return _deny_permission("Human Resources", perm.reason)

            # 5b. Tool Query Planning & Robust Entity Extraction
            direct_tool_map = {
                # Stock
                "check_stock": "get_stock_balance",
                "list_items": "search_items",
                "check_warehouse": "list_warehouses",
                "stock_ledger": "get_stock_ledger",
                # Purchase
                "list_purchase_orders": "list_purchase_orders",
                "get_pending_purchase_orders": "get_pending_purchase_orders",
                "pending_purchase_orders": "get_pending_purchase_orders",
                "list_suppliers": "list_suppliers",
                "get_purchase_totals": "get_purchase_totals",
                "purchase_totals": "get_purchase_totals",
                "get_purchase_invoices": "get_purchase_invoices",
                # Sales
                "list_sales_orders": "list_sales_orders",
                "sales_orders": "list_sales_orders",
                "list_customers": "list_customers",
                "customers": "list_customers",
                "list_quotations": "list_quotations",
                "quotations": "list_quotations",
                # Manufacturing
                "list_work_orders": "list_work_orders",
                "work_orders": "list_work_orders",
                "get_production_status": "get_production_status",
                "production_status": "get_production_status",
                "list_job_cards": "list_job_cards",
                "job_cards": "list_job_cards",
                "list_boms": "list_boms",
                "boms": "list_boms",
                # Quality
                "list_quality_inspections": "list_quality_inspections",
                "quality_inspections": "list_quality_inspections",
                # Finance
                "list_sales_invoices": "list_sales_invoices",
                "sales_invoices": "list_sales_invoices",
                "get_payment_entries": "get_payment_entries",
                "payment_entries": "get_payment_entries",
                "get_financial_summary": "get_financial_summary",
                "financial_summary": "get_financial_summary",
                # HR
                "list_employees": "list_employees",
                "employees": "list_employees",
                "get_attendance_records": "get_attendance_records",
                "attendance_records": "get_attendance_records",
            }

            tool_name = None
            tool_args = {}

            def _extract_item_code(q: str) -> Optional[str]:
                stop_words = {
                    'sale', 'purchase', 'inventory', 'stock', 'warehouse', 'items', 'item',
                    'units', 'unit', 'balance', 'level', 'status', 'all', 'orders', 'levels',
                    'available', 'store', 'current', 'records', 'check', 'show', 'list'
                }
                # 1. Match 'for <item>' or 'of <item>'
                m1 = re.search(r'(?:for|of)\s+([a-zA-Z0-9\s\-]+?)(?:\s+in\s+stock|\s+do\s+we|\?|\.|$)', q, re.IGNORECASE)
                if m1:
                    it = m1.group(1).strip()
                    it = re.sub(r'^(?:the|our|an|a)\s+', '', it, flags=re.IGNORECASE).strip()
                    if it and it.lower() not in stop_words:
                        return it

                # 2. Match after 'stock' or 'quantity' with required preposition
                m2 = re.search(r'(?:stock|quantity|balance|level)\s+(?:of|for|on)\s+([a-zA-Z0-9\s\-]+?)(?:\s+in\s+stock|\?|\.|$)', q, re.IGNORECASE)
                if m2:
                    it = m2.group(1).strip()
                    it = re.sub(r'^(?:the|our|an|a)\s+', '', it, flags=re.IGNORECASE).strip()
                    if it and it.lower() not in stop_words:
                        return it

                # 3. Strip stop phrases and clean up
                cleaned = re.sub(
                    r'(?i)\b(how\s+many\s+items?|how\s+many\s+units?|how\s+many|do\s+we\s+have|in\s+stock|check\s+stock\s+balance|check\s+stock|stock\s+balance|stock\s+level|what\s+is\s+the|what\s+is|available|currently|units?|items?|orbis|check|balance|level|inventory|store|warehouse|status|levels)\b',
                    ' ',
                    q,
                )
                cleaned = re.sub(r'[^\w\s\-]', ' ', cleaned).strip()
                words = [w for w in cleaned.split() if w.lower() not in stop_words and w.lower() not in ('for', 'of', 'in', 'the', 'a', 'an', 'at', 'on', 'to')]
                return ' '.join(words) if words else None

            def _extract_customer_name(q: str) -> Optional[str]:
                m = re.search(r'(?:find|search(?:\s+for)?|lookup|check|show)?\s*customer\s+(?:named\s+|account\s+)?([a-zA-Z0-9\s\-]+?)(?:\s+in\s+orbis|\s+in\s+erp|\?|\.|$)', q, re.IGNORECASE)
                if m:
                    name = m.group(1).strip()
                    name = re.sub(r'^(?:the|an|a)\s+', '', name, flags=re.IGNORECASE).strip()
                    if name and name.lower() not in ('account', 'accounts', 'list', 'details', 'orders', 'all', 'any', 'my'):
                        return name
                return None

            if predicted_intent in direct_tool_map:
                tool_name = direct_tool_map[predicted_intent]
                if tool_name in ("get_stock_balance", "get_item_details"):
                    extracted = _extract_item_code(query_clean)
                    if extracted:
                        tool_args["item_code"] = extracted
                elif tool_name == "list_customers":
                    cust_name = _extract_customer_name(query_clean)
                    if cust_name:
                        tool_args["customer_name"] = cust_name
                        tool_args["search"] = cust_name
                elif tool_name == "list_sales_orders":
                    if any(w in q_lower for w in ("pending", "open", "draft", "unfulfilled")):
                        tool_args["status"] = "pending"
            else:
                def _run_plan():
                    return self.query_planner(
                        question=query_clean,
                        authenticated_user=authenticated_user,
                        available_tools=TOOL_DESCRIPTIONS,
                        permission_context=perm_summary,
                        conversation_history=history_summary,
                    )

                plan_res, provider_used = self.router.execute_with_fallback(_run_plan)
                tool_name = (getattr(plan_res, "tool_name", "") or "").strip()
                args_str = getattr(plan_res, "arguments_json", "{}") or "{}"

                try:
                    m = re.search(r"\{.*\}", args_str, re.DOTALL)
                    if m:
                        tool_args = json.loads(m.group(0))
                    else:
                        tool_args = json.loads(args_str)
                except Exception:
                    tool_args = {}

                if tool_name not in TOOL_REGISTRY:
                    tool_name = direct_tool_map.get(predicted_intent, "get_stock_balance")

                if tool_name in ("get_stock_balance", "get_item_details") and not tool_args.get("item_code"):
                    extracted = _extract_item_code(query_clean)
                    if extracted:
                        tool_args["item_code"] = extracted
                elif tool_name == "list_customers" and not tool_args.get("customer_name"):
                    cust_name = _extract_customer_name(query_clean)
                    if cust_name:
                        tool_args["customer_name"] = cust_name
                        tool_args["search"] = cust_name
                elif tool_name == "list_sales_orders" and not tool_args.get("status"):
                    if any(w in q_lower for w in ("pending", "open", "draft", "unfulfilled")):
                        tool_args["status"] = "pending"

            # 5c. Execute Live Tool
            tool_result = execute_tool(tool_name, tool_args, authenticated_user, session_id=session_id)

            if not tool_result.get("success"):
                err_msg = tool_result.get("message", "Could not complete operation.")
                return {
                    "intent": predicted_intent,
                    "response_text": f"ERPNext query failed: {err_msg}",
                    "data": tool_result,
                    "is_authenticated": True,
                    "provider_used": provider_used,
                }

            # 5d. Synthesize Conversational Answer using ResponseGenerationModule
            records = tool_result.get("records") or tool_result.get("record") or []
            speech_records = records if isinstance(records, list) else ([records] if isinstance(records, dict) else [])
            data_summary = json.dumps(tool_result, default=str)[:800]

            answer = ""
            try:
                def _run_response():
                    return self.response_generator(
                        question=query_clean,
                        erp_data_summary=data_summary,
                        conversation_history=history_summary,
                        user_role_context=f"{full_name} ({roles_str})",
                    )

                resp_gen, provider_used = self.router.execute_with_fallback(_run_response)
                answer = getattr(resp_gen, "answer", "") or ""
            except Exception as e:
                logger.warning(f"ResponseGenerationModule fallback to direct formatter: {e}")
                provider_used = "direct_tool_formatter"

            # Ensure answer is not empty or generic
            if not answer or len(answer.strip()) < 10:
                if tool_name == "get_stock_balance":
                    tot = tool_result.get("total_quantity", 0)
                    itm = tool_args.get("item_code") or "the requested item"
                    answer = f"We currently have {tot:.1f} units of {itm} in stock across active warehouses."
                elif tool_name == "get_pending_purchase_orders":
                    cnt = tool_result.get("count", 0)
                    tot = tool_result.get("total_pending_amount", 0.0)
                    answer = f"There are currently {cnt} pending purchase orders awaiting receipt or billing, with a total pending amount of PKR {tot:,.2f}."
                elif tool_name == "list_suppliers":
                    cnt = tool_result.get("count", 0)
                    names = [r.get("supplier_name") or r.get("name") for r in records[:5]]
                    answer = f"Orbis ERP has {cnt} registered active suppliers, including {', '.join(names)}."
                elif tool_name == "list_sales_orders":
                    cnt = tool_result.get("count", 0)
                    tot = tool_result.get("total_sales_amount", 0.0)
                    st = tool_args.get("status")
                    if st and str(st).lower() in ("pending", "open", "draft", "unfulfilled"):
                        answer = f"There are currently {cnt} pending sales orders totaling PKR {tot:,.2f}, awaiting delivery and billing."
                    else:
                        answer = f"Retrieved {cnt} recent sales orders, with a total volume of PKR {tot:,.2f}."
                elif tool_name == "list_customers":
                    cnt = tool_result.get("count", 0)
                    target = tool_args.get("customer_name") or tool_args.get("search") or tool_result.get("customer_name")
                    if target:
                        if cnt == 0:
                            answer = f"I could not find any customer account matching '{target}' in Orbis ERP."
                        else:
                            names = [r.get("customer_name") or r.get("name") for r in records[:3]]
                            answer = f"Found {cnt} customer account{'s' if cnt != 1 else ''} matching '{target}': {', '.join(names)}."
                    else:
                        names = [r.get("customer_name") or r.get("name") for r in records[:5]]
                        answer = f"Found {cnt} registered customer accounts in Orbis ERP, including {', '.join(names)}."
                elif tool_name == "list_quotations":
                    cnt = tool_result.get("count", 0)
                    tot = sum(float(r.get("grand_total", 0.0)) for r in records)
                    answer = f"There are {cnt} commercial quotations recorded in Orbis ERP, totaling PKR {tot:,.2f}."
                elif tool_name == "list_work_orders":
                    cnt = tool_result.get("count", 0)
                    answer = f"Retrieved {cnt} manufacturing work orders."
                elif tool_name == "get_production_status":
                    inp = tool_result.get("in_progress_count", 0)
                    cmp = tool_result.get("completed_count", 0)
                    pr = tool_result.get("produced_total_units", 0)
                    pl = tool_result.get("planned_total_units", 0)
                    answer = f"Production status: {inp} work orders in progress, {cmp} completed, with {pr:.0f} of {pl:.0f} planned automotive units produced."
                elif tool_name == "list_job_cards":
                    cnt = tool_result.get("count", 0)
                    answer = f"Found {cnt} active shop-floor job cards."
                elif tool_name == "list_boms":
                    cnt = tool_result.get("count", 0)
                    answer = f"Found {cnt} component Bills of Materials (BOMs)."
                elif tool_name == "list_quality_inspections":
                    cnt = tool_result.get("count", 0)
                    answer = f"Found {cnt} quality control inspection records."
                elif tool_name == "list_sales_invoices":
                    cnt = tool_result.get("count", 0)
                    tot = tool_result.get("total_invoiced", 0.0)
                    out = tool_result.get("total_outstanding", 0.0)
                    answer = f"Retrieved {cnt} sales invoices with total invoiced amount of PKR {tot:,.2f} and outstanding of PKR {out:,.2f}."
                elif tool_name == "get_payment_entries":
                    cnt = tool_result.get("count", 0)
                    tot = tool_result.get("total_paid_amount", 0.0)
                    answer = f"Retrieved {cnt} payment entries totaling PKR {tot:,.2f}."
                elif tool_name == "get_financial_summary":
                    rev = tool_result.get("total_revenue", 0.0)
                    out = tool_result.get("total_outstanding", 0.0)
                    col = tool_result.get("total_collected", 0.0)
                    answer = f"Financial overview: Total revenue of PKR {rev:,.2f}, total outstanding receivables of PKR {out:,.2f}, and total collections of PKR {col:,.2f}."
                elif tool_name == "list_employees":
                    cnt = tool_result.get("count", 0)
                    answer = f"Orbis ERP directory has {cnt} staff members registered."
                elif tool_name == "get_attendance_records":
                    pr = tool_result.get("present_count", 0)
                    ab = tool_result.get("absent_count", 0)
                    answer = f"Attendance status: {pr} employees present, {ab} employees absent across recorded logs."
                else:
                    answer = f"Query completed. Found {tool_result.get('count', 0)} matching records."

            table_speech = _format_table_records_for_speech(tool_name, speech_records)
            if tool_name == "list_sales_orders" and speech_records:
                total = float(tool_result.get("total_sales_amount", 0.0))
                count = tool_result.get("count", len(speech_records))
                answer = f"Found {count} recent sales orders totaling PKR {total:,.0f}. {table_speech}"
            elif table_speech:
                answer = f"{answer.rstrip()} {table_speech}"

            # Register interaction in conversation memory
            cached_records = speech_records
            conversation_manager.add_interaction(
                session_key, authenticated_user, query_clean, answer, tool_used=tool_name, records=cached_records
            )

            return {
                "status": "success",
                "intent": predicted_intent,
                "tool": tool_name,
                "response_text": answer,
                "data": tool_result,
                "is_authenticated": True,
                "provider_used": provider_used,
            }

        except ReasoningServiceUnavailableError as e:
            return {
                "status": "error",
                "intent": "service_unavailable",
                "response_text": str(e),
                "data": {"error": "SERVICE_UNAVAILABLE"},
                "is_authenticated": (authenticated_user != "Guest"),
                "provider_used": "none",
            }
        except Exception as e:
            logger.exception(f"Unexpected reasoning engine error: {e}")
            return {
                "status": "error",
                "intent": "error",
                "response_text": f"An unexpected error occurred during reasoning: {e}",
                "data": {"error": str(e)},
                "is_authenticated": (authenticated_user != "Guest"),
                "provider_used": "fallback",
            }


reasoning_engine = ReasoningEngine()
