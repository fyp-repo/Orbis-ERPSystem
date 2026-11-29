import requests
import json
import sys

BASE_AI_URL = "http://localhost:8000"
BASE_FRAPPE_URL = "http://localhost:8085"

def login_frappe():
    session = requests.Session()
    login_url = f"{BASE_FRAPPE_URL}/api/method/login"
    r = session.post(login_url, json={"usr": "Administrator", "pwd": "admin"}, timeout=10)
    if r.status_code != 200:
        print(f"Failed to log in to Frappe: {r.status_code} {r.text}")
        sys.exit(1)
    sid = session.cookies.get("sid")
    print(f"[OK] Logged in to Frappe as Administrator. SID: {sid}")
    return session, sid

def run_tests():
    session, sid = login_frappe()
    headers = {"Content-Type": "application/json"}
    cookies = {"sid": sid}

    # ---------------------------------------------------------
    # TEST 1: READ query when no active draft
    # ---------------------------------------------------------
    print("\n--- TEST 1: READ Query (No Draft Active) ---")
    r_read = requests.post(
        f"{BASE_AI_URL}/api/voice/text-query",
        json={"query": "Check stock balance for Windshield Glass", "session_id": sid, "user": "Administrator"},
        cookies=cookies,
        timeout=45,
    )
    print(f"Status Code: {r_read.status_code}")
    res_read = r_read.json()
    assert r_read.status_code == 200, f"Expected 200, got {r_read.status_code}: {res_read}"
    assert not res_read.get("form_required"), "form_required should be False for stock check"
    assert not res_read.get("confirmation_required"), "confirmation_required should be False for stock check"
    print(f"[PASS] READ query succeeded: {res_read.get('response_text')[:60]}...")

    # ---------------------------------------------------------
    # TEST 2: Cancel Flow Without Mutation
    # ---------------------------------------------------------
    print("\n--- TEST 2: Spoken Cancel Discards Draft ---")
    r_init = requests.post(
        f"{BASE_AI_URL}/api/voice/text-query",
        json={"query": "Create a new customer", "session_id": sid, "user": "Administrator"},
        cookies=cookies,
        timeout=45,
    )
    assert r_init.status_code == 200
    res_init = r_init.json()
    assert res_init.get("form_required"), "form_required should be True"
    print(f"Draft initiated: {res_init.get('response_text')}")

    r_cancel = requests.post(
        f"{BASE_AI_URL}/api/voice/text-query",
        json={"query": "Cancel", "session_id": sid, "user": "Administrator"},
        cookies=cookies,
        timeout=45,
    )
    assert r_cancel.status_code == 200
    res_cancel = r_cancel.json()
    print(f"Cancel response intent: {res_cancel.get('intent')}, data status: {res_cancel.get('data', {}).get('status')}")
    assert res_cancel.get("intent") == "cancel_draft"
    assert res_cancel.get("data", {}).get("status") == "cancelled"
    assert not res_cancel.get("form_required")
    print(f"[PASS] Spoken Cancel cleanly discarded draft: {res_cancel.get('response_text')}")

    # ---------------------------------------------------------
    # TEST 3: Sequential Voice-Guided CREATE Flow (Employee)
    # ---------------------------------------------------------
    print("\n--- TEST 3: Sequential Voice-Guided CREATE Employee ---")
    # Turn 1: Initiate CREATE
    t1 = requests.post(
        f"{BASE_AI_URL}/api/voice/text-query",
        json={"query": "Create a new employee", "session_id": sid, "user": "Administrator"},
        cookies=cookies,
        timeout=45,
    ).json()
    assert t1.get("form_required"), "Expected form_required=True"
    print(f"Turn 1 response: {t1.get('response_text')}")
    assert "First Name" in t1.get("response_text", "")

    # Turn 2: User says "The first name is Ayesha"
    # Verify NO 403 Forbidden even with stale or simulated token
    t2 = requests.post(
        f"{BASE_AI_URL}/api/voice/text-query",
        json={
            "query": "The first name is Ayesha",
            "session_id": sid,
            "user": "Administrator",
            "biometric_token": "stale_or_dummy_grant"
        },
        cookies=cookies,
        timeout=45,
    )
    assert t2.status_code == 200, f"403 Forbidden regression! Got: {t2.status_code}"
    res_t2 = t2.json()
    print(f"Turn 2 response: {res_t2.get('response_text')}")
    assert res_t2.get("form_required")
    # Must NOT search ERP records for Ayesha
    assert res_t2.get("intent") != "search_erp_resource"
    assert "Gender" in res_t2.get("response_text", "")

    # Turn 3: User says "Female"
    t3 = requests.post(
        f"{BASE_AI_URL}/api/voice/text-query",
        json={"query": "Female", "session_id": sid, "user": "Administrator"},
        cookies=cookies,
        timeout=45,
    ).json()
    print(f"Turn 3 response: {t3.get('response_text')}")
    assert "Date of Birth" in t3.get("response_text", "")

    # Turn 4: User says "1994-06-15"
    t4 = requests.post(
        f"{BASE_AI_URL}/api/voice/text-query",
        json={"query": "1994-06-15", "session_id": sid, "user": "Administrator"},
        cookies=cookies,
        timeout=45,
    ).json()
    print(f"Turn 4 response: {t4.get('response_text')}")
    assert "Date of Joining" in t4.get("response_text", "")

    # Turn 5: User says "2023-02-01"
    t5 = requests.post(
        f"{BASE_AI_URL}/api/voice/text-query",
        json={"query": "2023-02-01", "session_id": sid, "user": "Administrator"},
        cookies=cookies,
        timeout=45,
    ).json()
    print(f"Turn 5 response: {t5.get('response_text')}")
    assert "Company" in t5.get("response_text", "")

    # Turn 6: User says "Orbis Car Manufacturing" -> All required fields complete!
    t6 = requests.post(
        f"{BASE_AI_URL}/api/voice/text-query",
        json={"query": "Orbis Car Manufacturing", "session_id": sid, "user": "Administrator"},
        cookies=cookies,
        timeout=45,
    ).json()
    print(f"Turn 6 response: {t6.get('response_text')}")
    assert "change anything" in t6.get("response_text", "").lower()

    # Turn 7: User says "No"
    t7 = requests.post(
        f"{BASE_AI_URL}/api/voice/text-query",
        json={"query": "No", "session_id": sid, "user": "Administrator"},
        cookies=cookies,
        timeout=45,
    ).json()
    print(f"Turn 7 response: {t7.get('response_text')}")
    assert "continue" in t7.get("response_text", "").lower()

    # Turn 8: User says "Continue" -> Stage 2 Confirmation!
    t8 = requests.post(
        f"{BASE_AI_URL}/api/voice/text-query",
        json={"query": "Continue", "session_id": sid, "user": "Administrator"},
        cookies=cookies,
        timeout=45,
    ).json()
    print(f"Turn 8 response: {t8.get('response_text')}")
    assert t8.get("confirmation_required"), "Expected confirmation_required=True"
    pop = t8.get("pending_operation")
    assert pop is not None, "Expected pending_operation in response"
    assert pop.get("proposed_data", {}).get("first_name") == "Ayesha"
    assert pop.get("proposed_data", {}).get("gender") == "Female"
    confirm_token = pop.get("confirmation_token")
    op_id = pop.get("operation_id")
    print(f"[PASS] Stage 2 Confirmation reached. Op ID: {op_id}")

    # Confirm operation to execute in ERPNext by speaking "Yes" / clicking Confirm
    r_conf = requests.post(
        f"{BASE_AI_URL}/api/voice/text-query",
        json={
            "query": "Yes",
            "session_id": sid,
            "user": "Administrator",
        },
        cookies=cookies,
        timeout=45,
    ).json()
    print(f"Execution response: {r_conf}")
    assert r_conf.get("status") == "success", f"Execution failed: {r_conf}"
    created_rec = r_conf.get("data", {}).get("name")
    print(f"[PASS] Employee created in ERPNext: {created_rec}")

    # Clean up created employee in ERPNext
    if created_rec:
        del_r = session.delete(f"{BASE_FRAPPE_URL}/api/resource/Employee/{created_rec}", timeout=45)
        print(f"Cleaned up test employee {created_rec}: {del_r.status_code}")

    # ---------------------------------------------------------
    # TEST 4: Spoken Correction Flow (Supplier)
    # ---------------------------------------------------------
    print("\n--- TEST 4: Spoken Correction Flow (Supplier) ---")
    s1 = requests.post(
        f"{BASE_AI_URL}/api/voice/text-query",
        json={"query": "Create a new supplier", "session_id": sid, "user": "Administrator"},
        cookies=cookies,
        timeout=45,
    ).json()
    print(f"S1 response: {s1.get('response_text')}")
    assert "Supplier Name" in s1.get("response_text", "")

    # User provides initial name "Initial Parts"
    s1_b = requests.post(
        f"{BASE_AI_URL}/api/voice/text-query",
        json={"query": "Initial Parts", "session_id": sid, "user": "Administrator"},
        cookies=cookies,
        timeout=45,
    ).json()
    print(f"S1_b response: {s1_b.get('response_text')}")
    assert "change anything" in s1_b.get("response_text", "").lower()

    # User says "Yes"
    s2 = requests.post(
        f"{BASE_AI_URL}/api/voice/text-query",
        json={"query": "Yes", "session_id": sid, "user": "Administrator"},
        cookies=cookies,
        timeout=45,
    ).json()
    print(f"S2 response: {s2.get('response_text')}")
    assert "Which field" in s2.get("response_text", "")

    # User says "Supplier Name"
    s3 = requests.post(
        f"{BASE_AI_URL}/api/voice/text-query",
        json={"query": "Supplier Name", "session_id": sid, "user": "Administrator"},
        cookies=cookies,
        timeout=45,
    ).json()
    print(f"S3 response: {s3.get('response_text')}")
    assert "new value for Supplier Name" in s3.get("response_text", "")

    # User provides new value: "F1423 Corrected Supplier"
    s4 = requests.post(
        f"{BASE_AI_URL}/api/voice/text-query",
        json={"query": "F1423 Corrected Supplier", "session_id": sid, "user": "Administrator"},
        cookies=cookies,
        timeout=45,
    ).json()
    print(f"S4 response: {s4.get('response_text')}")
    assert "Updated Supplier Name to F1423 Corrected Supplier" in s4.get("response_text", "")

    # User says "No"
    s5 = requests.post(
        f"{BASE_AI_URL}/api/voice/text-query",
        json={"query": "No", "session_id": sid, "user": "Administrator"},
        cookies=cookies,
        timeout=45,
    ).json()
    print(f"S5 response: {s5.get('response_text')}")
    assert "continue" in s5.get("response_text", "").lower()

    # User says "Continue" -> Confirmation with corrected name!
    s6 = requests.post(
        f"{BASE_AI_URL}/api/voice/text-query",
        json={"query": "Continue", "session_id": sid, "user": "Administrator"},
        cookies=cookies,
        timeout=45,
    ).json()
    print(f"S6 response: {s6.get('response_text')}")
    assert s6.get("confirmation_required")
    prop = s6["pending_operation"]["proposed_data"]
    assert prop.get("supplier_name") == "F1423 Corrected Supplier", f"Expected corrected name, got: {prop}"
    print(f"[PASS] Spoken correction successfully updated draft to: {prop.get('supplier_name')}")

    # Confirm operation to execute in ERPNext by speaking "Yes" / clicking Confirm
    s_conf = requests.post(
        f"{BASE_AI_URL}/api/voice/text-query",
        json={
            "query": "Yes",
            "session_id": sid,
            "user": "Administrator",
        },
        cookies=cookies,
        timeout=45,
    ).json()
    print(f"Supplier execution response: {s_conf}")
    assert s_conf.get("status") == "success"
    created_supp = s_conf.get("data", {}).get("name")
    print(f"[PASS] Supplier created in ERPNext: {created_supp}")

    # Clean up created supplier
    if created_supp:
        del_s = session.delete(f"{BASE_FRAPPE_URL}/api/resource/Supplier/{created_supp}", timeout=45)
        print(f"Cleaned up test supplier {created_supp}: {del_s.status_code}")

    # ---------------------------------------------------------
    # TEST 5: Spoken UPDATE on Existing Record
    # ---------------------------------------------------------
    print("\n--- TEST 5: Spoken UPDATE on Existing Supplier ---")
    # First create a supplier directly
    c_res = session.post(
        f"{BASE_FRAPPE_URL}/api/resource/Supplier",
        json={"supplier_name": "F1423 Updatable Vendor", "supplier_group": "Local"},
        timeout=45,
    )
    assert c_res.status_code == 200, f"Setup failed: {c_res.text}"
    vendor_name = c_res.json()["data"]["name"]
    print(f"Created temporary supplier for UPDATE test: {vendor_name}")

    try:
        u1 = requests.post(
            f"{BASE_AI_URL}/api/voice/text-query",
            json={"query": f"Update supplier {vendor_name} country to Pakistan", "session_id": sid, "user": "Administrator"},
            cookies=cookies,
            timeout=45,
        ).json()
        print(f"U1 response: {u1.get('response_text')}")
        assert u1.get("confirmation_required"), "Expected confirmation_required=True for UPDATE"
        u_pop = u1.get("pending_operation")
        assert u_pop.get("proposed_data", {}).get("country") == "Pakistan"

        # Confirm UPDATE by speaking "Yes"
        u_conf = requests.post(
            f"{BASE_AI_URL}/api/voice/text-query",
            json={
                "query": "Yes",
                "session_id": sid,
                "user": "Administrator",
            },
            cookies=cookies,
            timeout=45,
        ).json()
        print(f"Update execution response: {u_conf}")
        assert u_conf.get("status") == "success"

        # Verify record in ERPNext has country=Pakistan
        v_check = session.get(f"{BASE_FRAPPE_URL}/api/resource/Supplier/{vendor_name}", timeout=45).json()
        assert v_check["data"]["country"] == "Pakistan"
        print(f"[PASS] UPDATE successfully mutated ERPNext record: country={v_check['data']['country']}")
    finally:
        session.delete(f"{BASE_FRAPPE_URL}/api/resource/Supplier/{vendor_name}", timeout=45)
        print(f"Cleaned up update test supplier: {vendor_name}")

    print("\n=======================================================")
    print("ALL 5 LIVE E2E TESTS COMPLETED AND VERIFIED SUCCESSFULLY!")
    print("=======================================================\n")

if __name__ == "__main__":
    run_tests()
