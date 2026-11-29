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
import time
from typing import Any, Dict, List, Optional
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
    get_user_department_summary,
    get_user_roles,
    check_erpnext_user_exists,
)
from app.ai.erp_metadata import (
    resolve_canonical_doctype,
    resolve_operation_type,
    get_doctype_fields,
    get_doctype_mandatory_fields,
    get_universal_doctype_fields,
    DOCTYPE_TO_MODULE,
    get_supported_doctypes_summary,
)
from app.ai.pending_operations import pending_operation_manager
from app.ai.crud_parser import (
    extract_record_identifier,
    extract_target_field_term,
    extract_field_assignments,
    extract_field_value_for_target,
    validate_creation_payload,
    get_missing_field_specs,
    safe_parse_crud_json,
)
from app.ai.model_router import ModelRouter, ReasoningServiceUnavailableError
from app.ai.conversation_manager import conversation_manager
from app.ai.modules import (
    IntentModule,
    IdentityModule,
    QueryPlanningModule,
    DynamicQueryPlanningModule,
    DynamicCRUDPlanningModule,
    ResponseGenerationModule,
    GeneralConversationModule,
)
from app.ai.erp_tools import TOOL_REGISTRY, TOOL_DESCRIPTIONS, execute_tool

logger = logging.getLogger("orbis.ai.reasoning_engine")


def _format_table_records_for_speech(
    tool_name: str, records: List[Dict[str, Any]], max_rows: int = 8, max_fields: int = 5, doctype: Optional[str] = None
) -> str:
    """Describe the same visible rows and columns rendered by the portal table."""
    if not records:
        return ""

    fields = [key for key in records[0] if not key.startswith("_")][:max_fields]
    rows = records[:max_rows]
    if not fields or not rows:
        return ""

    labels = {
        "name": (doctype.lower() if doctype else "record") if tool_name == "query_erp_resource" else ("sales order" if tool_name == "list_sales_orders" else ("purchase order" if tool_name == "list_purchase_orders" else ("user" if tool_name == "list_users" else "record"))),
        "customer_name": "customer",
        "supplier_name": "supplier",
        "supplier": "supplier",
        "customer": "customer",
        "supplier_group": "supplier group",
        "department_name": "department",
        "department": "department",
        "employee_name": "employee",
        "item_code": "item code",
        "item_name": "item",
        "actual_qty": "actual stock",
        "projected_qty": "projected stock",
        "stock_uom": "unit",
        "full_name": "name",
        "user_type": "type",
        "transaction_date": "transaction date",
        "posting_date": "posting date",
        "grand_total": "grand total",
        "outstanding_amount": "outstanding balance",
        "delivery_status": "delivery status",
        "billing_status": "billing status",
        "status": "status",
    }
    spoken_rows = []
    for index, record in enumerate(rows, start=1):
        parts = []
        for key in fields:
            value = record.get(key)
            if value is None or value == "":
                value_text = "not provided"
            elif isinstance(value, list):
                value_text = ", ".join(str(v) for v in value[:3]) if value else "none"
            elif isinstance(value, (int, float)):
                value_text = f"{value:,.2f}".rstrip("0").rstrip(".")
            else:
                value_text = str(value)

            if (key in ("grand_total", "outstanding_amount", "paid_amount")) and value is not None:
                currency = record.get("currency") or "PKR"
                value_text = f"{currency} {value_text}"
            label = labels.get(key, key.replace("_", " "))
            parts.append(f"{label}: {value_text}")
        spoken_rows.append(f"Row {index}: " + "; ".join(parts) + ".")

    if doctype:
        plural_dt = doctype if doctype.lower().endswith("s") else f"{doctype}s"
        table_intro = f"The table below shows {len(rows)} {plural_dt}."
    elif tool_name == "list_sales_orders":
        table_intro = f"The table below shows {len(rows)} sales order{'s' if len(rows) != 1 else ''}."
    elif tool_name == "list_purchase_orders":
        table_intro = f"The table below shows {len(rows)} purchase order{'s' if len(rows) != 1 else ''}."
    elif tool_name == "list_users":
        table_intro = f"The table below shows {len(rows)} user account{'s' if len(rows) != 1 else ''}."
    elif tool_name == "list_departments":
        table_intro = f"The table below shows {len(rows)} department{'s' if len(rows) != 1 else ''}."
    elif tool_name == "list_suppliers":
        table_intro = f"The table below shows {len(rows)} supplier{'s' if len(rows) != 1 else ''}."
    elif tool_name == "list_employees":
        table_intro = f"The table below shows {len(rows)} employee{'s' if len(rows) != 1 else ''}."
    else:
        table_intro = f"The table below shows {len(rows)} record{'s' if len(rows) != 1 else ''}."
    if len(records) > max_rows:
        table_intro += f" Reading the first {max_rows} rows shown."
    return table_intro + " " + " ".join(spoken_rows)


def _build_record_matches_data(canonical_dt: str, records: list) -> list:
    """Builds a standardized selection list of matching records with exact IDs and distinguishing fields."""
    matches = []
    for r in records[:10]:
        doc_id = str(r.get("name") or "")
        title = (
            r.get("supplier_name")
            or r.get("customer_name")
            or r.get("item_name")
            or r.get("employee_name")
            or (f"{r.get('first_name', '')} {r.get('last_name', '')}".strip() if r.get("first_name") else None)
            or r.get("department_name")
            or r.get("title")
            or doc_id
        )
        matches.append({
            "name": doc_id,
            "title": str(title),
            "details": r,
        })
    return matches


class ReasoningEngine:
    """Central conversational reasoning coordinator powered by DSPy."""

    def __init__(self):
        self.router = ModelRouter()
        self.intent_module = IntentModule()
        self.identity_module = IdentityModule()
        self.query_planner = QueryPlanningModule()
        self.dynamic_planner = DynamicQueryPlanningModule()
        self.crud_planner = DynamicCRUDPlanningModule()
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
        try:
            from app.ai.workflow import run_orbis_workflow
            result = run_orbis_workflow(self, query_text, authenticated_user, session_id)
            if not isinstance(result, dict):
                result = {
                    "intent": "safe_fallback",
                    "response_text": "I was unable to complete your request. Please try again.",
                    "data": None,
                    "is_authenticated": (authenticated_user != "Guest"),
                    "provider_used": "type_safety_fallback",
                }
            return result
        except Exception as exc:
            logger.exception("[ReasoningEngine] Failure in process_query workflow: %s. Falling back to core.", exc)
            try:
                return self._process_query_core(query_text, authenticated_user, session_id)
            except Exception as core_exc:
                logger.exception("[ReasoningEngine] Core query processing failure: %s", core_exc)
                return {
                    "intent": "safe_fallback",
                    "response_text": "The Orbis assistant encountered a temporary service issue. Please try again.",
                    "data": {"error": "SERVICE_UNAVAILABLE", "message": str(core_exc)},
                    "is_authenticated": (authenticated_user != "Guest"),
                    "provider_used": "emergency_guardrail",
                }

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

        # 2. Retrieve Conversation Context & Active States
        session_ctx = conversation_manager.get_or_create_session(session_key, authenticated_user)
        history_summary = session_ctx.get_history_summary(limit=4)
        if long_term_context:
            history_summary = f"{history_summary}\nUser communication preferences (non-sensitive): {long_term_context}".strip()
        follow_up_data = session_ctx.resolve_follow_up(query_clean)

        # Check if an active pending operation or active draft exists
        active_pending = pending_operation_manager.get_active_operation(authenticated_user, session_id or "")
        active_draft = session_ctx.get_active_draft()

        # Immediate Voice Stop / Barge-in check (halts speech immediately without cancelling active draft/confirmation)
        q_stop_check = re.sub(r"[^\w\s]", "", query_clean.lower()).strip()
        pure_stop_words = (
            "stop",
            "stop speaking",
            "be quiet",
            "quiet",
            "cancel speaking",
            "silence",
            "shut up",
            "stop listening",
            "please stop",
            "orbis stop",
        )
        is_pure_stop = (
            q_stop_check in pure_stop_words
            or q_stop_check == "orbis stop"
            or (
                (q_stop_check.startswith("stop ") or q_stop_check.endswith(" stop"))
                and not any(crud_w in q_stop_check for crud_w in ("create", "update", "delete", "employee", "customer", "supplier", "record"))
            )
        )
        if is_pure_stop:
            return {
                "intent": "stop_speaking",
                "action": "stop_speaking",
                "tool": "stop_speaking",
                "response_text": "Speech stopped.",
                "data": None,
                "is_authenticated": bool(authenticated_user and authenticated_user != "Guest"),
                "provider_used": "voice_barge_in",
            }

        provider_used = "dspy"

        try:
            # ------------------------------------------------------------------
            # STEP A: Check for Active Pending Operation Confirmation or Cancellation
            # ------------------------------------------------------------------
            active_pending = pending_operation_manager.get_active_operation(authenticated_user, session_id or "")
            if active_pending:
                q_norm = re.sub(r"[^\w\s]", "", query_clean.lower()).strip()
                confirm_words = {
                    "yes", "confirm", "proceed", "yes confirm", "yes do it", "approve",
                    "yes please", "ok", "okay", "confirm operation", "go ahead", "do it",
                    "please confirm", "yes execute", "yes proceed", "affirmative", "correct",
                    "yes confirm operation", "confirm create", "confirm update", "confirm delete",
                    "confirm creation", "confirm deletion", "execute operation",
                    "continue", "save", "delete", "yes delete", "confirm and save", "save record",
                    "delete record"
                }
                cancel_words = {
                    "no", "cancel", "abort", "dont do it", "dont", "don't", "reject",
                    "cancel operation", "no cancel", "decline", "never mind", "nevermind",
                    "no dont", "no don't", "negative", "no cancel operation", "cancel create",
                    "cancel update", "cancel delete", "cancel deletion", "discard"
                }
                is_affirmative = (
                    q_norm in confirm_words
                    or (
                        any(q_norm.startswith(w) for w in ("yes", "confirm", "proceed", "approve", "continue", "save", "delete", "confirm create", "confirm update", "confirm delete"))
                        and not any(neg in q_norm for neg in ("not", "dont", "don't", "no", "cancel"))
                    )
                )
                is_negative = (
                    q_norm in cancel_words
                    or (
                        any(q_norm.startswith(w) for w in ("no", "cancel", "abort", "reject", "dont", "don't"))
                        and not any(pos in q_norm for pos in ("yes", "confirm", "proceed", "save", "delete", "continue"))
                    )
                )

                # Check for "change values" / "edit" command during review/confirmation
                edit_words = (
                    "change values", "change value", "edit", "modify", "change",
                    "edit fields", "change field", "change details", "correct"
                )
                if any(q_norm == ew or q_norm.startswith(ew + " ") for ew in edit_words):
                    pending_operation_manager.cancel_active_operation(authenticated_user, session_id or "", active_pending.operation_id)
                    if active_pending.operation_type == "create":
                        doctype_fields = get_universal_doctype_fields(active_pending.doctype)
                        curr_p = active_pending.payload or {}
                        m_specs = get_missing_field_specs(active_pending.doctype, curr_p)
                        f_data = {
                            "doctype": active_pending.doctype,
                            "module": DOCTYPE_TO_MODULE.get(active_pending.doctype, "General"),
                            "operation": "create",
                            "mandatory_fields": doctype_fields["mandatory_fields"],
                            "optional_fields": doctype_fields["optional_fields"],
                            "prefilled": curr_p,
                            "missing": [s.get("fieldname") for s in m_specs],
                        }
                        session_ctx.set_active_draft({
                            "doctype": active_pending.doctype,
                            "operation": "create",
                            "partial_payload": curr_p,
                            "mode": "ask_which_field",
                            "timestamp": time.time(),
                        })
                        spoken = "Which field would you like to change?"
                        return {
                            "status": "clarification_needed",
                            "intent": f"create_{active_pending.doctype.lower().replace(' ', '_')}",
                            "form_required": True,
                            "form_data": f_data,
                            "response_text": spoken,
                            "data": {"form_required": True, "form_data": f_data, "partial_payload": curr_p},
                            "is_authenticated": True,
                            "provider_used": "active_confirmation_to_edit",
                        }
                    elif active_pending.operation_type == "update":
                        doctype_fields = get_universal_doctype_fields(active_pending.doctype)
                        curr_record = active_pending.current_values or {}
                        proposed_changes = active_pending.payload or {}
                        merged_prefilled = {**curr_record, **proposed_changes}
                        form_data = {
                            "doctype": active_pending.doctype,
                            "docname": active_pending.docname,
                            "module": active_pending.module,
                            "operation": "update",
                            "current_values": curr_record,
                            "mandatory_fields": doctype_fields["mandatory_fields"],
                            "optional_fields": doctype_fields["optional_fields"],
                            "prefilled": merged_prefilled,
                        }
                        session_ctx.set_active_draft({
                            "doctype": active_pending.doctype,
                            "docname": active_pending.docname,
                            "operation": "update",
                            "current_values": curr_record,
                            "partial_payload": proposed_changes,
                            "timestamp": time.time(),
                        })
                        spoken = f"Here is the update form for {active_pending.doctype} '{active_pending.docname}'. Which field would you like to change?"
                        return {
                            "status": "clarification_needed",
                            "intent": f"update_{active_pending.doctype.lower().replace(' ', '_')}",
                            "form_required": True,
                            "form_data": form_data,
                            "response_text": spoken,
                            "data": {"form_required": True, "form_data": form_data, "partial_payload": proposed_changes},
                            "is_authenticated": True,
                            "provider_used": "active_confirmation_to_edit",
                        }
                reopen_words = (
                    "open the form", "show the form", "reopen the form", "show form", "open form",
                    "reopen form", "return to form", "back to form", "go back to form", "view form",
                    "show confirmation", "open confirmation", "view confirmation", "where is the form"
                )
                if any(q_norm == rw or q_norm.startswith(rw + " ") for rw in reopen_words):
                    spoken = f"Here is the confirmation for {active_pending.summary}. Please say 'Yes' to confirm or 'Cancel' to abort."
                    return {
                        "status": "clarification_needed",
                        "intent": "confirm_operation",
                        "confirmation_required": True,
                        "pending_operation": active_pending.to_dict(),
                        "response_text": spoken,
                        "data": {"confirmation_required": True, "pending_operation": active_pending.to_dict()},
                        "is_authenticated": True,
                        "provider_used": "active_confirmation_reopen",
                    }

                if is_affirmative:
                    ok, op, msg = pending_operation_manager.validate_and_consume(
                        authenticated_user, session_id or "", active_pending.operation_id
                    )
                    if not ok or not op:
                        return {
                            "status": "error",
                            "intent": f"{active_pending.operation_type}_confirmation",
                            "response_text": f"Confirmation failed: {msg}",
                            "data": {"error": "CONFIRMATION_FAILED", "message": msg},
                            "is_authenticated": True,
                            "provider_used": "confirmation_security_guardrail",
                        }

                    # Execute the approved operation
                    tool_to_call = f"{op.operation_type}_erp_resource"
                    tool_args = {"doctype": op.doctype}
                    if op.operation_type == "create":
                        tool_args["data"] = op.payload
                    elif op.operation_type == "update":
                        tool_args["docname"] = op.docname
                        tool_args["data"] = op.payload
                    elif op.operation_type == "delete":
                        tool_args["docname"] = op.docname

                    exec_res = execute_tool(tool_to_call, tool_args, authenticated_user, session_id=session_id)
                    if exec_res.get("success"):
                        doc_id = op.docname or exec_res.get("name") or exec_res.get("record", {}).get("name") or op.doctype
                        spoken = f"Operation confirmed. Successfully {op.operation_type}d {op.doctype} '{doc_id}' in ERPNext."
                        return {
                            "status": "success",
                            "intent": f"{op.operation_type}_{op.doctype.lower().replace(' ', '_')}",
                            "tool": tool_to_call,
                            "confirmation_required": False,
                            "response_text": spoken,
                            "data": exec_res,
                            "is_authenticated": True,
                            "provider_used": "pending_operation_executor",
                        }
                    else:
                        err = exec_res.get("message", "ERPNext operation failed.")
                        return {
                            "status": "error",
                            "intent": f"{op.operation_type}_{op.doctype.lower().replace(' ', '_')}",
                            "tool": tool_to_call,
                            "confirmation_required": False,
                            "response_text": f"ERPNext operation failed: {err}",
                            "data": exec_res,
                            "is_authenticated": True,
                            "provider_used": "pending_operation_executor",
                        }

                elif is_negative:
                    ok, op, msg = pending_operation_manager.cancel_active_operation(
                        authenticated_user, session_id or "", active_pending.operation_id
                    )
                    spoken = f"Operation cancelled. The proposed {active_pending.operation_type} for {active_pending.doctype} was aborted and no changes were made to ERPNext."
                    return {
                        "status": "cancelled",
                        "intent": "cancel_operation",
                        "confirmation_required": False,
                        "response_text": spoken,
                        "data": {"status": "cancelled", "operation_id": active_pending.operation_id},
                        "is_authenticated": True,
                        "provider_used": "pending_operation_cancel",
                    }

            # ------------------------------------------------------------------
            # STEP A.1: Check for Multi-turn Active CRUD Draft (Dynamic Field Collection)
            # ------------------------------------------------------------------
            active_draft = session_ctx.get_active_draft()
            if active_draft and not active_pending:
                q_clean_lower = re.sub(r"[^\w\s]", "", query_clean.lower()).strip()

                # If user explicitly starts a new CRUD command (e.g. 'create employee', 'create supplier'),
                # reset the old draft and allow the new operation to initialize cleanly.
                if re.match(r'^(?:create|new|add|make|delete|remove)\s+(?:a\s+|an\s+)?\w+', q_clean_lower) or (
                    re.match(r'^update\s+\w+', q_clean_lower) and active_draft.get("operation") != "update"
                ):
                    session_ctx.clear_active_draft()
                    active_draft = None

            if active_draft and not active_pending:
                cancel_words = (
                    "cancel", "abort", "no cancel", "never mind", "nevermind",
                    "dont create", "don't create", "reject", "decline", "discard",
                    "cancel operation", "cancel draft", "cancel form"
                )
                if any(q_clean_lower == cw or q_clean_lower.startswith(cw + " ") for cw in cancel_words):
                    doctype_draft = active_draft.get("doctype", "record")
                    op_draft = active_draft.get("operation", "create")
                    session_ctx.clear_active_draft()
                    return {
                        "status": "cancelled",
                        "intent": "cancel_draft",
                        "form_required": False,
                        "confirmation_required": False,
                        "response_text": f"Draft {op_draft} for {doctype_draft} has been cancelled. No changes were made in ERPNext.",
                        "data": {"status": "cancelled", "doctype": doctype_draft},
                        "is_authenticated": True,
                        "provider_used": "draft_cancellation",
                    }

                dt_draft = active_draft.get("doctype", "")
                op_draft = active_draft.get("operation", "create").lower()
                skip_words = (
                    "skip", "skip optional", "skip optional fields", "skip fields",
                    "done", "next", "continue", "proceed", "review", "submit", "submit form"
                )
                is_continue_cmd = any(q_clean_lower == sw or q_clean_lower.startswith(sw + " ") for sw in skip_words)

                reopen_words = (
                    "open the form", "show the form", "reopen the form", "show form", "open form",
                    "reopen form", "return to form", "back to form", "go back to form", "view form",
                    "where is the form", "focus form", "open dialog", "show dialog", "bring up form",
                    "display form", "display the form"
                )
                is_reopen_cmd = any(q_clean_lower == rw or q_clean_lower.startswith(rw + " ") for rw in reopen_words)

                new_assignments = extract_field_assignments(query_clean, dt_draft)
                is_json_submission = False
                try:
                    trimmed_q = query_clean.strip()
                    if trimmed_q.startswith("{") and trimmed_q.endswith("}"):
                        parsed_json = json.loads(trimmed_q)
                        if isinstance(parsed_json, dict):
                            new_assignments.update(parsed_json)
                            is_json_submission = True
                except Exception:
                    pass

                # Target field extraction if not matched by general assignment
                if not new_assignments and not is_continue_cmd and not is_reopen_cmd and op_draft == "create":
                    curr_mode = active_draft.get("mode", "field_entry")
                    if curr_mode == "field_entry":
                        target_fn = active_draft.get("target_field")
                        if not target_fn:
                            curr_p = active_draft.get("partial_payload", {})
                            missing_specs = get_missing_field_specs(dt_draft, curr_p)
                            if missing_specs:
                                target_fn = missing_specs[0].get("fieldname")
                                active_draft["target_field"] = target_fn
                                active_draft["target_label"] = missing_specs[0].get("label", target_fn)
                        if target_fn:
                            val = extract_field_value_for_target(query_clean, dt_draft, target_fn)
                            if isinstance(val, tuple) and len(val) == 2 and val[0] == "__CLARIFICATION__":
                                pass
                            elif val is not None:
                                new_assignments[target_fn] = val

                if op_draft == "select":
                    matches = active_draft.get("matches", [])
                    sub_op = active_draft.get("sub_operation", "update")
                    chosen = None
                    q_sel = query_clean.strip().lower()
                    # Check numeric index ("1", "select 1", "first", "second")
                    idx_match = re.search(r'\b(\d+)\b', q_sel)
                    if idx_match:
                        idx = int(idx_match.group(1)) - 1
                        if 0 <= idx < len(matches):
                            chosen = matches[idx]
                    elif "first" in q_sel and len(matches) >= 1:
                        chosen = matches[0]
                    elif "second" in q_sel and len(matches) >= 2:
                        chosen = matches[1]
                    elif "third" in q_sel and len(matches) >= 3:
                        chosen = matches[2]

                    if not chosen:
                        for m in matches:
                            m_name = str(m.get("name", "")).lower()
                            m_title = str(m.get("title", "")).lower()
                            if q_sel == m_name or q_sel == m_title or (m_name and m_name in q_sel) or (m_title and m_title in q_sel):
                                chosen = m
                                break

                    if not chosen:
                        return {
                            "status": "ambiguous_match",
                            "selection_required": True,
                            "selection_data": {
                                "doctype": dt_draft,
                                "operation": sub_op,
                                "target_name": active_draft.get("target_name", ""),
                                "matches": matches,
                            },
                            "intent": f"{sub_op}_{dt_draft.lower().replace(' ', '_')}",
                            "response_text": f"I couldn't match '{query_clean}' to one of the {dt_draft} records. Please select a record or say 'Cancel'.",
                            "data": {"selection_required": True, "doctype": dt_draft, "matches": matches},
                            "is_authenticated": True,
                            "provider_used": "crud_disambiguation",
                        }

                    session_ctx.clear_active_draft()
                    curr_record = chosen.get("details") or chosen
                    exact_name = chosen.get("name") or curr_record.get("name")

                    if sub_op == "delete":
                        if curr_record.get("docstatus", 0) == 1:
                            return {
                                "status": "forbidden",
                                "intent": f"delete_{dt_draft.lower().replace(' ', '_')}",
                                "response_text": f"Cannot delete {dt_draft} '{exact_name}' because it is a submitted document.",
                                "data": {"error": "SUBMITTED_DOC_CANNOT_DELETE"},
                                "is_authenticated": True,
                                "provider_used": "crud_guardrail",
                            }
                        summary = f"Permanently delete {dt_draft} '{exact_name}'."
                        op = pending_operation_manager.create_pending_operation(
                            user_id=authenticated_user,
                            session_id=session_id or "default_session",
                            operation_type="delete",
                            module=DOCTYPE_TO_MODULE.get(dt_draft, "General"),
                            doctype=dt_draft,
                            docname=exact_name,
                            payload={},
                            current_values=curr_record,
                            summary=summary,
                        )
                        preview = op.to_preview_dict()
                        return {
                            "status": "confirmation_required",
                            "intent": f"delete_{dt_draft.lower().replace(' ', '_')}",
                            "tool": "delete_erp_resource",
                            "confirmation_required": True,
                            "pending_operation": preview,
                            "response_text": f"Selected {dt_draft} '{exact_name}'. Please confirm permanent deletion or cancel.",
                            "data": {"confirmation_required": True, "pending_operation": preview},
                            "is_authenticated": True,
                            "provider_used": "crud_delete_confirmation",
                        }
                    else:
                        proposed_changes = active_draft.get("proposed_changes") or {}
                        if proposed_changes:
                            changes = {k: (curr_record.get(k), v) for k, v in proposed_changes.items()}
                            summary = f"Update {dt_draft} '{exact_name}': " + "; ".join(
                                f"{k} from '{curr_record.get(k)}' to '{v}'" for k, v in proposed_changes.items()
                            )
                            op = pending_operation_manager.create_pending_operation(
                                user_id=authenticated_user,
                                session_id=session_id or "default_session",
                                operation_type="update",
                                module=DOCTYPE_TO_MODULE.get(dt_draft, "General"),
                                doctype=dt_draft,
                                docname=exact_name,
                                payload=proposed_changes,
                                current_values=curr_record,
                                changes=changes,
                                summary=summary,
                            )
                            preview = op.to_preview_dict()
                            return {
                                "status": "confirmation_required",
                                "intent": f"update_{dt_draft.lower().replace(' ', '_')}",
                                "tool": "update_erp_resource",
                                "confirmation_required": True,
                                "pending_operation": preview,
                                "response_text": f"Selected {dt_draft} '{exact_name}'. Please confirm the update or cancel.",
                                "data": {"confirmation_required": True, "pending_operation": preview},
                                "is_authenticated": True,
                                "provider_used": "crud_update_confirmation",
                            }
                        else:
                            doctype_fields = get_universal_doctype_fields(dt_draft)
                            form_data = {
                                "doctype": dt_draft,
                                "docname": exact_name,
                                "module": DOCTYPE_TO_MODULE.get(dt_draft, "General"),
                                "operation": "update",
                                "current_values": curr_record,
                                "mandatory_fields": doctype_fields["mandatory_fields"],
                                "optional_fields": doctype_fields["optional_fields"],
                                "prefilled": curr_record,
                            }
                            session_ctx.set_active_draft({
                                "doctype": dt_draft,
                                "docname": exact_name,
                                "operation": "update",
                                "current_values": curr_record,
                                "partial_payload": {},
                                "timestamp": time.time(),
                            })
                            return {
                                "status": "clarification_needed",
                                "intent": f"update_{dt_draft.lower().replace(' ', '_')}",
                                "form_required": True,
                                "form_data": form_data,
                                "response_text": f"Selected {dt_draft} '{exact_name}'. Please complete the update fields in the form.",
                                "data": {"form_required": True, "form_data": form_data, "current_record": curr_record},
                                "is_authenticated": True,
                                "provider_used": "crud_update_form",
                            }

                if op_draft == "update":
                    if new_assignments:
                        active_draft.setdefault("partial_payload", {}).update(new_assignments)
                        session_ctx.set_active_draft(active_draft)

                    curr_record = active_draft.get("current_values", {})
                    exact_name = active_draft.get("docname", "")
                    proposed_changes = active_draft.get("partial_payload", {})

                    # Filter out unchanged fields if JSON form submitted all prefilled fields
                    effective_changes = {
                        k: v for k, v in proposed_changes.items()
                        if str(curr_record.get(k, "") or "") != str(v)
                    }

                    if is_reopen_cmd:
                        doctype_fields = get_universal_doctype_fields(dt_draft)
                        form_data = {
                            "doctype": dt_draft,
                            "module": DOCTYPE_TO_MODULE.get(dt_draft, "General"),
                            "operation": "update",
                            "docname": exact_name,
                            "target_name": exact_name,
                            "current_values": curr_record,
                            "prefilled": {**curr_record, **proposed_changes},
                            "mandatory_fields": doctype_fields["mandatory_fields"],
                            "optional_fields": doctype_fields["optional_fields"],
                            "editable_fields": [f.get("fieldname") for f in doctype_fields["mandatory_fields"] if f.get("fieldname") != "name"],
                        }
                        spoken = f"Here is your update form for {dt_draft} '{exact_name}'. Please review or update fields."
                        return {
                            "status": "clarification_needed",
                            "intent": f"update_{dt_draft.lower().replace(' ', '_')}",
                            "form_required": True,
                            "form_data": form_data,
                            "response_text": spoken,
                            "data": {"form_required": True, "form_data": form_data, "current_record": curr_record},
                            "is_authenticated": True,
                            "provider_used": "active_draft_reopen",
                        }

                    if (is_continue_cmd or is_json_submission) and effective_changes:
                        session_ctx.clear_active_draft()
                        changes = {k: (curr_record.get(k), v) for k, v in effective_changes.items()}
                        summary = f"Update {dt_draft} '{exact_name}': " + "; ".join(
                            f"{k} from '{curr_record.get(k)}' to '{v}'" for k, v in effective_changes.items()
                        )
                        op = pending_operation_manager.create_pending_operation(
                            user_id=authenticated_user,
                            session_id=session_id or "default_session",
                            operation_type="update",
                            module=DOCTYPE_TO_MODULE.get(dt_draft, "General"),
                            doctype=dt_draft,
                            docname=exact_name,
                            payload=effective_changes,
                            current_values=curr_record,
                            changes=changes,
                            summary=summary,
                        )
                        preview = op.to_preview_dict()
                        diff_lines = "\n".join(
                            f"- **{k.replace('_', ' ').title()}**: '{curr_record.get(k)}' -> **'{v}'**"
                            for k, v in effective_changes.items()
                        )
                        spoken = (
                            f"I have prepared the update for {dt_draft} '{exact_name}':\n\n"
                            f"{diff_lines}\n\n"
                            f"Would you like to apply these changes? Please say 'Confirm Update' or click Confirm."
                        )
                        return {
                            "status": "confirmation_required",
                            "intent": f"update_{dt_draft.lower().replace(' ', '_')}",
                            "tool": "update_erp_resource",
                            "form_required": False,
                            "confirmation_required": True,
                            "pending_operation": preview,
                            "response_text": spoken,
                            "data": {"confirmation_required": True, "pending_operation": preview},
                            "is_authenticated": True,
                            "provider_used": "interactive_form_to_confirmation",
                        }
                    else:
                        doctype_fields = get_universal_doctype_fields(dt_draft)
                        merged_prefilled = {**curr_record, **proposed_changes}
                        form_data = {
                            "doctype": dt_draft,
                            "docname": exact_name,
                            "module": DOCTYPE_TO_MODULE.get(dt_draft, "General"),
                            "operation": "update",
                            "current_values": curr_record,
                            "mandatory_fields": doctype_fields["mandatory_fields"],
                            "optional_fields": doctype_fields["optional_fields"],
                            "prefilled": merged_prefilled,
                        }
                        if new_assignments:
                            captured_str = ", ".join(f"{k.replace('_', ' ').title()}: {v}" for k, v in new_assignments.items())
                            spoken = f"Captured {captured_str}. Say 'Continue' to review changes or speak another field to update."
                        elif is_continue_cmd:
                            spoken = f"No changes detected yet for {dt_draft} '{exact_name}'. Please change at least one field or say 'Cancel'."
                        else:
                            spoken = f"Please specify a field and value to update for {dt_draft} '{exact_name}', or say 'Cancel'."
                        return {
                            "status": "clarification_needed",
                            "intent": f"update_{dt_draft.lower().replace(' ', '_')}",
                            "form_required": True,
                            "form_data": form_data,
                            "response_text": spoken,
                            "data": {"form_required": True, "form_data": form_data, "partial_payload": merged_prefilled},
                            "is_authenticated": True,
                            "provider_used": "interactive_form_guardrail",
                        }

                # CREATE draft handling (Sequential, Fully Voice-Guided)
                doctype_fields = get_universal_doctype_fields(dt_draft)
                curr_payload = active_draft.setdefault("partial_payload", {})
                mode = active_draft.get("mode", "field_entry")

                def _advance_create_to_confirmation(payload_to_confirm):
                    session_ctx.clear_active_draft()
                    summary = f"Create new {dt_draft} with {', '.join(f'{k}: {v}' for k, v in payload_to_confirm.items())}."
                    op = pending_operation_manager.create_pending_operation(
                        user_id=authenticated_user,
                        session_id=session_id or "default_session",
                        operation_type="create",
                        module=DOCTYPE_TO_MODULE.get(dt_draft, "General"),
                        doctype=dt_draft,
                        payload=payload_to_confirm,
                        summary=summary,
                    )
                    preview = op.to_preview_dict()
                    fields_list_str = "\n".join(f"- **{k.replace('_', ' ').title()}**: {v}" for k, v in payload_to_confirm.items())
                    spoken = (
                        f"All required details collected! I have prepared the creation of new {dt_draft}:\n\n"
                        f"{fields_list_str}\n\n"
                        f"Would you like me to create this record in ERPNext? Please choose **[ Yes, Confirm Operation ]** or **[ No, Cancel Operation ]**."
                    )
                    return {
                        "status": "confirmation_required",
                        "intent": f"create_{dt_draft.lower().replace(' ', '_')}",
                        "tool": "create_erp_resource",
                        "form_required": False,
                        "confirmation_required": True,
                        "pending_operation": preview,
                        "response_text": spoken,
                        "data": {
                            "confirmation_required": True,
                            "pending_operation": preview,
                        },
                        "is_authenticated": True,
                        "provider_used": "interactive_form_to_confirmation",
                    }

                def _build_create_form_data(p_load):
                    _, _, m_lbls = validate_creation_payload(dt_draft, p_load)
                    m_specs = get_missing_field_specs(dt_draft, p_load)
                    return {
                        "doctype": dt_draft,
                        "module": DOCTYPE_TO_MODULE.get(dt_draft, "General"),
                        "operation": "create",
                        "mandatory_fields": doctype_fields["mandatory_fields"],
                        "optional_fields": doctype_fields["optional_fields"],
                        "prefilled": p_load,
                        "missing": [s.get("fieldname") for s in m_specs],
                    }, m_lbls, m_specs

                # Handle JSON submission from manual form button clicks
                if is_reopen_cmd:
                    f_data, m_lbls, m_specs = _build_create_form_data(curr_payload)
                    first_missing = m_specs[0] if m_specs else None
                    target_fn = first_missing.get("fieldname") if first_missing else None
                    target_lbl = first_missing.get("label", target_fn) if first_missing else None
                    if target_fn:
                        active_draft["target_field"] = target_fn
                        active_draft["target_label"] = target_lbl
                        active_draft["mode"] = "field_entry"
                        session_ctx.set_active_draft(active_draft)
                        spoken = f"Here is your {dt_draft} form. What is the {target_lbl}?"
                    else:
                        spoken = f"Here is your {dt_draft} form. All required fields are completed. Would you like to continue or change anything?"
                    return {
                        "status": "clarification_needed",
                        "intent": f"create_{dt_draft.lower().replace(' ', '_')}",
                        "form_required": True,
                        "form_data": f_data,
                        "response_text": spoken,
                        "data": {"form_required": True, "form_data": f_data, "partial_payload": curr_payload},
                        "is_authenticated": True,
                        "provider_used": "active_draft_reopen",
                    }

                if is_json_submission:
                    if new_assignments:
                        curr_payload.update(new_assignments)
                    is_valid, final_payload, _ = validate_creation_payload(dt_draft, curr_payload)
                    if is_valid:
                        return _advance_create_to_confirmation(final_payload)
                    else:
                        f_data, m_lbls, m_specs = _build_create_form_data(curr_payload)
                        first_missing = m_specs[0] if m_specs else None
                        if first_missing:
                            active_draft["target_field"] = first_missing["fieldname"]
                            active_draft["target_label"] = first_missing["label"]
                            active_draft["mode"] = "field_entry"
                            session_ctx.set_active_draft(active_draft)
                            spoken = f"Please complete the required fields. What is the {first_missing['label']}?"
                        else:
                            spoken = "Please complete the required fields in the form."
                        return {
                            "status": "clarification_needed",
                            "intent": f"create_{dt_draft.lower().replace(' ', '_')}",
                            "form_required": True,
                            "form_data": f_data,
                            "response_text": spoken,
                            "data": {"form_required": True, "form_data": f_data, "partial_payload": curr_payload},
                            "is_authenticated": True,
                            "provider_used": "interactive_form_guardrail",
                        }

                # Mode 1: ask_change -> After all required fields are complete, asking if user wants to change anything
                if mode == "ask_change":
                    f_data, _, _ = _build_create_form_data(curr_payload)
                    if q_clean_lower in ("no", "nope", "nothing", "all good", "looks good", "no change", "none", "fine", "no thanks"):
                        active_draft["mode"] = "ask_continue"
                        session_ctx.set_active_draft(active_draft)
                        spoken = "Would you like to continue and review the record?"
                        return {
                            "status": "clarification_needed",
                            "intent": f"create_{dt_draft.lower().replace(' ', '_')}",
                            "form_required": True,
                            "form_data": f_data,
                            "response_text": spoken,
                            "data": {"form_required": True, "form_data": f_data, "partial_payload": curr_payload},
                            "is_authenticated": True,
                            "provider_used": "interactive_form_guardrail",
                        }
                    elif is_continue_cmd:
                        return _advance_create_to_confirmation(curr_payload)
                    elif any(q_clean_lower == w or q_clean_lower.startswith(w + " ") for w in ("yes", "yeah", "yep", "change", "want to change", "edit", "modify", "correct")):
                        active_draft["mode"] = "ask_which_field"
                        session_ctx.set_active_draft(active_draft)
                        spoken = "Which field would you like to change?"
                        return {
                            "status": "clarification_needed",
                            "intent": f"create_{dt_draft.lower().replace(' ', '_')}",
                            "form_required": True,
                            "form_data": f_data,
                            "response_text": spoken,
                            "data": {"form_required": True, "form_data": f_data, "partial_payload": curr_payload},
                            "is_authenticated": True,
                            "provider_used": "interactive_form_guardrail",
                        }
                    elif new_assignments:
                        curr_payload.update(new_assignments)
                        session_ctx.set_active_draft(active_draft)
                        f_data, _, _ = _build_create_form_data(curr_payload)
                        captured_str = ", ".join(f"{k.replace('_', ' ').title()}: {v}" for k, v in new_assignments.items())
                        spoken = f"Updated {captured_str}. Would you like to change anything else?"
                        return {
                            "status": "clarification_needed",
                            "intent": f"create_{dt_draft.lower().replace(' ', '_')}",
                            "form_required": True,
                            "form_data": f_data,
                            "response_text": spoken,
                            "data": {"form_required": True, "form_data": f_data, "partial_payload": curr_payload},
                            "is_authenticated": True,
                            "provider_used": "interactive_form_guardrail",
                        }
                    else:
                        spoken = "Please say 'Yes' to change a field, or 'Continue' to proceed to confirmation."
                        return {
                            "status": "clarification_needed",
                            "intent": f"create_{dt_draft.lower().replace(' ', '_')}",
                            "form_required": True,
                            "form_data": f_data,
                            "response_text": spoken,
                            "data": {"form_required": True, "form_data": f_data, "partial_payload": curr_payload},
                            "is_authenticated": True,
                            "provider_used": "interactive_form_guardrail",
                        }

                # Mode 2: ask_which_field -> User specifying which field to change
                if mode == "ask_which_field":
                    f_data, _, _ = _build_create_form_data(curr_payload)
                    if new_assignments:
                        curr_payload.update(new_assignments)
                        active_draft["mode"] = "ask_change"
                        active_draft.pop("target_field", None)
                        active_draft.pop("target_label", None)
                        session_ctx.set_active_draft(active_draft)
                        f_data, _, _ = _build_create_form_data(curr_payload)
                        captured_str = ", ".join(f"{k.replace('_', ' ').title()}: {v}" for k, v in new_assignments.items())
                        spoken = f"Updated {captured_str}. Would you like to change anything else?"
                        return {
                            "status": "clarification_needed",
                            "intent": f"create_{dt_draft.lower().replace(' ', '_')}",
                            "form_required": True,
                            "form_data": f_data,
                            "response_text": spoken,
                            "data": {"form_required": True, "form_data": f_data, "partial_payload": curr_payload},
                            "is_authenticated": True,
                            "provider_used": "interactive_form_guardrail",
                        }

                    all_fields = doctype_fields.get("mandatory_fields", []) + doctype_fields.get("optional_fields", [])
                    matched_field = None
                    for f in all_fields:
                        fn = f.get("fieldname", "").lower()
                        lbl = f.get("label", "").lower()
                        if q_clean_lower == fn or q_clean_lower == lbl or (lbl and lbl in q_clean_lower) or (fn and fn in q_clean_lower):
                            matched_field = f
                            break
                    if matched_field:
                        active_draft["target_field"] = matched_field["fieldname"]
                        active_draft["target_label"] = matched_field["label"]
                        active_draft["mode"] = "ask_new_value"
                        session_ctx.set_active_draft(active_draft)
                        spoken = f"What is the new value for {matched_field['label']}?"
                        return {
                            "status": "clarification_needed",
                            "intent": f"create_{dt_draft.lower().replace(' ', '_')}",
                            "form_required": True,
                            "form_data": f_data,
                            "response_text": spoken,
                            "data": {"form_required": True, "form_data": f_data, "partial_payload": curr_payload},
                            "is_authenticated": True,
                            "provider_used": "interactive_form_guardrail",
                        }
                    else:
                        spoken = f"I couldn't identify that field in {dt_draft}. Which field would you like to change?"
                        return {
                            "status": "clarification_needed",
                            "intent": f"create_{dt_draft.lower().replace(' ', '_')}",
                            "form_required": True,
                            "form_data": f_data,
                            "response_text": spoken,
                            "data": {"form_required": True, "form_data": f_data, "partial_payload": curr_payload},
                            "is_authenticated": True,
                            "provider_used": "interactive_form_guardrail",
                        }

                # Mode 3: ask_new_value -> User providing the new value for target_field
                if mode == "ask_new_value":
                    target_fn = active_draft.get("target_field")
                    target_lbl = active_draft.get("target_label", target_fn)
                    val = extract_field_value_for_target(query_clean, dt_draft, target_fn) if target_fn else None
                    if isinstance(val, tuple) and len(val) == 2 and val[0] == "__CLARIFICATION__":
                        f_data, _, _ = _build_create_form_data(curr_payload)
                        spoken = val[1]
                        return {
                            "status": "clarification_needed",
                            "intent": f"create_{dt_draft.lower().replace(' ', '_')}",
                            "form_required": True,
                            "form_data": f_data,
                            "response_text": spoken,
                            "data": {"form_required": True, "form_data": f_data, "partial_payload": curr_payload},
                            "is_authenticated": True,
                            "provider_used": "date_clarification_guardrail",
                        }
                    elif val is not None:
                        curr_payload[target_fn] = val
                        active_draft["mode"] = "ask_change"
                        active_draft.pop("target_field", None)
                        active_draft.pop("target_label", None)
                        session_ctx.set_active_draft(active_draft)
                        f_data, _, _ = _build_create_form_data(curr_payload)
                        spoken = f"Updated {target_lbl} to {val}. Would you like to change anything else?"
                        return {
                            "status": "clarification_needed",
                            "intent": f"create_{dt_draft.lower().replace(' ', '_')}",
                            "form_required": True,
                            "form_data": f_data,
                            "response_text": spoken,
                            "data": {"form_required": True, "form_data": f_data, "partial_payload": curr_payload},
                            "is_authenticated": True,
                            "provider_used": "interactive_form_guardrail",
                        }
                    else:
                        f_data, _, _ = _build_create_form_data(curr_payload)
                        spoken = f"Could you please specify the new value for {target_lbl}?"
                        return {
                            "status": "clarification_needed",
                            "intent": f"create_{dt_draft.lower().replace(' ', '_')}",
                            "form_required": True,
                            "form_data": f_data,
                            "response_text": spoken,
                            "data": {"form_required": True, "form_data": f_data, "partial_payload": curr_payload},
                            "is_authenticated": True,
                            "provider_used": "interactive_form_guardrail",
                        }

                # Mode 4: ask_continue -> User deciding whether to continue
                if mode == "ask_continue":
                    if any(q_clean_lower == w or q_clean_lower.startswith(w + " ") for w in ("yes", "continue", "proceed", "next", "ok", "sure", "review", "confirm")):
                        return _advance_create_to_confirmation(curr_payload)
                    elif any(q_clean_lower == w or q_clean_lower.startswith(w + " ") for w in ("no", "cancel", "stop", "abort")):
                        session_ctx.clear_active_draft()
                        return {
                            "status": "cancelled",
                            "intent": "cancel_draft",
                            "form_required": False,
                            "confirmation_required": False,
                            "response_text": f"Draft create for {dt_draft} has been cancelled. No changes were made in ERPNext.",
                            "data": {"status": "cancelled", "doctype": dt_draft},
                            "is_authenticated": True,
                            "provider_used": "draft_cancellation",
                        }
                    else:
                        f_data, _, _ = _build_create_form_data(curr_payload)
                        spoken = "Please say 'Continue' to review and confirm, or 'Cancel' to discard."
                        return {
                            "status": "clarification_needed",
                            "intent": f"create_{dt_draft.lower().replace(' ', '_')}",
                            "form_required": True,
                            "form_data": f_data,
                            "response_text": spoken,
                            "data": {"form_required": True, "form_data": f_data, "partial_payload": curr_payload},
                            "is_authenticated": True,
                            "provider_used": "interactive_form_guardrail",
                        }

                # Mode 5: field_entry -> Collecting required fields sequentially
                if is_continue_cmd:
                    is_valid, final_payload, _ = validate_creation_payload(dt_draft, curr_payload)
                    if is_valid:
                        return _advance_create_to_confirmation(final_payload)
                    else:
                        f_data, m_lbls, m_specs = _build_create_form_data(curr_payload)
                        first_missing = m_specs[0] if m_specs else None
                        if first_missing:
                            active_draft["target_field"] = first_missing["fieldname"]
                            active_draft["target_label"] = first_missing["label"]
                            session_ctx.set_active_draft(active_draft)
                            spoken = f"Cannot continue yet. What is the {first_missing['label']}?"
                        else:
                            spoken = "Cannot continue yet. Please complete the required fields."
                        return {
                            "status": "clarification_needed",
                            "intent": f"create_{dt_draft.lower().replace(' ', '_')}",
                            "form_required": True,
                            "form_data": f_data,
                            "response_text": spoken,
                            "data": {"form_required": True, "form_data": f_data, "partial_payload": curr_payload},
                            "is_authenticated": True,
                            "provider_used": "interactive_form_guardrail",
                        }

                target_fn = active_draft.get("target_field")
                target_lbl = active_draft.get("target_label", target_fn)
                if not new_assignments and target_fn:
                    val = extract_field_value_for_target(query_clean, dt_draft, target_fn)
                    if isinstance(val, tuple) and len(val) == 2 and val[0] == "__CLARIFICATION__":
                        f_data, _, _ = _build_create_form_data(curr_payload)
                        spoken = val[1]
                        return {
                            "status": "clarification_needed",
                            "intent": f"create_{dt_draft.lower().replace(' ', '_')}",
                            "form_required": True,
                            "form_data": f_data,
                            "response_text": spoken,
                            "data": {"form_required": True, "form_data": f_data, "partial_payload": curr_payload},
                            "is_authenticated": True,
                            "provider_used": "date_clarification_guardrail",
                        }
                    elif val is not None:
                        new_assignments[target_fn] = val

                if new_assignments:
                    curr_payload.update(new_assignments)
                    is_valid, final_payload, _ = validate_creation_payload(dt_draft, curr_payload)
                    f_data, m_lbls, m_specs = _build_create_form_data(final_payload)
                    if not is_valid:
                        next_spec = m_specs[0]
                        active_draft["target_field"] = next_spec["fieldname"]
                        active_draft["target_label"] = next_spec["label"]
                        active_draft["mode"] = "field_entry"
                        session_ctx.set_active_draft(active_draft)
                        captured_str = ", ".join(f"{k.replace('_', ' ').title()} as {v}" for k, v in new_assignments.items())
                        spoken = f"Set {captured_str}. What is the {next_spec['label']}?"
                        return {
                            "status": "clarification_needed",
                            "intent": f"create_{dt_draft.lower().replace(' ', '_')}",
                            "form_required": True,
                            "form_data": f_data,
                            "response_text": spoken,
                            "data": {"form_required": True, "form_data": f_data, "partial_payload": final_payload},
                            "is_authenticated": True,
                            "provider_used": "interactive_form_guardrail",
                        }
                    else:
                        active_draft["mode"] = "ask_change"
                        active_draft.pop("target_field", None)
                        active_draft.pop("target_label", None)
                        session_ctx.set_active_draft(active_draft)
                        spoken = "All required fields are completed. Would you like to change anything?"
                        return {
                            "status": "clarification_needed",
                            "intent": f"create_{dt_draft.lower().replace(' ', '_')}",
                            "form_required": True,
                            "form_data": f_data,
                            "response_text": spoken,
                            "data": {"form_required": True, "form_data": f_data, "partial_payload": final_payload},
                            "is_authenticated": True,
                            "provider_used": "interactive_form_guardrail",
                        }
                else:
                    f_data, _, _ = _build_create_form_data(curr_payload)
                    spoken = f"Could you please specify the {target_lbl}?" if target_lbl else f"Please complete the required fields in the form."
                    return {
                        "status": "clarification_needed",
                        "intent": f"create_{dt_draft.lower().replace(' ', '_')}",
                        "form_required": True,
                        "form_data": f_data,
                        "response_text": spoken,
                        "data": {"form_required": True, "form_data": f_data, "partial_payload": curr_payload},
                        "is_authenticated": True,
                        "provider_used": "interactive_form_guardrail",
                    }

            # 3. Fast Deterministic Intent Pre-check for Voice Authentication & Sign-in
            q_lower = query_clean.lower()
            voice_auth_phrases = (
                "authenticate my voice", "voice login", "sign in with voice", "sign in with my voice",
                "voice sign in", "verify my voice", "voice authentication", "login with voice",
                "login with my voice", "am i signed in", "is my voice verified", "sign me in with voice",
                "sign me in with my voice", "voice verification", "authenticate voice", "voice sign-in",
                "voice log in", "voice verify"
            )
            is_voice_auth_query = any(p in q_lower for p in voice_auth_phrases)
            if is_voice_auth_query:
                if authenticated_user and authenticated_user != "Guest" and user_info.get("exists") and user_info.get("is_enabled"):
                    user_display_name = full_name or authenticated_user
                    spoken = f"Your voice has been successfully verified and you are signed in as {user_display_name}. How can I help you today?"
                    conversation_manager.add_interaction(
                        session_key, authenticated_user, query_clean, spoken, tool_used="voice_authentication"
                    )
                    return {
                        "status": "success",
                        "intent": "voice_authentication_verified",
                        "response_text": spoken,
                        "data": {
                            "user_id": authenticated_user,
                            "full_name": user_display_name,
                            "roles": filtered_roles,
                            "is_authenticated": True,
                        },
                        "is_authenticated": True,
                        "provider_used": "voice_identity_system_event",
                    }
                else:
                    spoken = "I could not verify your voice. Please complete voice enrollment or log in to your ERP account."
                    return {
                        "status": "unverified",
                        "intent": "voice_authentication_failed",
                        "response_text": spoken,
                        "data": {"user": "Guest", "is_authenticated": False},
                        "is_authenticated": False,
                        "provider_used": "voice_identity_system_event",
                    }

            # Fast Deterministic Intent Pre-check for Identity & Permissions
            # (Allows instant zero-latency routing for standard identity queries, but generates natural responses via DSPy)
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

                # Do not generate identity claims if authenticated user information is unavailable
                if not user_info.get("exists") or not user_info.get("is_enabled"):
                    spoken = (
                        f"Account information for '{authenticated_user}' could not be verified in ERPNext. "
                        "Please contact your system administrator."
                    )
                    return {
                        "intent": "who_am_i" if is_identity_query else "what_can_i_do",
                        "response_text": spoken,
                        "data": {"user_id": authenticated_user, "is_authenticated": False},
                        "is_authenticated": False,
                        "provider_used": "security_guardrail",
                    }

                # Generate personalized natural explanation using IdentityModule
                try:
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
                except Exception as e:
                    logger.warning("Identity reasoning LLM unavailable (%s); using deterministic verified profile", e)
                    answer = ""
                    provider_used = "deterministic_identity_fallback"

                # Clean up answer or fall back to deterministic response using verified user data
                if not answer or len(answer.strip()) < 10:
                    answer = f"I recognize your enrolled voice. You are logged in as {full_name}, and your ERPNext account has the {roles_str} roles. {perm_summary}"
                    if provider_used != "deterministic_identity_fallback":
                        provider_used = "deterministic_identity_guardrail"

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
            # BRANCH 3: Dynamic Universal ERP Planning & DocType Resolution
            # ==================================================================
            # Check for conceptual ERP questions and greetings first
            is_greeting = any(w in q_lower for w in ("good morning", "good afternoon", "good evening", "hello", "hi orbis", "hey orbis"))
            is_conceptual = any(w in q_lower for w in (
                "what is a stock reconciliation", "explain stock reconciliation", "what is stock reconciliation",
                "what is a purchase order", "can you explain", "explain what is", "what does an erp", "what is an erp"
            ))

            if is_greeting:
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

            if is_conceptual:
                try:
                    def _run_general():
                        return self.general_chat(
                            question=query_clean,
                            user_context=f"{full_name}, {roles_str}",
                            conversation_history=history_summary,
                        )
                    chat_res, provider_used = self.router.execute_with_fallback(_run_general)
                    answer = getattr(chat_res, "response", "") or ""
                except Exception as e:
                    logger.warning("General conversation LLM unavailable (%s); using conversational fallback", e)
                    answer = ""
                    provider_used = "conversational_fallback"

                if not answer or len(answer.strip()) < 5:
                    answer = "I am Orbis, your ERP assistant. The reasoning engine is currently unavailable to answer general inquiries, but you can still query your authorized ERP records."
                    provider_used = "conversational_fallback"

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
            # PERMISSION DENIAL HELPER
            # ==================================================================
            def _deny_permission(doctype_name: str, reason: str, op_name: str = "read"):
                dept_sum = get_user_department_summary(authenticated_user, session_id=session_id)
                allowed_ops = dept_sum.get("available_operations", [])
                ops_str = "; ".join(allowed_ops[:3]) if allowed_ops else "basic operations"
                spoken = (
                    f"You do not have permission to {op_name} {doctype_name}. "
                    f"Your role only allows {ops_str}. Please contact your administrator for additional access."
                )
                if doctype_name == "Bin":
                    denied_intent = "check_stock"
                elif doctype_name == "Department":
                    denied_intent = "list_departments"
                elif doctype_name == "User":
                    denied_intent = "list_users"
                else:
                    denied_intent = f"{op_name}_{doctype_name.lower().replace(' ', '_')}s"

                return {
                    "status": "permission_denied",
                    "intent": denied_intent,
                    "response_text": spoken,
                    "data": {"error": "RBAC_RESTRICTED", "message": reason, "allowed_operations": allowed_ops},
                    "is_authenticated": (authenticated_user != "Guest"),
                    "provider_used": provider_used,
                }

            # ==================================================================
            # BRANCH 2.5: Dynamic Universal CRUD Operations (CREATE, UPDATE, DELETE)
            # ==================================================================
            op_type = resolve_operation_type(query_clean)
            c_pred = None

            if op_type in ("create", "update", "delete"):
                canonical_dt = resolve_canonical_doctype(query_clean)
                if not canonical_dt or not c_pred:
                    try:
                        def _run_crud_plan():
                            return self.crud_planner(
                                instruction=query_clean,
                                user_identity=f"{full_name} ({authenticated_user})",
                                conversation_history=history_summary,
                            )
                        c_pred, provider_used = self.router.execute_with_fallback(_run_crud_plan)
                        if not canonical_dt:
                            dt_cand = getattr(c_pred, "target_doctype", "") or ""
                            canonical_dt = resolve_canonical_doctype(dt_cand) or dt_cand
                    except Exception as e:
                        logger.warning("CRUD planner fallback: %s", e)

                # Refuse destructive bulk actions
                if op_type == "delete" and any(w in q_lower for w in ("delete all", "drop table", "drop database", "truncate", "destroy all", "erase all", "remove all")):
                    spoken = "I cannot perform destructive bulk operations. Only specific, verified records may be deleted with explicit confirmation."
                    return {
                        "intent": "unsupported_operation",
                        "response_text": spoken,
                        "data": {"error": "UNSUPPORTED_OPERATION"},
                        "is_authenticated": (authenticated_user != "Guest"),
                        "provider_used": "safety_guardrail",
                    }

                if not canonical_dt:
                    return {
                        "status": "clarification_needed",
                        "intent": f"{op_type}_resource",
                        "response_text": f"Could you please specify which ERPNext DocType you would like to {op_type} (e.g. Supplier, Customer, Item, Material Request)?",
                        "data": {"error": "UNKNOWN_DOCTYPE"},
                        "is_authenticated": (authenticated_user != "Guest"),
                        "provider_used": "crud_guardrail",
                    }

                # RBAC gate for the target mutation
                perm = check_user_doctype_permission(
                    authenticated_user,
                    canonical_dt,
                    session_id,
                    ptype="create" if op_type == "create" else ("delete" if op_type == "delete" else "write"),
                )
                if not perm.allowed:
                    return _deny_permission(canonical_dt, perm.reason, op_type)

                # ==========================
                # CREATE
                # ==========================
                if op_type == "create":
                    # Use strictly user-supplied values from speech/text and genuine ERPNext metadata defaults
                    # Never invent business data from LLM hallucinations
                    payload = extract_field_assignments(query_clean, canonical_dt)
                    is_valid, final_payload, missing = validate_creation_payload(canonical_dt, payload)
                    if not is_valid:
                        missing_labels = [m for m in missing if m]
                        missing_specs = get_missing_field_specs(canonical_dt, final_payload)
                        doctype_fields = get_universal_doctype_fields(canonical_dt)
                        form_data = {
                            "doctype": canonical_dt,
                            "module": DOCTYPE_TO_MODULE.get(canonical_dt, "General"),
                            "operation": "create",
                            "mandatory_fields": doctype_fields["mandatory_fields"],
                            "optional_fields": doctype_fields["optional_fields"],
                            "prefilled": final_payload,
                            "missing": [s.get("fieldname") for s in missing_specs],
                        }
                        first_missing = missing_specs[0] if missing_specs else None
                        target_fn = first_missing.get("fieldname", "") if first_missing else ""
                        target_lbl = first_missing.get("label", target_fn) if first_missing else ""
                        session_ctx.set_active_draft({
                            "doctype": canonical_dt,
                            "operation": "create",
                            "partial_payload": final_payload,
                            "target_field": target_fn,
                            "target_label": target_lbl,
                            "mode": "field_entry",
                            "timestamp": time.time(),
                        })
                        spoken = f"Please complete the required fields in the form. What is the {target_lbl}?" if target_lbl else f"Please complete the required fields in the form to create a new {canonical_dt}."
                        return {
                            "status": "clarification_needed",
                            "intent": f"create_{canonical_dt.lower().replace(' ', '_')}",
                            "form_required": True,
                            "form_data": form_data,
                            "response_text": spoken,
                            "data": {
                                "form_required": True,
                                "form_data": form_data,
                                "missing_fields": missing_labels,
                                "partial_payload": final_payload,
                            },
                            "is_authenticated": True,
                            "provider_used": "mandatory_fields_guardrail",
                        }

                    summary = f"Create new {canonical_dt} with {', '.join(f'{k}: {v}' for k, v in final_payload.items())}."
                    op = pending_operation_manager.create_pending_operation(
                        user_id=authenticated_user,
                        session_id=session_id or "default_session",
                        operation_type="create",
                        module=DOCTYPE_TO_MODULE.get(canonical_dt, "General"),
                        doctype=canonical_dt,
                        payload=final_payload,
                        summary=summary,
                    )
                    preview = op.to_preview_dict()
                    fields_list_str = "\n".join(f"- **{k.replace('_', ' ').title()}**: {v}" for k, v in final_payload.items())
                    spoken = (
                        f"I have prepared the creation of new {canonical_dt} with the following details:\n\n"
                        f"{fields_list_str}\n\n"
                        f"Would you like me to create this record in ERPNext? Please choose **[ Yes, Confirm Operation ]** or **[ No, Cancel Operation ]**."
                    )
                    return {
                        "status": "confirmation_required",
                        "intent": f"create_{canonical_dt.lower().replace(' ', '_')}",
                        "tool": "create_erp_resource",
                        "confirmation_required": True,
                        "pending_operation": preview,
                        "response_text": spoken,
                        "data": {
                            "confirmation_required": True,
                            "pending_operation": preview,
                        },
                        "is_authenticated": True,
                        "provider_used": provider_used,
                    }

                # ==========================
                # UPDATE
                # ==========================
                elif op_type == "update":
                    target_name = extract_record_identifier(query_clean, canonical_dt)
                    if not target_name and c_pred:
                        cand_name = (getattr(c_pred, "target_docname", "") or "").strip()
                        if cand_name and cand_name.lower() not in ("supplier", "customer", "item", "the", "a", "record", "employee", "user", "department"):
                            target_name = cand_name

                    if not target_name:
                        field_term = extract_target_field_term(query_clean, canonical_dt)
                        if field_term:
                            spoken = (
                                f"Which {canonical_dt} would you like to update? "
                                f"(Also, regarding '{field_term}', please clarify if you mean phone number, tax ID, or another detail.)"
                            )
                            return {
                                "status": "clarification_needed",
                                "intent": f"update_{canonical_dt.lower().replace(' ', '_')}",
                                "response_text": spoken,
                                "data": {"error": "MISSING_RECORD_IDENTIFIER", "field_term": field_term},
                                "is_authenticated": True,
                                "provider_used": "crud_guardrail",
                            }

                        search_tool_res = execute_tool(
                            "query_erp_resource",
                            {"doctype": canonical_dt, "filters": {}, "limit": 10},
                            authenticated_user,
                            session_id=session_id,
                        )
                        records = search_tool_res.get("records") or []
                        if records:
                            matches_data = _build_record_matches_data(canonical_dt, records)
                            proposed_changes = extract_field_assignments(query_clean, canonical_dt)
                            session_ctx.set_active_draft({
                                "operation": "select",
                                "sub_operation": "update",
                                "doctype": canonical_dt,
                                "target_name": "",
                                "matches": matches_data,
                                "proposed_changes": proposed_changes,
                                "timestamp": time.time(),
                            })
                            spoken = f"Which {canonical_dt} would you like to update? Here are the accessible records. Please select one or speak its name or ID."
                            return {
                                "status": "ambiguous_match",
                                "selection_required": True,
                                "selection_data": {
                                    "doctype": canonical_dt,
                                    "operation": "update",
                                    "target_name": "",
                                    "matches": matches_data,
                                },
                                "intent": f"update_{canonical_dt.lower().replace(' ', '_')}",
                                "response_text": spoken,
                                "data": {
                                    "selection_required": True,
                                    "doctype": canonical_dt,
                                    "matches": matches_data,
                                    "count": len(records),
                                },
                                "is_authenticated": True,
                                "provider_used": "crud_record_selection",
                            }
                        else:
                            spoken = f"Please specify the name or ID of the {canonical_dt} you would like to update."
                            return {
                                "status": "clarification_needed",
                                "intent": f"update_{canonical_dt.lower().replace(' ', '_')}",
                                "response_text": spoken,
                                "data": {"error": "MISSING_RECORD_IDENTIFIER"},
                                "is_authenticated": True,
                                "provider_used": "crud_guardrail",
                            }

                    # Look up existing record
                    search_tool_res = execute_tool(
                        "query_erp_resource",
                        {"doctype": canonical_dt, "filters": {"name": target_name}, "limit": 5},
                        authenticated_user,
                        session_id=session_id,
                    )
                    records = search_tool_res.get("records") or []
                    if not records:
                        alt_field = "supplier_name" if canonical_dt == "Supplier" else ("customer_name" if canonical_dt == "Customer" else "name")
                        search_tool_res = execute_tool(
                            "query_erp_resource",
                            {"doctype": canonical_dt, "filters": {alt_field: target_name}, "limit": 5},
                            authenticated_user,
                            session_id=session_id,
                        )
                        records = search_tool_res.get("records") or []

                    if not records:
                        return {
                            "status": "not_found",
                            "intent": f"update_{canonical_dt.lower().replace(' ', '_')}",
                            "response_text": f"Could not find {canonical_dt} matching '{target_name}' in ERPNext. Please verify the record identifier.",
                            "data": {"error": "RECORD_NOT_FOUND", "target_name": target_name},
                            "is_authenticated": True,
                            "provider_used": "crud_lookup",
                        }

                    if len(records) > 1:
                        matches_data = _build_record_matches_data(canonical_dt, records)
                        proposed_changes = extract_field_assignments(query_clean, canonical_dt)
                        session_ctx.set_active_draft({
                            "operation": "select",
                            "sub_operation": "update",
                            "doctype": canonical_dt,
                            "target_name": target_name,
                            "matches": matches_data,
                            "proposed_changes": proposed_changes,
                            "timestamp": time.time(),
                        })
                        return {
                            "status": "ambiguous_match",
                            "selection_required": True,
                            "selection_data": {
                                "doctype": canonical_dt,
                                "operation": "update",
                                "target_name": target_name,
                                "matches": matches_data,
                            },
                            "intent": f"update_{canonical_dt.lower().replace(' ', '_')}",
                            "response_text": f"Multiple {canonical_dt} records match '{target_name}'. Please select the intended record in the dialog or speak its name.",
                            "data": {
                                "selection_required": True,
                                "doctype": canonical_dt,
                                "matches": matches_data,
                                "count": len(records),
                            },
                            "is_authenticated": True,
                            "provider_used": "crud_disambiguation",
                        }

                    curr_record = records[0]
                    exact_name = curr_record.get("name")
                    proposed_changes = extract_field_assignments(query_clean, canonical_dt)
                    if not proposed_changes and c_pred:
                        d_json = getattr(c_pred, "data_json", "{}") or "{}"
                        parsed_d, is_trunc = safe_parse_crud_json(d_json)
                        if not is_trunc and parsed_d:
                            proposed_changes = parsed_d

                    if not proposed_changes:
                        doctype_fields = get_universal_doctype_fields(canonical_dt)
                        form_data = {
                            "doctype": canonical_dt,
                            "docname": exact_name,
                            "module": DOCTYPE_TO_MODULE.get(canonical_dt, "General"),
                            "operation": "update",
                            "current_values": curr_record,
                            "mandatory_fields": doctype_fields["mandatory_fields"],
                            "optional_fields": doctype_fields["optional_fields"],
                            "prefilled": curr_record,
                        }
                        session_ctx.set_active_draft({
                            "doctype": canonical_dt,
                            "docname": exact_name,
                            "operation": "update",
                            "current_values": curr_record,
                            "partial_payload": {},
                            "timestamp": time.time(),
                        })
                        spoken = f"Found {canonical_dt} '{exact_name}'. Please complete the update fields in the form."
                        return {
                            "status": "clarification_needed",
                            "intent": f"update_{canonical_dt.lower().replace(' ', '_')}",
                            "form_required": True,
                            "form_data": form_data,
                            "response_text": spoken,
                            "data": {
                                "form_required": True,
                                "form_data": form_data,
                                "current_record": curr_record,
                            },
                            "is_authenticated": True,
                            "provider_used": "crud_update_form",
                        }

                    changes = {
                        k: (curr_record.get(k), v)
                        for k, v in proposed_changes.items()
                    }
                    summary = f"Update {canonical_dt} '{exact_name}': " + "; ".join(f"{k} from '{curr_record.get(k)}' to '{v}'" for k, v in proposed_changes.items())
                    op = pending_operation_manager.create_pending_operation(
                        user_id=authenticated_user,
                        session_id=session_id or "default_session",
                        operation_type="update",
                        module=DOCTYPE_TO_MODULE.get(canonical_dt, "General"),
                        doctype=canonical_dt,
                        docname=exact_name,
                        payload=proposed_changes,
                        current_values=curr_record,
                        changes=changes,
                        summary=summary,
                    )
                    preview = op.to_preview_dict()
                    diff_lines = "\n".join(f"- **{k.replace('_', ' ').title()}**: '{curr_record.get(k)}' ➔ **'{v}'**" for k, v in proposed_changes.items())
                    spoken = (
                        f"I have prepared the update for {canonical_dt} '{exact_name}':\n\n"
                        f"{diff_lines}\n\n"
                        f"Would you like to apply these changes to ERPNext? Please choose **[ Yes, Confirm Operation ]** or **[ No, Cancel Operation ]**."
                    )
                    return {
                        "status": "confirmation_required",
                        "intent": f"update_{canonical_dt.lower().replace(' ', '_')}",
                        "tool": "update_erp_resource",
                        "confirmation_required": True,
                        "pending_operation": preview,
                        "response_text": spoken,
                        "data": {
                            "confirmation_required": True,
                            "pending_operation": preview,
                        },
                        "is_authenticated": True,
                        "provider_used": provider_used,
                    }

                # ==========================
                # DELETE
                # ==========================
                elif op_type == "delete":
                    target_name = extract_record_identifier(query_clean, canonical_dt)
                    if not target_name and c_pred:
                        cand_name = (getattr(c_pred, "target_docname", "") or "").strip()
                        if cand_name and cand_name.lower() not in ("supplier", "customer", "item", "the", "a", "record", "employee", "user", "department"):
                            target_name = cand_name

                    if not target_name:
                        search_tool_res = execute_tool(
                            "query_erp_resource",
                            {"doctype": canonical_dt, "filters": {}, "limit": 10},
                            authenticated_user,
                            session_id=session_id,
                        )
                        records = search_tool_res.get("records") or []
                        if records:
                            matches_data = _build_record_matches_data(canonical_dt, records)
                            session_ctx.set_active_draft({
                                "operation": "select",
                                "sub_operation": "delete",
                                "doctype": canonical_dt,
                                "target_name": "",
                                "matches": matches_data,
                                "timestamp": time.time(),
                            })
                            spoken = f"Which {canonical_dt} would you like to delete? Here are the accessible records. Please select one or speak its name or ID."
                            return {
                                "status": "ambiguous_match",
                                "selection_required": True,
                                "selection_data": {
                                    "doctype": canonical_dt,
                                    "operation": "delete",
                                    "target_name": "",
                                    "matches": matches_data,
                                },
                                "intent": f"delete_{canonical_dt.lower().replace(' ', '_')}",
                                "response_text": spoken,
                                "data": {
                                    "selection_required": True,
                                    "doctype": canonical_dt,
                                    "matches": matches_data,
                                    "count": len(records),
                                },
                                "is_authenticated": True,
                                "provider_used": "crud_record_selection",
                            }
                        else:
                            return {
                                "status": "clarification_needed",
                                "intent": f"delete_{canonical_dt.lower().replace(' ', '_')}",
                                "response_text": f"Please specify the name or ID of the {canonical_dt} you would like to delete.",
                                "data": {"error": "MISSING_RECORD_IDENTIFIER"},
                                "is_authenticated": True,
                                "provider_used": "crud_guardrail",
                            }

                    # Fetch record to inspect docstatus
                    search_tool_res = execute_tool(
                        "query_erp_resource",
                        {"doctype": canonical_dt, "filters": {"name": target_name}, "limit": 2},
                        authenticated_user,
                        session_id=session_id,
                    )
                    records = search_tool_res.get("records") or []
                    if not records:
                        alt_field = "supplier_name" if canonical_dt == "Supplier" else ("customer_name" if canonical_dt == "Customer" else "name")
                        search_tool_res = execute_tool(
                            "query_erp_resource",
                            {"doctype": canonical_dt, "filters": {alt_field: target_name}, "limit": 2},
                            authenticated_user,
                            session_id=session_id,
                        )
                        records = search_tool_res.get("records") or []

                    if not records:
                        return {
                            "status": "not_found",
                            "intent": f"delete_{canonical_dt.lower().replace(' ', '_')}",
                            "response_text": f"Could not find {canonical_dt} matching '{target_name}' in ERPNext.",
                            "data": {"error": "RECORD_NOT_FOUND", "target_name": target_name},
                            "is_authenticated": True,
                            "provider_used": "crud_lookup",
                        }

                    if len(records) > 1:
                        matches_data = _build_record_matches_data(canonical_dt, records)
                        proposed_changes = extract_field_assignments(query_clean, canonical_dt)
                        session_ctx.set_active_draft({
                            "operation": "select",
                            "sub_operation": "delete",
                            "doctype": canonical_dt,
                            "target_name": target_name,
                            "matches": matches_data,
                            "timestamp": time.time(),
                        })
                        return {
                            "status": "ambiguous_match",
                            "selection_required": True,
                            "selection_data": {
                                "doctype": canonical_dt,
                                "operation": "delete",
                                "target_name": target_name,
                                "matches": matches_data,
                            },
                            "intent": f"delete_{canonical_dt.lower().replace(' ', '_')}",
                            "response_text": f"Multiple {canonical_dt} records match '{target_name}'. Please select the intended record in the dialog or speak its name.",
                            "data": {
                                "selection_required": True,
                                "doctype": canonical_dt,
                                "matches": matches_data,
                                "count": len(records),
                            },
                            "is_authenticated": True,
                            "provider_used": "crud_disambiguation",
                        }

                    curr_record = records[0]
                    exact_name = curr_record.get("name")
                    docstatus = curr_record.get("docstatus", 0)
                    if docstatus == 1:
                        spoken = (
                            f"Cannot delete {canonical_dt} '{exact_name}' because it is a submitted document. "
                            f"In ERPNext, submitted documents cannot be deleted directly; they must be cancelled first if permitted by your workflow."
                        )
                        return {
                            "status": "error",
                            "intent": f"delete_{canonical_dt.lower().replace(' ', '_')}",
                            "response_text": spoken,
                            "data": {"error": "DOCUMENT_SUBMITTED", "docname": exact_name, "docstatus": docstatus},
                            "is_authenticated": True,
                            "provider_used": "document_lifecycle_guardrail",
                        }

                    consequences = f"Permanently removes {canonical_dt} '{exact_name}' from ERPNext. This action cannot be undone."
                    summary = f"Delete {canonical_dt} '{exact_name}'."
                    op = pending_operation_manager.create_pending_operation(
                        user_id=authenticated_user,
                        session_id=session_id or "default_session",
                        operation_type="delete",
                        module=DOCTYPE_TO_MODULE.get(canonical_dt, "General"),
                        doctype=canonical_dt,
                        docname=exact_name,
                        payload={},
                        current_values=curr_record,
                        consequences=consequences,
                        summary=summary,
                    )
                    preview = op.to_preview_dict()
                    spoken = (
                        f"⚠️ **Warning**: You have requested to permanently delete {canonical_dt} '{exact_name}'.\n\n"
                        f"- **DocType**: {canonical_dt}\n"
                        f"- **Record**: {exact_name}\n"
                        f"- **Consequences**: This will permanently remove the record from ERPNext. This action cannot be undone.\n\n"
                        f"Are you sure you want to proceed? Please choose **[ Yes, Confirm Operation ]** or **[ No, Cancel Operation ]**."
                    )
                    return {
                        "status": "confirmation_required",
                        "intent": f"delete_{canonical_dt.lower().replace(' ', '_')}",
                        "tool": "delete_erp_resource",
                        "confirmation_required": True,
                        "pending_operation": preview,
                        "response_text": spoken,
                        "data": {
                            "confirmation_required": True,
                            "pending_operation": preview,
                        },
                        "is_authenticated": True,
                        "provider_used": provider_used,
                    }

            # Resolve canonical DocType via metadata-driven discovery
            canonical_dt = resolve_canonical_doctype(query_clean)
            action = "query_resource" if canonical_dt else "general_conversation"
            parsed_filters: Dict[str, Any] = {}
            parsed_fields: List[str] = []
            parsed_order_by: str = ""
            parsed_limit: int = 10

            # If not resolved by metadata, engage DSPy dynamic planner
            if not canonical_dt:
                try:
                    def _run_dynamic_plan():
                        return self.dynamic_planner(
                            question=query_clean,
                            user_identity=f"{full_name} ({authenticated_user})",
                            permission_context=perm_summary,
                            conversation_history=history_summary,
                        )
                    plan_pred, provider_used = self.router.execute_with_fallback(_run_dynamic_plan)
                    action = (getattr(plan_pred, "action", "") or "general_conversation").lower().strip()
                    dt_pred = (getattr(plan_pred, "target_doctype", "") or "").strip()
                    if dt_pred and dt_pred.lower() not in ("none", "null", ""):
                        canonical_dt = resolve_canonical_doctype(dt_pred) or dt_pred

                    filt_str = getattr(plan_pred, "filters_json", "{}") or "{}"
                    try:
                        m_f = re.search(r"\{.*\}", filt_str, re.DOTALL)
                        if m_f:
                            parsed_filters = json.loads(m_f.group(0))
                        elif filt_str.startswith("["):
                            parsed_filters = json.loads(filt_str)
                    except Exception:
                        parsed_filters = {}

                    parsed_order_by = (getattr(plan_pred, "order_by", "") or "").strip()
                    try:
                        parsed_limit = int(getattr(plan_pred, "limit", "10") or "10")
                    except Exception:
                        parsed_limit = 10
                except Exception as plan_exc:
                    logger.warning("[ReasoningEngine] Dynamic query planner LLM unavailable: %s", plan_exc)
                    provider_used = "dynamic_metadata_router"

            # Handle destructive bulk operations
            if any(w in q_lower for w in ("delete all", "drop table", "drop database", "truncate", "destroy database")):
                spoken = "I cannot perform destructive bulk operations. Only specific, verified records may be deleted with explicit confirmation."
                return {
                    "intent": "unsupported_operation",
                    "response_text": spoken,
                    "data": {"error": "UNSUPPORTED_OPERATION"},
                    "is_authenticated": (authenticated_user != "Guest"),
                    "provider_used": "safety_guardrail",
                }

            # Handle unsupported operations honestly
            if action in ("unsupported_operation", "unsupported"):
                spoken = "I cannot perform unsupported operations. Only authorized ERPNext records can be queried, created, updated, or deleted with explicit confirmation."
                return {
                    "intent": "unsupported_operation",
                    "response_text": spoken,
                    "data": {"error": "UNSUPPORTED_OPERATION"},
                    "is_authenticated": (authenticated_user != "Guest"),
                    "provider_used": "safety_guardrail",
                }

            # If query cannot be resolved to any ERP DocType, route to general chat
            if not canonical_dt and action in ("general_conversation", "clarification"):
                try:
                    def _run_general_fallback():
                        return self.general_chat(
                            question=query_clean,
                            user_context=f"{full_name}, {roles_str}",
                            conversation_history=history_summary,
                        )
                    chat_res, provider_used = self.router.execute_with_fallback(_run_general_fallback)
                    answer = getattr(chat_res, "response", "") or ""
                except Exception as e:
                    logger.warning("General chat fallback unavailable: %s", e)
                    answer = ""
                    provider_used = "conversational_fallback"

                if not answer or len(answer.strip()) < 5:
                    answer = "I am Orbis, your ERP assistant. Could you please specify which ERPNext records or documents you would like to view?"
                    provider_used = "clarification_guardrail"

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

            # Default canonical DocType fallback if still None
            if not canonical_dt:
                canonical_dt = "Item"

            # ==================================================================
            # BRANCH 4: Dynamic Security & Universal Frappe RBAC Verification
            # ==================================================================
            # Enforce universal RBAC for the target DocType (leveraging specialized checkers where mocked/available)
            if canonical_dt == "Department":
                perm = check_user_department_permission(authenticated_user, session_id=session_id)
            elif canonical_dt == "Bin":
                perm = check_user_stock_permission(authenticated_user, session_id=session_id)
            elif canonical_dt == "User":
                perm = check_user_users_permission(authenticated_user, session_id=session_id)
            elif canonical_dt in ("Purchase Order", "Supplier"):
                perm = check_user_purchase_permission(authenticated_user, session_id=session_id)
            elif canonical_dt in ("Sales Order", "Customer"):
                perm = check_user_sales_permission(authenticated_user, session_id=session_id)
            else:
                perm = check_user_doctype_permission(authenticated_user, canonical_dt, session_id=session_id)

            if not perm.allowed:
                return _deny_permission(canonical_dt, perm.reason)

            # ==================================================================
            # BRANCH 5: Dynamic Tool Dispatch & Execution
            # ==================================================================
            # Parameter extraction helpers
            def _extract_item_code(q: str) -> Optional[str]:
                stop_words = {
                    'sale', 'purchase', 'inventory', 'stock', 'warehouse', 'items', 'item',
                    'units', 'unit', 'balance', 'level', 'status', 'all', 'orders', 'levels',
                    'available', 'store', 'current', 'records', 'check', 'show', 'list', 'much',
                    'many', 'where', 'stored'
                }
                m1 = re.search(r'(?:for|of)\s+([a-zA-Z0-9\s\-]+?)(?:\s+in\s+stock|\s+do\s+we|\s+stored|\?|\.|$)', q, re.IGNORECASE)
                if m1:
                    it = m1.group(1).strip()
                    it = re.sub(r'^(?:the|our|an|a)\s+', '', it, flags=re.IGNORECASE).strip()
                    if it and it.lower() not in stop_words:
                        return it
                m2 = re.search(r'(?:stock|quantity|balance|level)\s+(?:of|for|on)\s+([a-zA-Z0-9\s\-]+?)(?:\s+in\s+stock|\?|\.|$)', q, re.IGNORECASE)
                if m2:
                    it = m2.group(1).strip()
                    it = re.sub(r'^(?:the|our|an|a)\s+', '', it, flags=re.IGNORECASE).strip()
                    if it and it.lower() not in stop_words:
                        return it
                cleaned = re.sub(
                    r'(?i)\b(how\s+much|how\s+many\s+items?|how\s+many\s+units?|how\s+many|do\s+we\s+have|in\s+stock|check\s+stock\s+balance|check\s+stock|stock\s+balance|stock\s+level|what\s+is\s+the|what\s+is|available|currently|units?|items?|orbis|check|balance|level|inventory|store|warehouse|status|levels|where\s+is|where\s+are|stored\s+in|stored\s+at|stored)\b',
                    ' ',
                    q,
                )
                cleaned = re.sub(r'[^\w\s\-]', ' ', cleaned).strip()
                words = [w for w in cleaned.split() if w.lower() not in stop_words and w.lower() not in ('for', 'of', 'in', 'the', 'a', 'an', 'at', 'on', 'to', 'we', 'have', 'do', 'is', 'are')]
                return ' '.join(words) if words else None

            def _extract_customer_name(q: str) -> Optional[str]:
                m = re.search(r'(?:find|search(?:\s+for)?|lookup|check|show)?\s*customer\s+(?:named\s+|account\s+)?([a-zA-Z0-9\s\-]+?)(?:\s+in\s+orbis|\s+in\s+erp|\?|\.|$)', q, re.IGNORECASE)
                if m:
                    name = m.group(1).strip()
                    name = re.sub(r'^(?:the|an|a)\s+', '', name, flags=re.IGNORECASE).strip()
                    if name and name.lower() not in ('account', 'accounts', 'list', 'details', 'orders', 'all', 'any', 'my'):
                        return name
                return None

            def _extract_role(q: str) -> Optional[str]:
                role_patterns = [
                    (r"\b(system\s+manager)\b", "System Manager"),
                    (r"\b(stock\s+manager)\b", "Stock Manager"),
                    (r"\b(storekeeper)\b", "Storekeeper"),
                    (r"\b(stock\s+user)\b", "Stock User"),
                    (r"\b(purchase\s+manager)\b", "Purchase Manager"),
                    (r"\b(purchase\s+officer)\b", "Purchase Officer"),
                    (r"\b(purchase\s+user)\b", "Purchase User"),
                    (r"\b(sales\s+manager)\b", "Sales Manager"),
                    (r"\b(sales\s+officer)\b", "Sales Officer"),
                    (r"\b(sales\s+user)\b", "Sales User"),
                    (r"\b(hr\s+manager|human\s+resources\s+manager)\b", "HR Manager"),
                    (r"\b(hr\s+user)\b", "HR User"),
                    (r"\b(accounts\s+manager)\b", "Accounts Manager"),
                    (r"\b(finance\s+officer)\b", "Finance Officer"),
                    (r"\b(manufacturing\s+manager)\b", "Manufacturing Manager"),
                    (r"\b(production\s+manager)\b", "Production Manager"),
                    (r"\b(quality\s+manager)\b", "Quality Manager"),
                    (r"\b(floor\s+worker)\b", "Floor Worker"),
                    (r"\b(administrator|admin)\b", "Administrator"),
                ]
                for pattern, role_name in role_patterns:
                    if re.search(pattern, q, re.IGNORECASE):
                        return role_name
                return None

            def _extract_department(q: str) -> Optional[str]:
                dept_patterns = [
                    (r"\b(human\s+resources|hr)\b", "Human Resources"),
                    (r"\b(manufacturing|production)\b", "Production"),
                    (r"\b(sales)\b", "Sales"),
                    (r"\b(purchase|purchasing|procurement)\b", "Purchase"),
                    (r"\b(inventory|stock|warehouse)\b", "Inventory / Stock"),
                    (r"\b(accounts|finance)\b", "Accounts"),
                    (r"\b(quality\s+control|quality\s+management|qa|qc)\b", "Quality Control"),
                    (r"\b(operations)\b", "Operations"),
                    (r"\b(delivery|logistics)\b", "Delivery / Logistics"),
                    (r"\b(dispatch)\b", "Dispatch"),
                    (r"\b(customer\s+service)\b", "Customer Service"),
                ]
                for pattern, dept_name in dept_patterns:
                    if re.search(pattern, q, re.IGNORECASE):
                        return dept_name
                return None

            def _extract_supplier_group(q: str) -> Optional[str]:
                group_patterns = [
                    (r"\b(raw\s+materials?)\b", "Raw Material"),
                    (r"\b(electrical)\b", "Electrical"),
                    (r"\b(mechanical)\b", "Mechanical"),
                    (r"\b(components?)\b", "Components"),
                    (r"\b(automotive\s+components?)\b", "Automotive Component Suppliers"),
                    (r"\b(local)\b", "Local"),
                ]
                for pattern, group_name in group_patterns:
                    if re.search(pattern, q, re.IGNORECASE):
                        return group_name
                return None

            def _extract_warehouse(q: str) -> Optional[str]:
                wh_patterns = [
                    (r"\b(finished\s+goods)\b", "Finished Goods - OCM"),
                    (r"\b(raw\s+materials?|raw\s+material\s+warehouse)\b", "Raw Material Warehouse - OCM"),
                    (r"\b(components?|components?\s+warehouse)\b", "Components Warehouse - OCM"),
                    (r"\b(work\s+in\s+progress|wip)\b", "Work In Progress - OCM"),
                    (r"\b(stores)\b", "Stores - OCM"),
                ]
                for pattern, wh_name in wh_patterns:
                    if re.search(pattern, q, re.IGNORECASE):
                        return wh_name
                return None

            tool_name = None
            tool_args: Dict[str, Any] = {}
            predicted_intent = f"list_{canonical_dt.lower().replace(' ', '_')}s"

            # Check status keywords in query
            status_extracted = None
            for kw, st in [
                ("pending", "Draft"), ("draft", "Draft"), ("unpaid", "Unpaid"),
                ("paid", "Paid"), ("submitted", "Submitted"), ("completed", "Completed"),
                ("open", "Draft"), ("cancelled", "Cancelled"), ("overdue", "Overdue"),
            ]:
                if kw in q_lower:
                    status_extracted = st
                    break

            # Route 1: Stock balance queries
            if canonical_dt == "Bin":
                predicted_intent = "check_stock"
                tool_name = "get_stock_balance"
                tool_args = {}
                extracted_item = _extract_item_code(query_clean)
                if extracted_item:
                    tool_args["item_code"] = extracted_item
                wh = _extract_warehouse(query_clean)
                if wh:
                    tool_args["warehouse"] = wh

            # Route 2: Standalone Department queries
            elif canonical_dt == "Department":
                predicted_intent = "list_departments"
                tool_name = "list_departments"
                tool_args = {}

            # Route 3: User queries
            elif canonical_dt == "User":
                predicted_intent = "list_users"
                tool_name = "list_users"
                tool_args = {}
                role_ext = _extract_role(query_clean)
                if role_ext:
                    tool_args["role"] = role_ext
                dept_ext = _extract_department(query_clean)
                if dept_ext:
                    tool_args["department"] = dept_ext

            # Route 4: Employee queries
            elif canonical_dt == "Employee":
                predicted_intent = "list_employees"
                tool_name = "list_employees"
                tool_args = {}
                dept_ext = _extract_department(query_clean)
                if dept_ext:
                    tool_args["department"] = dept_ext

            # Route 5: Standalone Supplier queries
            elif canonical_dt == "Supplier" and not any(w in q_lower for w in ("invoice", "bill", "order", "receipt")):
                predicted_intent = "list_suppliers"
                tool_name = "list_suppliers"
                tool_args = {}
                grp = _extract_supplier_group(query_clean)
                if grp:
                    tool_args["supplier_group"] = grp

            # Route 6: Standalone Customer queries
            elif canonical_dt == "Customer" and not any(w in q_lower for w in ("invoice", "order", "delivery", "quote")):
                predicted_intent = "list_customers"
                tool_name = "list_customers"
                tool_args = {}
                c_name = _extract_customer_name(query_clean)
                if c_name:
                    tool_args["customer_name"] = c_name
                    tool_args["search"] = c_name

            # Route 7: Universal Dynamic Resource Query for all DocTypes
            # (Purchase Invoice, Sales Invoice, Delivery Note, Purchase Receipt, Sales Order, Purchase Order, Quotation, Work Order, etc.)
            else:
                tool_name = "query_erp_resource"
                dyn_filters: Dict[str, Any] = dict(parsed_filters) if isinstance(parsed_filters, dict) else {}
                if status_extracted and "status" not in dyn_filters:
                    dyn_filters["status"] = status_extracted

                # Map intent name for compatibility
                if canonical_dt == "Purchase Invoice":
                    predicted_intent = "get_purchase_invoices"
                elif canonical_dt == "Sales Invoice":
                    predicted_intent = "list_sales_invoices"
                elif canonical_dt == "Purchase Order":
                    predicted_intent = "get_pending_purchase_orders" if any(w in q_lower for w in ("pending", "open")) else "list_purchase_orders"
                elif canonical_dt == "Sales Order":
                    predicted_intent = "list_sales_orders"
                elif canonical_dt == "Quotation":
                    predicted_intent = "list_quotations"
                elif canonical_dt == "Work Order":
                    predicted_intent = "list_work_orders"
                elif canonical_dt == "Job Card":
                    predicted_intent = "list_job_cards"
                elif canonical_dt == "BOM":
                    predicted_intent = "list_boms"
                elif canonical_dt == "Quality Inspection":
                    predicted_intent = "list_quality_inspections"
                elif canonical_dt == "Payment Entry":
                    predicted_intent = "get_payment_entries"

                tool_args = {
                    "doctype": canonical_dt,
                    "filters": dyn_filters if dyn_filters else None,
                    "fields": parsed_fields if parsed_fields else None,
                    "order_by": parsed_order_by if parsed_order_by else None,
                    "limit": parsed_limit or 10,
                }

            # 5c. Execute Live Tool
            tool_result = execute_tool(tool_name, tool_args, authenticated_user, session_id=session_id)

            if not tool_result.get("success"):
                err_msg = tool_result.get("message", "Could not complete operation.")
                return {
                    "status": "error",
                    "intent": predicted_intent,
                    "tool": tool_name,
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
                    tot = float(tool_result.get("total_quantity", 0.0))
                    itm = tool_result.get("item_name") or tool_args.get("item_code") or "the requested item"
                    uom = tool_result.get("stock_uom", "Units")
                    breakdown = tool_result.get("warehouse_breakdown", {})
                    if breakdown:
                        bd_str = ", ".join([f"{wh}: {qty:,.0f} {uom}" for wh, qty in breakdown.items() if qty > 0] or [f"{wh}: {qty:,.0f} {uom}" for wh, qty in breakdown.items()])
                        answer = f"We currently have {tot:,.0f} {uom} of {itm} in stock. Warehouse breakdown: {bd_str}."
                    else:
                        answer = f"We currently have {tot:,.0f} {uom} of {itm} in stock across active warehouses."
                elif tool_name == "list_purchase_orders":
                    cnt = tool_result.get("count", 0)
                    tot = float(tool_result.get("total_value", 0.0))
                    st = tool_result.get("status_filter")
                    sup = tool_result.get("supplier_filter")
                    po = tool_result.get("po_id_filter")
                    if po:
                        r = records[0] if records else {}
                        answer = f"Purchase order {po} for {r.get('supplier', 'Vendor')}: grand total of {r.get('currency', 'PKR')} {float(r.get('grand_total', 0.0)):,.2f}, status: {r.get('status')}."
                    elif st:
                        answer = f"There are currently {cnt} purchase orders with status '{st}', totaling PKR {tot:,.2f}."
                    elif sup:
                        answer = f"Found {cnt} purchase orders for supplier '{sup}', totaling PKR {tot:,.2f}."
                    else:
                        answer = f"Retrieved {cnt} purchase orders totaling PKR {tot:,.2f}."
                elif tool_name == "get_pending_purchase_orders":
                    cnt = tool_result.get("count", 0)
                    tot = tool_result.get("total_pending_amount", 0.0)
                    answer = f"There are currently {cnt} pending purchase orders awaiting receipt or billing, with a total pending amount of PKR {tot:,.2f}."
                elif tool_name == "list_suppliers":
                    cnt = tool_result.get("count", 0)
                    group = tool_result.get("supplier_group")
                    if group:
                        names = [r.get("supplier_name") or r.get("name") for r in records[:6]]
                        answer = f"Found {cnt} supplier{'s' if cnt != 1 else ''} in the '{group}' category: {', '.join(names)}."
                    else:
                        names = [f"{r.get('supplier_name') or r.get('name')} ({r.get('supplier_group', 'General')})" for r in records[:6]]
                        answer = f"Orbis ERP has {cnt} registered active suppliers: {', '.join(names)}."
                elif tool_name == "list_users":
                    cnt = tool_result.get("count", 0)
                    role_f = tool_result.get("role_filter")
                    dept_f = tool_result.get("department_filter")
                    if role_f:
                        names = [f"{r.get('full_name') or r.get('name')} ({r.get('email')})" for r in records[:6]]
                        answer = f"Found {cnt} user{'s' if cnt != 1 else ''} with the '{role_f}' role: {', '.join(names)}."
                    elif dept_f:
                        names = [f"{r.get('full_name') or r.get('name')} ({r.get('email')})" for r in records[:6]]
                        answer = f"Found {cnt} user{'s' if cnt != 1 else ''} in the {dept_f} department: {', '.join(names)}."
                    else:
                        names = [f"{r.get('full_name') or r.get('name')} ({', '.join(r.get('roles', [])[:2]) or 'User'})" for r in records[:6]]
                        answer = f"Orbis ERP has {cnt} registered users: {'; '.join(names)}."
                elif tool_name == "list_departments":
                    cnt = tool_result.get("count", 0)
                    names = [r.get("department_name") or r.get("name") for r in records if r.get("department_name") or r.get("name")]
                    answer = f"Orbis ERP currently has {cnt} active departments: {', '.join(names)}."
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
                    dept = tool_result.get("department")
                    if dept:
                        names = [f"{r.get('employee_name')} ({r.get('designation', 'Staff')})" for r in records[:6]]
                        answer = f"Found {cnt} employee{'s' if cnt != 1 else ''} in {dept}: {', '.join(names)}."
                    else:
                        names = [f"{r.get('employee_name')} ({r.get('department', 'General')})" for r in records[:6]]
                        answer = f"The employee directory contains {cnt} staff members: {', '.join(names)}."
                elif tool_name == "get_attendance_records":
                    pr = tool_result.get("present_count", 0)
                    ab = tool_result.get("absent_count", 0)
                    answer = f"Attendance status: {pr} employees present, {ab} employees absent across recorded logs."
                elif tool_name == "query_erp_resource":
                    cnt = tool_result.get("count", 0)
                    dt_label = tool_result.get("doctype", "record")
                    if cnt == 0:
                        answer = f"No matching {dt_label} records were found in Orbis ERP."
                    else:
                        samples = [str(r.get("name") or r.get("item_name") or r.get("supplier") or r.get("customer") or "") for r in records[:4]]
                        samples = [s for s in samples if s]
                        sample_str = f" ({', '.join(samples)})" if samples else ""
                        answer = f"Found {cnt} {dt_label} record{'s' if cnt != 1 else ''} in Orbis ERP{sample_str}."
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
