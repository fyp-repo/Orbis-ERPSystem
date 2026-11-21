"""Build user-reviewable reports for every Orbis ERP operation."""

from datetime import datetime, timezone
from typing import Any, Dict, Optional
from uuid import uuid4


def build_task_report(
    *,
    user_id: str,
    query: str,
    execution: Dict[str, Any],
    timestamp: Optional[datetime] = None,
) -> Dict[str, Any]:
    """Return a structured, JSON-safe report without credentials or audio."""
    data = execution.get("data")
    if not isinstance(data, dict):
        data = {"result": data} if data is not None else {}

    is_error = execution.get("status") in {"error", "permission_denied", "failed"}
    if data.get("success") is False:
        is_error = True
    execution_status = execution.get("status")
    if execution_status == "awaiting_confirmation":
        status = "awaiting_confirmation"
    elif execution_status == "cancelled":
        status = "cancelled"
    else:
        status = "failed" if is_error else "completed"

    return {
        "report_id": str(uuid4()),
        "timestamp": (timestamp or datetime.now(timezone.utc)).isoformat(),
        "status": status,
        "user": user_id,
        "requested_operation": query.strip(),
        "operation": execution.get("tool") or execution.get("intent") or "general_conversation",
        "summary": execution.get("response_text") or data.get("message") or "Operation completed.",
        "error": data.get("message") if is_error else None,
        "relevant_records": data.get("records") or data.get("record") or [],
        "result": data,
    }
