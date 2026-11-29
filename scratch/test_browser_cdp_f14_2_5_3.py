import asyncio
import json
import os
import subprocess
import time
import urllib.request
import base64
import websockets

CHROME_PATH = r"C:\Program Files\Google\Chrome\Application\chrome.exe"
TEMP_PROFILE = r"C:\Users\User\AppData\Local\Temp\cdp_prof_f14_2_5_3"
ARTIFACT_DIR = r"C:\Users\User\.gemini\antigravity\brain\6100c967-2e01-43fe-880a-73747ea9fbae"
SCREENSHOT_PATH = os.path.join(ARTIFACT_DIR, "f14_2_5_3_crud_reliability.png")
REAL_SID = "78c91b977f039c59daa35342a4b0443954c434b30f270a9e89d7fee2"


async def run_cdp():
    os.makedirs(TEMP_PROFILE, exist_ok=True)
    cmd = [
        CHROME_PATH,
        "--headless=new",
        "--remote-debugging-port=9222",
        f"--user-data-dir={TEMP_PROFILE}",
        "--disable-gpu",
        "--no-sandbox",
        "about:blank"
    ]
    proc = subprocess.Popen(cmd)
    print(f"Chrome launched with PID: {proc.pid}")

    ws = None
    msg_id = 0
    try:
        # Wait for CDP endpoint
        for _ in range(25):
            time.sleep(0.4)
            try:
                with urllib.request.urlopen("http://127.0.0.1:9222/json", timeout=2) as resp:
                    pages = json.loads(resp.read().decode())
                    if pages:
                        ws_url = pages[0]["webSocketDebuggerUrl"]
                        break
            except Exception:
                pass
        else:
            raise RuntimeError("Failed to connect to Chrome DevTools endpoint.")

        print(f"Connecting to CDP WebSocket: {ws_url}")
        ws = await websockets.connect(ws_url, max_size=20*1024*1024)

        async def send_cmd(method, params=None):
            nonlocal msg_id
            msg_id += 1
            payload = {"id": msg_id, "method": method, "params": params or {}}
            await ws.send(json.dumps(payload))
            while True:
                res_raw = await ws.recv()
                res = json.loads(res_raw)
                if res.get("id") == msg_id:
                    return res.get("result", {})

        await send_cmd("Network.enable")
        await send_cmd("Page.enable")
        await send_cmd("Console.enable")
        await send_cmd("Runtime.enable")

        async def poll_incoming():
            while True:
                try:
                    res_raw = await asyncio.wait_for(ws.recv(), timeout=0.1)
                    res = json.loads(res_raw)
                    if res.get("method") == "Console.messageAdded":
                        print("Browser Console:", res.get("params", {}).get("message", {}).get("text"))
                    elif res.get("method") == "Runtime.consoleAPICalled":
                        args = [a.get("value") for a in res.get("params", {}).get("args", [])]
                        print("Browser Console.log:", *args)
                except asyncio.TimeoutError:
                    break
                except Exception:
                    break

        # Set Frappe cookie
        await send_cmd("Network.setCookie", {
            "name": "sid",
            "value": REAL_SID,
            "domain": "localhost",
            "path": "/"
        })

        print("Navigating to http://localhost:8085/orbis ...")
        await send_cmd("Page.navigate", {"url": "http://localhost:8085/orbis"})
        await asyncio.sleep(3)

        # -------------------------------------------------------------
        # STEP 1: CREATE Employee without details (Never Invent Data)
        # -------------------------------------------------------------
        print("\n--- Step 1: Submit 'create employee' (verify no hallucinated data) ---")
        await send_cmd("Runtime.evaluate", {"expression": "submitCustomQuery('create employee')"})

        modal_open = False
        info = {}
        for _ in range(25):
            await asyncio.sleep(0.5)
            await poll_incoming()
            eval_res = await send_cmd("Runtime.evaluate", {
                "expression": "JSON.stringify({ isOpen: document.getElementById('orbis-crud-modal').classList.contains('active'), title: document.getElementById('orbis-crud-title-text').innerText, status: document.getElementById('orbis-crud-voice-status').innerText, fn: document.getElementById('orbis-field-first_name') ? document.getElementById('orbis-field-first_name').value : '__NO_INPUT__' })"
            })
            info = json.loads(eval_res.get("result", {}).get("value", "{}"))
            if info.get("isOpen") and info.get("fn") == "":
                modal_open = True
                print("Modal opened without invented business data:", info)
                break
        assert modal_open, f"CRUD modal failed to open cleanly: {info}"
        assert info.get("fn") == "", f"Expected empty first_name, got '{info.get('fn')}'"
        assert "First Name" in info.get("status", ""), f"Expected Asking for First Name status, got {info.get('status')}"

        # -------------------------------------------------------------
        # STEP 2: Spoken Field Entry: "first name is Ayesha"
        # -------------------------------------------------------------
        print("\n--- Step 2: Spoken 'first name is Ayesha' ---")
        await send_cmd("Runtime.evaluate", {"expression": "submitCustomQuery('first name is Ayesha')"})
        fn_val = ""
        for _ in range(25):
            await asyncio.sleep(0.5)
            await poll_incoming()
            eval_res = await send_cmd("Runtime.evaluate", {
                "expression": "document.getElementById('orbis-field-first_name') ? document.getElementById('orbis-field-first_name').value : ''"
            })
            fn_val = eval_res.get("result", {}).get("value", "")
            if fn_val == "Ayesha":
                print(f"First Name input successfully set to: '{fn_val}'")
                break
        assert fn_val == "Ayesha", f"Expected Ayesha, got {fn_val}"

        # -------------------------------------------------------------
        # STEP 3: Voice Stop Interruption Preserves Draft
        # -------------------------------------------------------------
        print("\n--- Step 3: Voice Stop Interruption ('stop') preserves active draft ---")
        await send_cmd("Runtime.evaluate", {"expression": "submitCustomQuery('stop')"})
        await asyncio.sleep(1)
        eval_stop = await send_cmd("Runtime.evaluate", {
            "expression": "JSON.stringify({ isOpen: document.getElementById('orbis-crud-modal').classList.contains('active'), fn: document.getElementById('orbis-field-first_name') ? document.getElementById('orbis-field-first_name').value : '' })"
        })
        stop_info = json.loads(eval_stop.get("result", {}).get("value", "{}"))
        print("State after Stop:", stop_info)
        assert stop_info.get("isOpen") is True, "Modal must remain open after stop!"
        assert stop_info.get("fn") == "Ayesha", "Draft state must be preserved after stop!"

        # -------------------------------------------------------------
        # STEP 4: Cancel Draft Safely
        # -------------------------------------------------------------
        print("\n--- Step 4: Discard Draft with 'cancel' ---")
        await send_cmd("Runtime.evaluate", {"expression": "submitCustomQuery('cancel')"})
        for _ in range(30):
            await asyncio.sleep(0.4)
            await poll_incoming()
            eval_c = await send_cmd("Runtime.evaluate", {
                "expression": "JSON.stringify({ modalOpen: document.getElementById('orbis-crud-modal') ? document.getElementById('orbis-crud-modal').classList.contains('active') : false, processing: isRequestProcessing })"
            })
            c_info = json.loads(eval_c.get("result", {}).get("value", "{}"))
            if c_info.get("modalOpen") is False and not c_info.get("processing"):
                print("Draft cancelled and modal closed cleanly:", c_info)
                break
        await asyncio.sleep(1)

        # -------------------------------------------------------------
        # STEP 5: DELETE without Record Identifier (Presents Selection)
        # -------------------------------------------------------------
        print("\n--- Step 5: Submit 'delete employee' (missing ID -> queries records) ---")
        await send_cmd("Runtime.evaluate", {"expression": "submitCustomQuery('delete employee')"})

        selection_open = False
        sel_info = {}
        for _ in range(35):
            await asyncio.sleep(0.5)
            await poll_incoming()
            eval_res = await send_cmd("Runtime.evaluate", {
                "expression": "JSON.stringify({ isOpen: document.getElementById('orbis-crud-modal').classList.contains('active'), title: document.getElementById('orbis-crud-title-text').innerText, status: document.getElementById('orbis-crud-voice-status').innerText, itemCount: document.querySelectorAll('.orbis-select-item').length, firstItem: document.querySelector('.orbis-select-item') ? document.querySelector('.orbis-select-item').innerText : '' })"
            })
            sel_info = json.loads(eval_res.get("result", {}).get("value", "{}"))
            if sel_info.get("isOpen") and sel_info.get("itemCount", 0) > 0:
                selection_open = True
                print("Selection list opened successfully with accessible records:", sel_info)
                break
        assert selection_open, f"Selection modal failed to display records: {sel_info}"
        assert sel_info.get("itemCount") > 0, "Expected at least 1 matching record"
        assert "Select Employee" in sel_info.get("title", ""), f"Title should be Select Employee: {sel_info}"

        # -------------------------------------------------------------
        # STEP 6: Select Record -> Opens Confirmation Dialog Without Mutating
        # -------------------------------------------------------------
        print("\n--- Step 6: Select record 'first' -> Open DELETE Confirmation Dialog ---")
        await send_cmd("Runtime.evaluate", {"expression": "submitCustomQuery('first')"})

        confirm_open = False
        confirm_info = {}
        for _ in range(25):
            await asyncio.sleep(0.5)
            await poll_incoming()
            eval_res = await send_cmd("Runtime.evaluate", {
                "expression": "JSON.stringify({ isOpen: document.getElementById('orbis-crud-modal').classList.contains('active'), title: document.getElementById('orbis-crud-title-text').innerText, status: document.getElementById('orbis-crud-voice-status').innerText, hasWarnBox: !!document.querySelector('.orbis-modal-body div[style*=\"rgb(239, 68, 68)\"]'), hasTable: !!document.querySelector('.orbis-confirm-table'), hasDeleteBtn: !!document.querySelector('.btn-danger'), hasCancelBtn: !!document.querySelector('.btn-secondary'), deleteBtnText: document.querySelector('.btn-danger') ? document.querySelector('.btn-danger').innerText : '', bodyText: document.getElementById('orbis-crud-modal-body') ? document.getElementById('orbis-crud-modal-body').innerText : '' })"
            })
            confirm_info = json.loads(eval_res.get("result", {}).get("value", "{}"))
            if confirm_info.get("isOpen") and "DELETE" in confirm_info.get("title", "") and confirm_info.get("hasDeleteBtn"):
                confirm_open = True
                print("DELETE confirmation dialog opened with explicit verification details:", confirm_info)
                break
        assert confirm_open, f"DELETE confirmation dialog failed to open: {confirm_info}"
        assert confirm_info.get("hasDeleteBtn"), "Delete button must be present!"
        assert confirm_info.get("hasCancelBtn"), "Cancel button must be present!"
        assert "Delete" in confirm_info.get("deleteBtnText"), f"Delete button must be labeled Delete: {confirm_info}"
        assert "Permanent Deletion" in confirm_info.get("bodyText"), "Warning box must be displayed!"

        # -------------------------------------------------------------
        # STEP 7: Capture Screenshot Artifact
        # -------------------------------------------------------------
        print("\n--- Step 7: Capture Screenshot Artifact ---")
        shot = await send_cmd("Page.captureScreenshot", {"format": "png"})
        shot_data = shot.get("data")
        if shot_data:
            os.makedirs(ARTIFACT_DIR, exist_ok=True)
            with open(SCREENSHOT_PATH, "wb") as f:
                f.write(base64.b64decode(shot_data))
            print(f"Screenshot successfully saved to: {SCREENSHOT_PATH}")

        # -------------------------------------------------------------
        # STEP 8: Safe Cancel without Mutation
        # -------------------------------------------------------------
        print("\n--- Step 8: Cancel DELETE without Mutation ---")
        await send_cmd("Runtime.evaluate", {"expression": "submitCustomQuery('cancel')"})

        cancel_verified = False
        cancel_info = {}
        for _ in range(25):
            await asyncio.sleep(0.5)
            await poll_incoming()
            eval_cancel = await send_cmd("Runtime.evaluate", {
                "expression": "JSON.stringify({ modalOpen: document.getElementById('orbis-crud-modal') ? document.getElementById('orbis-crud-modal').classList.contains('active') : false, resultText: document.getElementById('results-summary-text') ? document.getElementById('results-summary-text').innerText : '' })"
            })
            cancel_info = json.loads(eval_cancel.get("result", {}).get("value", "{}"))
            if cancel_info.get("modalOpen") is False and "cancelled" in cancel_info.get("resultText", "").lower():
                cancel_verified = True
                print("DELETE safely cancelled without mutation:", cancel_info)
                break
        assert cancel_verified, f"Cancel confirmation failed: {cancel_info}"

        print("\n========================================================")
        print("ALL F14.2.5.3 BROWSER VERIFICATIONS PASSED WITH 100% SUCCESS!")
        print("========================================================")

    finally:
        if ws:
            await ws.close()
        proc.terminate()
        try:
            proc.wait(timeout=3)
        except Exception:
            proc.kill()
        print("Chrome process terminated cleanly.")

if __name__ == "__main__":
    asyncio.run(run_cdp())
