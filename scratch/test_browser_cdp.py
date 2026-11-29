import asyncio
import json
import os
import subprocess
import time
import urllib.request
import base64
import websockets

CHROME_PATH = r"C:\Program Files\Google\Chrome\Application\chrome.exe"
TEMP_PROFILE = r"C:\Users\User\AppData\Local\Temp\cdp_prof_f14_2_3_1"
ARTIFACT_DIR = r"C:\Users\User\.gemini\antigravity\brain\6100c967-2e01-43fe-880a-73747ea9fbae"
SCREENSHOT_PATH = os.path.join(ARTIFACT_DIR, "f14_2_3_1_employee_voice_entry.png")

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
        # Wait for CDP to respond
        for _ in range(20):
            time.sleep(0.5)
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

        # Enable Network, Page, and Console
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
        real_sid = "d8889a21c6b9a42712c160d706371b52d209e4da23f386b89adb52be"
        await send_cmd("Network.setCookie", {
            "name": "sid",
            "value": real_sid,
            "domain": "localhost",
            "path": "/"
        })

        # Navigate to /orbis
        print("Navigating to http://localhost:8085/orbis ...")
        await send_cmd("Page.navigate", {"url": "http://localhost:8085/orbis"})
        await asyncio.sleep(3)

        # Evaluate body dataset
        eval_body = await send_cmd("Runtime.evaluate", {
            "expression": "JSON.stringify({ user: document.body.dataset.erpUser, sid: document.body.dataset.erpSid, activeSessionId: typeof activeSessionId !== 'undefined' ? activeSessionId : null })"
        })
        body_info = json.loads(eval_body.get("result", {}).get("value", "{}"))
        print(f"Page body context: {body_info}")
        assert body_info.get("user") == "Administrator", f"Expected Administrator, got {body_info}"
        assert body_info.get("sid") == real_sid, f"Expected sid {real_sid}, got {body_info}"

        # 1. Trigger 'create employee'
        print("Executing: 'create employee' ...")
        await send_cmd("Runtime.evaluate", {
            "expression": "submitCustomQuery('create employee')"
        })

        # Wait for modal up to 10 seconds
        modal_info = {}
        for sec in range(20):
            await asyncio.sleep(0.5)
            await poll_incoming()
            eval_modal = await send_cmd("Runtime.evaluate", {
                "expression": "JSON.stringify({ isOpen: document.getElementById('orbis-crud-modal').classList.contains('active'), title: document.getElementById('orbis-crud-title-text').innerText, first_name_val: document.getElementById('orbis-field-first_name') ? document.getElementById('orbis-field-first_name').value : null, status: document.getElementById('orbis-crud-voice-status').innerText, orbStatus: document.getElementById('status-main') ? document.getElementById('status-main').innerText : null })"
            })
            modal_info = json.loads(eval_modal.get("result", {}).get("value", "{}"))
            if modal_info.get("isOpen"):
                print(f"Modal opened successfully after {sec*0.5}s!")
                break
            if sec % 4 == 0:
                print(f"Waiting for modal... Current orbStatus: {modal_info.get('orbStatus')}")

        print(f"Modal state after 'create employee': {modal_info}")
        print(f"Modal state after 'create employee': {modal_info}")
        assert modal_info.get("isOpen") is True, f"Modal was not opened: {modal_info}"
        assert modal_info.get("first_name_val") == "", f"Expected empty first_name, got {modal_info}"

        # 2. Trigger voice entry: 'first name is Ayesha'
        print("Executing voice field entry: 'first name is Ayesha' ...")
        await send_cmd("Runtime.evaluate", {
            "expression": "submitCustomQuery('first name is Ayesha')"
        })

        after_info = {}
        for sec in range(20):
            await asyncio.sleep(0.5)
            await poll_incoming()
            eval_after = await send_cmd("Runtime.evaluate", {
                "expression": "JSON.stringify({ isOpen: document.getElementById('orbis-crud-modal').classList.contains('active'), first_name_val: document.getElementById('orbis-field-first_name') ? document.getElementById('orbis-field-first_name').value : null, status: document.getElementById('orbis-crud-voice-status').innerText, orbStatus: document.getElementById('status-main') ? document.getElementById('status-main').innerText : null, activeElementId: document.activeElement ? document.activeElement.id : null })"
            })
            after_info = json.loads(eval_after.get("result", {}).get("value", "{}"))
            if after_info.get("first_name_val") == "Ayesha":
                print(f"First Name populated with 'Ayesha' after {sec*0.5}s!")
                break
            if sec % 4 == 0:
                print(f"Waiting for first_name population... Current orbStatus: {after_info.get('orbStatus')}, first_name: {after_info.get('first_name_val')}")

        print(f"Modal state after 'first name is Ayesha': {after_info}")
        print(f"Modal state after 'first name is Ayesha': {after_info}")

        assert after_info.get("isOpen") is True, "Modal should remain open"
        assert after_info.get("first_name_val") == "Ayesha", f"Expected 'Ayesha', got '{after_info.get('first_name_val')}'"
        assert "Gender" in after_info.get("status", ""), f"Expected 'Gender' in status, got '{after_info.get('status')}'"

        # Capture screenshot of modal in browser
        shot = await send_cmd("Page.captureScreenshot", {"format": "png"})
        shot_data = shot.get("data")
        if shot_data:
            os.makedirs(ARTIFACT_DIR, exist_ok=True)
            with open(SCREENSHOT_PATH, "wb") as f:
                f.write(base64.b64decode(shot_data))
            print(f"Screenshot successfully saved to: {SCREENSHOT_PATH}")

        print("\n=== BROWSER E2E TEST VERIFICATION COMPLETED WITH 100% SUCCESS ===")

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
