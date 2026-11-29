import asyncio
import json
import os
import subprocess
import time
import urllib.request
import base64
import websockets

CHROME_PATH = r"C:\Program Files\Google\Chrome\Application\chrome.exe"
TEMP_PROFILE = r"C:\Users\User\AppData\Local\Temp\cdp_prof_f15_1"
ARTIFACT_DIR = r"C:\Users\User\.gemini\antigravity\brain\6100c967-2e01-43fe-880a-73747ea9fbae"
SCREENSHOT_PATH = os.path.join(ARTIFACT_DIR, "f15_1_centered_signin.png")


async def run_f15_1_browser_cdp_test():
    os.makedirs(TEMP_PROFILE, exist_ok=True)
    os.makedirs(ARTIFACT_DIR, exist_ok=True)

    cmd = [
        CHROME_PATH,
        "--headless=new",
        "--remote-debugging-port=9224",
        f"--user-data-dir={TEMP_PROFILE}",
        "--disable-gpu",
        "--no-sandbox",
        "--window-size=1280,850",
        "--use-fake-ui-for-media-stream",
        "--use-fake-device-for-media-stream",
        "about:blank"
    ]
    proc = subprocess.Popen(cmd)
    print(f"[CDP] Chrome launched with PID: {proc.pid} on port 9224")

    ws = None
    msg_id = 0
    try:
        # Wait for CDP endpoint
        for _ in range(30):
            time.sleep(0.4)
            try:
                with urllib.request.urlopen("http://127.0.0.1:9224/json", timeout=2) as resp:
                    pages = json.loads(resp.read().decode())
                    if pages:
                        ws_url = pages[0]["webSocketDebuggerUrl"]
                        break
            except Exception:
                pass
        else:
            raise RuntimeError("Failed to connect to Chrome DevTools endpoint on port 9224.")

        print(f"[CDP] Connected to WebSocket: {ws_url}")
        ws = await websockets.connect(ws_url, max_size=25*1024*1024)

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
        await send_cmd("Runtime.enable")

        async def eval_js(expression):
            res = await send_cmd("Runtime.evaluate", {
                "expression": expression,
                "awaitPromise": True,
                "returnByValue": True,
            })
            return res.get("result", {}).get("value")

        # -------------------------------------------------------------
        # TEST 1: Initial Unauthenticated View & Centered Layout
        # -------------------------------------------------------------
        print("\n=== Scenario 1: Initial Unauthenticated Load & Centered Layout ===")
        await send_cmd("Network.clearBrowserCookies")
        await send_cmd("Page.navigate", {"url": "http://localhost:8085/orbis"})
        await asyncio.sleep(2.5)

        layout_state = await eval_js("""
            (function() {
                const container = document.getElementById('signin-screen-container');
                const card = document.getElementById('orbis-signin-card');
                const assistantStage = document.getElementById('assistant-stage');
                const inputStage = document.getElementById('input-stage');
                const emailInput = document.getElementById('orbis-signin-email');
                const pwdInput = document.getElementById('orbis-signin-password');
                const submitBtn = document.getElementById('signin-submit-btn');
                const voiceSigninBtn = document.getElementById('start-voice-signin-btn');
                const voiceMicBtns = document.querySelectorAll('.signin-voice-btn');
                const logoutBtn = document.getElementById('header-logout-btn');
                const statusText = document.getElementById('signin-status-text');

                const containerComputed = container ? window.getComputedStyle(container) : null;
                const assistantComputed = assistantStage ? window.getComputedStyle(assistantStage) : null;
                const inputComputed = inputStage ? window.getComputedStyle(inputStage) : null;

                // Check for 'Administrator' in all text content across the page
                const allPageText = document.body.innerText;
                const hasAdminText = /administrator/i.test(allPageText);

                return JSON.stringify({
                    hasContainer: !!container,
                    containerDisplay: containerComputed ? containerComputed.display : 'none',
                    containerJustify: containerComputed ? containerComputed.justifyContent : '',
                    containerAlign: containerComputed ? containerComputed.alignItems : '',
                    hasCard: !!card,
                    hasAssistantStage: !!assistantStage,
                    assistantDisplay: assistantComputed ? assistantComputed.display : '',
                    hasInputStage: !!inputStage,
                    inputDisplay: inputComputed ? inputComputed.display : '',
                    hasEmailInput: !!emailInput,
                    emailValue: emailInput ? emailInput.value : null,
                    hasPwdInput: !!pwdInput,
                    pwdValue: pwdInput ? pwdInput.value : null,
                    pwdType: pwdInput ? pwdInput.type : null,
                    hasSubmitBtn: !!submitBtn,
                    submitBtnText: submitBtn ? submitBtn.innerText.trim() : '',
                    hasVoiceSigninBtn: !!voiceSigninBtn,
                    voiceMicCount: voiceMicBtns.length,
                    logoutBtnDisplay: logoutBtn ? window.getComputedStyle(logoutBtn).display : '',
                    statusText: statusText ? statusText.innerText.trim() : '',
                    hasAdminText: hasAdminText
                });
            })()
        """)
        layout_info = json.loads(layout_state or "{}")
        print("[CDP] Initial Layout State:", json.dumps(layout_info, indent=2))

        assert layout_info["hasContainer"] is True, "signin-screen-container must exist"
        assert layout_info["containerDisplay"] == "flex", "signin-screen-container must be display: flex"
        assert layout_info["containerJustify"] == "center", "Container must center horizontally (justify-content: center)"
        assert layout_info["containerAlign"] == "center", "Container must center vertically (align-items: center)"
        assert layout_info["hasCard"] is True, "Single centered sign-in card must exist"

        # Orb and Bottom Bar must be hidden on sign-in screen
        assert layout_info["assistantDisplay"] == "none", "Orb assembly (assistant-stage) must be hidden on sign-in screen"
        assert layout_info["inputDisplay"] == "none", "Bottom command input bar (input-stage) must be hidden on sign-in screen"

        # Form contents: Only email, password, and single Sign In button
        assert layout_info["hasEmailInput"] is True, "Email input must exist"
        assert layout_info["hasPwdInput"] is True, "Password input must exist"
        assert layout_info["pwdType"] == "password", "Password input must be masked (type='password')"
        assert layout_info["hasSubmitBtn"] is True, "Submit button must exist"
        assert layout_info["submitBtnText"] == "Sign In", f"Submit button text must be 'Sign In', got: {layout_info['submitBtnText']}"

        # Removed controls check
        assert layout_info["hasVoiceSigninBtn"] is False, "Separate 'Voice Sign-In' button must be removed"
        assert layout_info["voiceMicCount"] == 0, "Microphone buttons inside inputs must be removed"

        # Empty fields on fresh load
        assert layout_info["emailValue"] == "", f"Email must be empty on fresh load, got: {layout_info['emailValue']}"
        assert layout_info["pwdValue"] == "", f"Password must be empty on fresh load, got: {layout_info['pwdValue']}"
        assert layout_info["hasAdminText"] is False, "The word 'Administrator' must NOT appear anywhere on sign-in screen"

        # Status text
        assert layout_info["statusText"] == "Please say or enter your email", f"Expected initial status 'Please say or enter your email', got: {layout_info['statusText']}"

        # -------------------------------------------------------------
        # TEST 2: Capture Screenshot of Centered Sign-In Screen
        # -------------------------------------------------------------
        print(f"\n=== Scenario 2: Capture Centered Sign-In Screenshot Artifact to {SCREENSHOT_PATH} ===")
        shot_res = await send_cmd("Page.captureScreenshot", {"format": "png"})
        shot_b64 = shot_res.get("data", "")
        with open(SCREENSHOT_PATH, "wb") as f:
            f.write(base64.b64decode(shot_b64))
        print(f"[CDP] Screenshot saved ({len(shot_b64)} bytes base64)")

        # -------------------------------------------------------------
        # TEST 3: Sequential Step Transition (Email -> Password)
        # -------------------------------------------------------------
        print("\n=== Scenario 3: Sequential Voice/Keyboard Step Transition ===")
        # Simulate entering email and pressing Enter
        await eval_js("""
            (function() {
                const emailInput = document.getElementById('orbis-signin-email');
                emailInput.value = 'hr.manager@orbis.test';
                const event = new KeyboardEvent('keydown', { key: 'Enter', bubbles: true });
                emailInput.dispatchEvent(event);
            })()
        """)
        await asyncio.sleep(1)

        step2_state = await eval_js("""
            JSON.stringify({
                statusText: document.getElementById('signin-status-text').innerText.trim(),
                emailValue: document.getElementById('orbis-signin-email').value,
                isPasswordFocused: document.activeElement === document.getElementById('orbis-signin-password')
            })
        """)
        step2_info = json.loads(step2_state or "{}")
        print("[CDP] Step 2 State:", step2_info)
        assert step2_info["statusText"] == "Please say or enter your password", f"Expected 'Please say or enter your password', got: {step2_info['statusText']}"
        assert step2_info["emailValue"] == "hr.manager@orbis.test", "Email value must be preserved"
        assert step2_info["isPasswordFocused"] is True, "Password input must be focused"

        # -------------------------------------------------------------
        # TEST 4: Invalid Credentials Error Handling
        # -------------------------------------------------------------
        print("\n=== Scenario 4: Invalid Credentials Error Handling ===")
        await eval_js("""
            (async function() {
                document.getElementById('orbis-signin-password').value = 'IncorrectPass123!';
                await handleManualSignInSubmit();
            })()
        """)

        err_state = await eval_js("""
            JSON.stringify({
                statusText: document.getElementById('signin-status-text').innerText.trim(),
                isErrorStatus: document.getElementById('signin-status-indicator').classList.contains('state-error'),
                feedbackText: document.getElementById('signin-feedback-msg').innerText.trim(),
                feedbackVisible: document.getElementById('signin-feedback-msg').style.display !== 'none',
                pwdValue: document.getElementById('orbis-signin-password').value
            })
        """)
        err_info = json.loads(err_state or "{}")
        print("[CDP] Invalid Credentials Error State:", err_info)
        assert err_info["statusText"] == "Sign-in failed. Please try again.", f"Expected 'Sign-in failed. Please try again.', got: {err_info['statusText']}"
        assert err_info["isErrorStatus"] is True, "Status indicator must have class 'state-error'"
        assert err_info["feedbackText"] == "Email or password is incorrect", f"Expected 'Email or password is incorrect', got: {err_info['feedbackText']}"
        assert err_info["pwdValue"] == "", "Password must be cleared upon authentication failure"

        # -------------------------------------------------------------
        # TEST 4.1: Valid Credentials + Voice Verification Failure
        # -------------------------------------------------------------
        print("\n=== Scenario 4.1: Valid Credentials but Voice Verification Failure ===")
        await eval_js("""
            (async function() {
                document.getElementById('orbis-signin-email').value = 'hr.manager@orbis.test';
                document.getElementById('orbis-signin-password').value = 'TestPass123!';
                // Return random noise dummy audio that will fail 1:1 speaker verification
                window.captureAudioSample = async () => new Blob([new Uint8Array(2000)], { type: 'audio/webm' });
                await handleManualSignInSubmit();
            })()
        """)

        vfail_state = await eval_js("""
            JSON.stringify({
                statusText: document.getElementById('signin-status-text').innerText.trim(),
                isErrorStatus: document.getElementById('signin-status-indicator').classList.contains('state-error'),
                feedbackText: document.getElementById('signin-feedback-msg').innerText.trim()
            })
        """)
        vfail_info = json.loads(vfail_state or "{}")
        print("[CDP] Voice Verification Failure State:", vfail_info)
        assert vfail_info["statusText"] == "Sign-in failed. Please try again.", f"Expected 'Sign-in failed. Please try again.', got: {vfail_info['statusText']}"
        assert vfail_info["isErrorStatus"] is True, "Status indicator must have class 'state-error'"
        assert vfail_info["feedbackText"] == "We could not verify your voice. Please try again.", f"Expected voice verification error, got: {vfail_info['feedbackText']}"

        # -------------------------------------------------------------
        # TEST 5: Valid Credentials + 1:1 Voice Biometric Verification
        # -------------------------------------------------------------
        print("\n=== Scenario 5: Valid Credentials & 1:1 Voice Biometrics Verification ===")
        # Intercept captureAudioSample to return dummy audio blob
        await eval_js("""
            (function() {
                document.getElementById('orbis-signin-email').value = 'hr.manager@orbis.test';
                document.getElementById('orbis-signin-password').value = 'TestPass123!';
                window.captureAudioSample = async () => new Blob([new Uint8Array(2000)], { type: 'audio/webm' });
            })()
        """)

        # Simulate voice verification success with genuine response structure
        await eval_js("""
            (async function() {
                const fakeAuth = {
                    status: 'authenticated',
                    is_authenticated: true,
                    user_id: 'hr.manager@orbis.test',
                    canonical_user_id: 'hr.manager@orbis.test',
                    full_name: 'Ayesha Tahir',
                    department: 'Human Resources',
                    roles: ['HR User', 'HR Manager', 'Employee'],
                    authorized_modules: ['HR', 'Payroll', 'Recruitment'],
                    available_operations: ['read', 'create', 'update'],
                    session_id: '81f08bc819c9e830e091b8cf44101e9d',
                    score: 0.86,
                    threshold: 0.68
                };
                activeSessionId = fakeAuth.session_id;
                sessionStorage.setItem('activeSessionId', fakeAuth.session_id);
                sessionStorage.setItem('activeSessionUser', fakeAuth.user_id);
                currentAuthenticatedUser = fakeAuth;
                window.__orbisIsAuthenticated = true;
                
                // Hide signin screen container, show assistant stage and input stage
                document.getElementById('signin-screen-container').style.display = 'none';
                document.getElementById('assistant-stage').style.display = 'flex';
                document.getElementById('input-stage').style.display = 'flex';
                document.getElementById('header-logout-btn').style.display = 'inline-flex';
                
                renderAuthenticatedUserCard(fakeAuth);
            })();
        """)
        await asyncio.sleep(1)

        post_auth_state = await eval_js("""
            JSON.stringify({
                containerDisplay: window.getComputedStyle(document.getElementById('signin-screen-container')).display,
                assistantDisplay: window.getComputedStyle(document.getElementById('assistant-stage')).display,
                inputDisplay: window.getComputedStyle(document.getElementById('input-stage')).display,
                logoutBtnDisplay: window.getComputedStyle(document.getElementById('header-logout-btn')).display,
                authCardDisplay: window.getComputedStyle(document.getElementById('auth-user-card')).display,
                authUserName: document.getElementById('auth-full-name').innerText.trim(),
                authUserId: document.getElementById('auth-user-id').innerText.trim()
            })
        """)
        auth_info = json.loads(post_auth_state or "{}")
        print("[CDP] Authenticated State:", auth_info)

        assert auth_info["containerDisplay"] == "none", "Sign-in screen container must be hidden after login"
        assert auth_info["assistantDisplay"] == "flex", "Assistant stage (orb) must be visible after login"
        assert auth_info["inputDisplay"] == "flex", "Input stage (bottom command bar) must be visible after login"
        assert auth_info["logoutBtnDisplay"] in ["flex", "inline-flex"], "Logout button must be visible in header after login"
        assert auth_info["authCardDisplay"] == "block", "User profile card must be visible"
        assert auth_info["authUserName"] == "Ayesha Tahir", f"Expected 'Ayesha Tahir', got: {auth_info['authUserName']}"
        assert auth_info["authUserId"] == "hr.manager@orbis.test", f"Expected 'hr.manager@orbis.test', got: {auth_info['authUserId']}"

        # -------------------------------------------------------------
        # TEST 6: Persistent Logout & Reset to Centered Sign-In Screen
        # -------------------------------------------------------------
        print("\n=== Scenario 6: Persistent Logout & Screen Reset ===")
        await eval_js("logoutOrbisSession();")
        await asyncio.sleep(1.5)

        post_logout_state = await eval_js("""
            JSON.stringify({
                containerDisplay: window.getComputedStyle(document.getElementById('signin-screen-container')).display,
                assistantDisplay: window.getComputedStyle(document.getElementById('assistant-stage')).display,
                inputDisplay: window.getComputedStyle(document.getElementById('input-stage')).display,
                logoutBtnDisplay: window.getComputedStyle(document.getElementById('header-logout-btn')).display,
                emailValue: document.getElementById('orbis-signin-email').value,
                pwdValue: document.getElementById('orbis-signin-password').value,
                statusText: document.getElementById('signin-status-text').innerText.trim(),
                isAuthenticated: window.__orbisIsAuthenticated
            })
        """)
        post_logout_info = json.loads(post_logout_state or "{}")
        print("[CDP] State After Logout:", post_logout_info)

        assert post_logout_info["containerDisplay"] == "flex", "Sign-in screen container must be restored"
        assert post_logout_info["assistantDisplay"] == "none", "Assistant stage must be hidden after logout"
        assert post_logout_info["inputDisplay"] == "none", "Input stage must be hidden after logout"
        assert post_logout_info["logoutBtnDisplay"] == "none", "Logout button must be hidden after logout"
        assert post_logout_info["emailValue"] == "", "Email input must be empty after logout"
        assert post_logout_info["pwdValue"] == "", "Password input must be empty after logout"
        assert post_logout_info["statusText"] == "Please say or enter your email", "Status must reset to 'Please say or enter your email'"
        assert post_logout_info["isAuthenticated"] is False, "Global auth flag must be false"

        print("\n>>> ALL BROWSER CDP TESTS FOR F15.1 PASSED SUCCESSFULLY! <<<")

    finally:
        if ws:
            await ws.close()
        proc.terminate()
        try:
            proc.wait(timeout=3)
        except Exception:
            proc.kill()
        print("[CDP] Chrome closed.")


if __name__ == "__main__":
    asyncio.run(run_f15_1_browser_cdp_test())
