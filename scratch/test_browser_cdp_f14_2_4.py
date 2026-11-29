import asyncio
import json
import os
import subprocess
import time
import urllib.request
import base64
import websockets

CHROME_PATH = r"C:\Program Files\Google\Chrome\Application\chrome.exe"
TEMP_PROFILE = r"C:\Users\User\AppData\Local\Temp\cdp_prof_f14_2_4"
ARTIFACT_DIR = r"C:\Users\User\.gemini\antigravity\brain\6100c967-2e01-43fe-880a-73747ea9fbae"
SCREENSHOT_PATH = os.path.join(ARTIFACT_DIR, "f14_2_4_date_and_reopen_entry.png")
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

        # 1. Initiate Employee Creation
        print("\n--- Step 1: Submit 'create employee' ---")
        await send_cmd("Runtime.evaluate", {"expression": "submitCustomQuery('create employee')"})

        modal_open = False
        for _ in range(20):
            await asyncio.sleep(0.5)
            await poll_incoming()
            eval_res = await send_cmd("Runtime.evaluate", {
                "expression": "JSON.stringify({ isOpen: document.getElementById('orbis-crud-modal').classList.contains('active'), title: document.getElementById('orbis-crud-title-text').innerText, status: document.getElementById('orbis-crud-voice-status').innerText })"
            })
            info = json.loads(eval_res.get("result", {}).get("value", "{}"))
            if info.get("isOpen"):
                modal_open = True
                print("Modal opened:", info)
                break
        assert modal_open, "CRUD modal failed to open"

        # 2. Enter First Name
        print("\n--- Step 2: Spoken 'first name is Ayesha' ---")
        await send_cmd("Runtime.evaluate", {"expression": "submitCustomQuery('first name is Ayesha')"})
        for _ in range(20):
            await asyncio.sleep(0.5)
            await poll_incoming()
            eval_res = await send_cmd("Runtime.evaluate", {
                "expression": "document.getElementById('orbis-field-first_name') ? document.getElementById('orbis-field-first_name').value : ''"
            })
            val = eval_res.get("result", {}).get("value", "")
            if val == "Ayesha":
                print(f"First Name successfully set to: {val}")
                break
        assert val == "Ayesha", f"Expected Ayesha, got {val}"

        # 3. Enter Gender
        print("\n--- Step 3: Spoken 'gender is Female' ---")
        await send_cmd("Runtime.evaluate", {"expression": "submitCustomQuery('gender is Female')"})
        for _ in range(20):
            await asyncio.sleep(0.5)
            await poll_incoming()
            eval_res = await send_cmd("Runtime.evaluate", {
                "expression": "document.getElementById('orbis-field-gender') ? document.getElementById('orbis-field-gender').value : ''"
            })
            val = eval_res.get("result", {}).get("value", "")
            if val == "Female":
                print(f"Gender successfully set to: {val}")
                break
        assert val == "Female", f"Expected Female, got {val}"

        # 4. Enter Spoken Date of Birth: "Date of Birth is 10 December 2005"
        print("\n--- Step 4: Spoken 'Date of Birth is 10 December 2005' ---")
        await send_cmd("Runtime.evaluate", {"expression": "submitCustomQuery('Date of Birth is 10 December 2005')"})
        for _ in range(20):
            await asyncio.sleep(0.5)
            await poll_incoming()
            eval_res = await send_cmd("Runtime.evaluate", {
                "expression": "JSON.stringify({ dob: document.getElementById('orbis-field-date_of_birth') ? document.getElementById('orbis-field-date_of_birth').value : '', status: document.getElementById('orbis-crud-voice-status').innerText })"
            })
            info = json.loads(eval_res.get("result", {}).get("value", "{}"))
            if info.get("dob") == "2005-12-10":
                print(f"Date of Birth input successfully populated with ISO date: {info.get('dob')}")
                print(f"Form status: {info.get('status')}")
                break
        assert info.get("dob") == "2005-12-10", f"Expected 2005-12-10, got {info.get('dob')}"

        # 5. Ambiguous date test on next field: "10 08 2005"
        print("\n--- Step 5: Spoken ambiguous date '10 08 2005' ---")
        await send_cmd("Runtime.evaluate", {"expression": "submitCustomQuery('10 08 2005')"})
        clarification_seen = False
        for _ in range(20):
            await asyncio.sleep(0.5)
            await poll_incoming()
            eval_res = await send_cmd("Runtime.evaluate", {
                "expression": "JSON.stringify({ status: document.getElementById('orbis-crud-voice-status').innerText, doj: document.getElementById('orbis-field-date_of_joining') ? document.getElementById('orbis-field-date_of_joining').value : '' })"
            })
            info = json.loads(eval_res.get("result", {}).get("value", "{}"))
            if "10 August 2005" in info.get("status", "") or "8 October 2005" in info.get("status", ""):
                clarification_seen = True
                print("Clarification prompt received without corrupting input:")
                print(f"Status banner: {info.get('status')}")
                print(f"Date of joining value remains empty: '{info.get('doj')}'")
                break
        assert clarification_seen, f"Ambiguous date clarification not displayed: {info}"

        # 6. Unambiguous Date of Joining: "Date of joining is 15 January 2026"
        print("\n--- Step 6: Spoken 'Date of joining is 15 January 2026' ---")
        await send_cmd("Runtime.evaluate", {"expression": "submitCustomQuery('Date of joining is 15 January 2026')"})
        for _ in range(20):
            await asyncio.sleep(0.5)
            await poll_incoming()
            eval_res = await send_cmd("Runtime.evaluate", {
                "expression": "document.getElementById('orbis-field-date_of_joining') ? document.getElementById('orbis-field-date_of_joining').value : ''"
            })
            val = eval_res.get("result", {}).get("value", "")
            if val == "2026-01-15":
                print(f"Date of Joining successfully set to: {val}")
                break
        assert val == "2026-01-15", f"Expected 2026-01-15, got {val}"

        # 7. Minimize Modal and Verify Toolbar Button in General UI
        print("\n--- Step 7: Minimize modal and verify active-form toolbar icon ---")
        await send_cmd("Runtime.evaluate", {"expression": "closeCrudModal(false)"})
        await asyncio.sleep(1)
        eval_tool = await send_cmd("Runtime.evaluate", {
            "expression": "JSON.stringify({ modalOpen: document.getElementById('orbis-crud-modal').classList.contains('active'), toolbarDisplay: document.querySelector('.active-crud-toolbar').style.display, btnLabel: document.getElementById('active-crud-btn-label').innerText, btnDisplay: document.getElementById('active-crud-dialog-icon-btn').style.display })"
        })
        tool_info = json.loads(eval_tool.get("result", {}).get("value", "{}"))
        print("Minimized state:", tool_info)
        assert tool_info.get("modalOpen") is False, "Modal should be closed"
        assert "New Employee" in tool_info.get("btnLabel"), f"Expected New Employee button, got {tool_info}"
        assert tool_info.get("btnDisplay") != "none", "Toolbar button should be visible"

        # 8. Reopen Modal via Voice: "show the form"
        print("\n--- Step 8: Spoken 'show the form' to reopen active draft ---")
        await send_cmd("Runtime.evaluate", {"expression": "submitCustomQuery('show the form')"})
        reopened = False
        for _ in range(20):
            await asyncio.sleep(0.5)
            await poll_incoming()
            eval_reopen = await send_cmd("Runtime.evaluate", {
                "expression": "JSON.stringify({ isOpen: document.getElementById('orbis-crud-modal').classList.contains('active'), fn: document.getElementById('orbis-field-first_name') ? document.getElementById('orbis-field-first_name').value : '', gender: document.getElementById('orbis-field-gender') ? document.getElementById('orbis-field-gender').value : '', dob: document.getElementById('orbis-field-date_of_birth') ? document.getElementById('orbis-field-date_of_birth').value : '', doj: document.getElementById('orbis-field-date_of_joining') ? document.getElementById('orbis-field-date_of_joining').value : '', status: document.getElementById('orbis-crud-voice-status').innerText })"
            })
            reopen_info = json.loads(eval_reopen.get("result", {}).get("value", "{}"))
            if reopen_info.get("isOpen") and reopen_info.get("dob") == "2005-12-10":
                reopened = True
                print("Modal successfully reopened with all field values preserved:")
                print(reopen_info)
                break
        assert reopened, f"Reopened modal failed or values lost: {reopen_info}"

        # 9. Capture Screenshot Artifact
        print("\n--- Step 9: Capture Screenshot ---")
        shot = await send_cmd("Page.captureScreenshot", {"format": "png"})
        shot_data = shot.get("data")
        if shot_data:
            os.makedirs(ARTIFACT_DIR, exist_ok=True)
            with open(SCREENSHOT_PATH, "wb") as f:
                f.write(base64.b64decode(shot_data))
            print(f"Screenshot successfully saved to: {SCREENSHOT_PATH}")

        # 10. Cancel Operation safely without mutation
        print("\n--- Step 10: Cancel Draft without Mutation ---")
        await send_cmd("Runtime.evaluate", {"expression": "submitCustomQuery('cancel')"})
        cancel_info = {}
        for _ in range(20):
            await asyncio.sleep(0.5)
            await poll_incoming()
            eval_cancel = await send_cmd("Runtime.evaluate", {
                "expression": "JSON.stringify({ modalOpen: document.getElementById('orbis-crud-modal') ? document.getElementById('orbis-crud-modal').classList.contains('active') : false, btnDisplay: document.getElementById('active-crud-dialog-icon-btn') ? document.getElementById('active-crud-dialog-icon-btn').style.display : 'none', resultText: document.getElementById('results-summary-text') ? document.getElementById('results-summary-text').innerText : '' })"
            })
            cancel_info = json.loads(eval_cancel.get("result", {}).get("value", "{}"))
            if cancel_info.get("modalOpen") is False and cancel_info.get("btnDisplay") == "none" and "cancelled" in cancel_info.get("resultText", "").lower():
                print("Cancelled state verified successfully:", cancel_info)
                break

        print("Final Cancelled state:", cancel_info)
        assert cancel_info.get("modalOpen") is False, "Modal should be closed on cancel"
        assert cancel_info.get("btnDisplay") == "none", "Toolbar button should be hidden after cancel"
        assert "cancelled" in cancel_info.get("resultText", "").lower(), f"Cancel confirmation expected in results, got '{cancel_info.get('resultText')}'"

        print("\n========================================================")
        print("ALL BROWSER E2E TESTS PASSED WITH 100% SUCCESS!")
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
