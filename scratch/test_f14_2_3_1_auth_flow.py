import os
import sys

sys.path.insert(0, os.path.abspath("ai-backend"))

from fastapi.testclient import TestClient
from app.main import app
from app.ai.conversation_manager import conversation_manager

client = TestClient(app)

def test_unauthorized_rejections():
    # 1. No session_id and no cookie
    res = client.post("/api/voice/text-query", json={"query": "first name is Ayesha"})
    print("No session response:", res.status_code, res.json())
    assert res.status_code == 401, f"Expected 401, got {res.status_code}"
    assert "Please sign in" in res.json()["detail"]

    # 2. Invalid session_id
    res = client.post("/api/voice/text-query", json={"query": "first name is Ayesha", "session_id": "invalid_session_12345"})
    print("Invalid session response:", res.status_code, res.json())
    assert res.status_code == 401, f"Expected 401, got {res.status_code}"
    assert "session is invalid" in res.json()["detail"]

def test_active_draft_field_entry():
    real_sid = "d8889a21c6b9a42712c160d706371b52d209e4da23f386b89adb52be"
    user = "Administrator"
    
    # Simulate an active Employee create draft where first_name is the target field
    session_ctx = conversation_manager.get_or_create_session(real_sid, user)
    session_ctx.set_active_draft({
        "doctype": "Employee",
        "operation": "create",
        "mode": "field_entry",
        "target_field": "first_name",
        "target_label": "First Name",
        "partial_payload": {},
    })

    # User speaks: "first name is Ayesha"
    res = client.post("/api/voice/text-query", json={
        "query": "first name is Ayesha",
        "session_id": real_sid
    })
    print("Active draft field entry response status:", res.status_code)
    data = res.json()
    print("Active draft field entry response data:", {
        "status": data.get("status"),
        "intent": data.get("intent"),
        "form_required": data.get("form_required"),
        "response_text": data.get("response_text"),
        "prefilled": data.get("form_data", {}).get("prefilled") if data.get("form_data") else None,
        "target_field_next": session_ctx.get_active_draft().get("target_field") if session_ctx.get_active_draft() else None
    })

    assert res.status_code == 200, f"Expected 200, got {res.status_code}"
    assert data.get("form_required") is True
    assert data.get("form_data", {}).get("prefilled", {}).get("first_name") == "Ayesha"
    assert "Ayesha" in data.get("response_text", "")
    assert "Gender" in data.get("response_text", "")

if __name__ == "__main__":
    test_unauthorized_rejections()
    test_active_draft_field_entry()
    print("All auth and active draft tests passed successfully!")
