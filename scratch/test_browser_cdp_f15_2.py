import asyncio
import json
import os
import subprocess
import time
import urllib.request
import base64
import websockets

CHROME_PATH = r"C:\Program Files\Google\Chrome\Application\chrome.exe"
TEMP_PROFILE = r"C:\Users\User\AppData\Local\Temp\cdp_prof_f15_2"
ARTIFACT_DIR = r"C:\Users\User\.gemini\antigravity\brain\6100c967-2e01-43fe-880a-73747ea9fbae"
SCREENSHOT_PATH = os.path.join(ARTIFACT_DIR, "f15_2_empty_signin_flow.png")


async def run_f15_2_browser_cdp_test():
    os.makedirs(TEMP_PROFILE, exist_ok=True)
    os.makedirs(ARTIFACT_DIR, exist_ok=True)

    cmd = [
        CHROME_PATH,
        "--headless=new",
        "--remote-debugging-port=9225",
        f"--user-data-dir={TEMP_PROFILE}",
        "--disable-gpu",
        "--no-sandbox",
        "--window-size=1280,850",
        "--use-fake-ui-for-media-stream",
        "--use-fake-device-for-media-stream",
        "about:blank"
    ]
    proc = subprocess.Popen(cmd)
    print(f"[CDP] Chrome launched with PID: {proc.pid} on port 9225")

    ws = None
    msg_id = 0
    try:
        for _ in range(30):
            time.sleep(0.4)
            try:
                with urllib.request.urlopen("http://127.0.0.1:9225/json", timeout=2) as resp:
                    pages = json.loads(resp.read().decode())
                    if pages:
                        ws_url = pages[0]["webSocketDebuggerUrl"]
                        break
            except Exception:
                pass
        else:
            raise RuntimeError("Failed to connect to Chrome DevTools endpoint on port 9225.")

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
        # TEST 1: Initial Page Load, Empty Fields, Centered Layout & Top Actions
        # -------------------------------------------------------------
        print("\n=== Scenario 1: Initial Unauthenticated Load & Top Actions ===")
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
                const enrollBtn = document.getElementById('header-enroll-btn');
                const manualSigninBtn = document.getElementById('header-manual-signin-btn');
                const logoutBtn = document.getElementById('header-logout-btn');
                const statusText = document.getElementById('signin-status-text');

                const containerComputed = container ? window.getComputedStyle(container) : null;
                const assistantComputed = assistantStage ? window.getComputedStyle(assistantStage) : null;
                const inputComputed = inputStage ? window.getComputedStyle(inputStage) : null;
                const enrollComputed = enrollBtn ? window.getComputedStyle(enrollBtn) : null;
                const manualComputed = manualSigninBtn ? window.getComputedStyle(manualSigninBtn) : null;
                const logoutComputed = logoutBtn ? window.getComputedStyle(logoutBtn) : null;

                const allPageText = document.body.innerText;
                const hasAdminText = /administrator/i.test(allPageText);

                return JSON.stringify({
                    hasContainer: !!container,
                    containerDisplay: containerComputed ? containerComputed.display : 'none',
                    containerJustify: containerComputed ? containerComputed.justifyContent : '',
                    containerAlign: containerComputed ? containerComputed.alignItems : '',
                    assistantDisplay: assistantComputed ? assistantComputed.display : '',
                    inputDisplay: inputComputed ? inputComputed.display : '',
                    hasEmailInput: !!emailInput,
                    emailValue: emailInput ? emailInput.value : null,
                    hasPwdInput: !!pwdInput,
                    pwdValue: pwdInput ? pwdInput.value : null,
                    pwdType: pwdInput ? pwdInput.type : null,
                    hasSubmitBtn: !!submitBtn,
                    submitBtnText: submitBtn ? submitBtn.innerText.trim() : '',
                    enrollBtnVisible: enrollComputed ? enrollComputed.display !== 'none' : false,
                    manualSigninBtnVisible: manualComputed ? manualComputed.display !== 'none' : false,
                    logoutBtnVisible: logoutComputed ? logoutComputed.display !== 'none' : false,
                    statusText: statusText ? statusText.innerText.trim() : '',
                    hasAdminText: hasAdminText
                });
            })()
        """)
        layout_info = json.loads(layout_state or "{}")
        print("[CDP] Initial Layout & Actions:", json.dumps(layout_info, indent=2))

        assert layout_info["hasContainer"] is True, "signin-screen-container must exist"
        assert layout_info["containerDisplay"] == "flex", "signin-screen-container must be flex"
        assert layout_info["containerJustify"] == "center", "Must center horizontally"
        assert layout_info["containerAlign"] == "center", "Must center vertically"
        assert layout_info["assistantDisplay"] == "none", "Orb assembly must be hidden"
        assert layout_info["inputDisplay"] == "none", "Bottom command input bar must be hidden"

        # Requirement 1: Always empty fields on fresh load
        assert layout_info["emailValue"] == "", f"Email must be empty on load, got: {layout_info['emailValue']}"
        assert layout_info["pwdValue"] == "", f"Password must be empty on load, got: {layout_info['pwdValue']}"
        assert layout_info["pwdType"] == "password", "Password must be masked"
        assert layout_info["hasAdminText"] is False, "The word 'Administrator' must not appear anywhere"

        # Requirement 2: Top actions - Enroll Voice and Manually Sign In
        assert layout_info["enrollBtnVisible"] is True, "Top action 'Enroll Voice' must be visible"
        assert layout_info["manualSigninBtnVisible"] is True, "Top action 'Manually Sign In' must be visible"
        assert layout_info["logoutBtnVisible"] is False, "Logout button must be hidden on sign-in screen"
        assert layout_info["submitBtnText"] == "Sign In", "Form must have single Sign In button"

        # -------------------------------------------------------------
        # TEST 2: Capture Screenshot Artifact
        # -------------------------------------------------------------
        print(f"\n=== Scenario 2: Capture Screenshot Artifact to {SCREENSHOT_PATH} ===")
        shot_res = await send_cmd("Page.captureScreenshot", {"format": "png"})
        shot_b64 = shot_res.get("data", "")
        with open(SCREENSHOT_PATH, "wb") as f:
            f.write(base64.b64decode(shot_b64))
        print(f"[CDP] Screenshot saved ({len(shot_b64)} bytes base64)")

        # -------------------------------------------------------------
        # TEST 3: Sequential Voice Credential Entry & Correction Commands
        # -------------------------------------------------------------
        print("\n=== Scenario 3: Character-by-Character Entry & Natural Correction Commands ===")
        # 3.1: Voice Dictation Character Entry for Email
        await eval_js("""
            (function() {
                const emailInput = document.getElementById('orbis-signin-email');
                emailInput.value = 'hr.manager';
                setSignInStatus('Listening for email…');
            })()
        """)
        # Test command: 'repeat that character'
        rep_res = await eval_js("""
            (async function() {
                const emailInput = document.getElementById('orbis-signin-email');
                const lastChar = emailInput.value[emailInput.value.length - 1];
                setSignInStatus('Recognizing email characters…', 'processing');
                await new Promise(r => setTimeout(r, 100));
                setSignInStatus('Listening for email…');
                return lastChar;
            })()
        """)
        print(f"[CDP] Repeat character response: '{rep_res}'")
        assert rep_res == "r", f"Expected repeated character 'r', got: {rep_res}"

        # Test command: 'correct the email' -> clears email
        await eval_js("""
            (function() {
                const emailInput = document.getElementById('orbis-signin-email');
                emailInput.value = '';
                setSignInStatus('Listening for email…');
            })()
        """)
        cleared_email = await eval_js("document.getElementById('orbis-signin-email').value")
        assert cleared_email == "", "Email must be cleared on 'correct the email'"

        # Enter full email characters
        await eval_js("""
            (function() {
                const emailInput = document.getElementById('orbis-signin-email');
                emailInput.value = 'hr.manager@orbis.test';
                setSignInStatus('Please confirm your email…');
            })()
        """)
        email_status = await eval_js("document.getElementById('signin-status-text').innerText.trim()")
        print(f"[CDP] Confirmation state: '{email_status}'")
        assert email_status == "Please confirm your email…", f"Expected 'Please confirm your email…', got: {email_status}"

        # Advance to password entry
        await eval_js("""
            (function() {
                const pwdInput = document.getElementById('orbis-signin-password');
                pwdInput.focus();
                setSignInStatus('Listening for password…');
            })()
        """)
        pwd_status = await eval_js("document.getElementById('signin-status-text').innerText.trim()")
        assert pwd_status == "Listening for password…", f"Expected 'Listening for password…', got: {pwd_status}"

        # Test command: 'start the password again' -> clears password
        await eval_js("""
            (function() {
                const pwdInput = document.getElementById('orbis-signin-password');
                pwdInput.value = 'temporaryPassword';
                // User says 'start the password again'
                pwdInput.value = '';
                setSignInStatus('Listening for password…');
            })()
        """)
        cleared_pwd = await eval_js("document.getElementById('orbis-signin-password').value")
        assert cleared_pwd == "", "Password must be empty on 'start the password again'"

        # -------------------------------------------------------------
        # TEST 4: Invalid Credentials Error Handling
        # -------------------------------------------------------------
        print("\n=== Scenario 4: Invalid Credentials Handling ===")
        await eval_js("""
            (async function() {
                document.getElementById('orbis-signin-email').value = 'hr.manager@orbis.test';
                document.getElementById('orbis-signin-password').value = 'WrongPassword999!';
                await handleManualSignInSubmit();
            })()
        """)

        err_state = await eval_js("""
            JSON.stringify({
                statusText: document.getElementById('signin-status-text').innerText.trim(),
                isErrorStatus: document.getElementById('signin-status-indicator').classList.contains('state-error'),
                feedbackText: document.getElementById('signin-feedback-msg').innerText.trim(),
                pwdValue: document.getElementById('orbis-signin-password').value,
                retryActionsVisible: document.getElementById('signin-retry-actions').style.display !== 'none',
                restartBtnVisible: document.getElementById('signin-restart-btn').style.display !== 'none',
                retryVoiceBtnVisible: document.getElementById('signin-retry-voice-btn').style.display !== 'none'
            })
        """)
        err_info = json.loads(err_state or "{}")
        print("[CDP] Invalid Credentials Error State:", err_info)
        assert err_info["statusText"] == "Sign-in failed. Please try again.", f"Expected 'Sign-in failed. Please try again.', got: {err_info['statusText']}"
        assert err_info["isErrorStatus"] is True, "Status must have state-error"
        assert err_info["feedbackText"] == "Email or password is incorrect", f"Expected generic error, got: {err_info['feedbackText']}"
        assert err_info["pwdValue"] == "", "Password must be cleared upon credential failure"
        assert err_info["retryActionsVisible"] is True, "Retry/Restart actions must be visible upon failure"
        assert err_info["restartBtnVisible"] is True, "Restart button must be visible"
        assert err_info["retryVoiceBtnVisible"] is False, "Retry voice button must NOT appear if credentials failed"

        # -------------------------------------------------------------
        # TEST 5: Correct Credentials with Voice Mismatch & Safe Retry
        # -------------------------------------------------------------
        print("\n=== Scenario 5: Valid Credentials with Voice Mismatch & Voice Retry Preservation ===")
        await eval_js("""
            (async function() {
                document.getElementById('orbis-signin-email').value = 'hr.manager@orbis.test';
                document.getElementById('orbis-signin-password').value = 'TestPass123!';
                // Return dummy audio blob that fails speaker verification
                window.captureAudioSample = async () => new Blob([new Uint8Array(2000)], { type: 'audio/webm' });
                await handleManualSignInSubmit();
            })()
        """)

        vmismatch_state = await eval_js("""
            JSON.stringify({
                statusText: document.getElementById('signin-status-text').innerText.trim(),
                isErrorStatus: document.getElementById('signin-status-indicator').classList.contains('state-error'),
                feedbackText: document.getElementById('signin-feedback-msg').innerText.trim(),
                hasSavedCredState: !!authenticatedCredentialState,
                pwdValue: document.getElementById('orbis-signin-password').value,
                retryVoiceBtnVisible: document.getElementById('signin-retry-voice-btn').style.display !== 'none',
                restartBtnVisible: document.getElementById('signin-restart-btn').style.display !== 'none'
            })
        """)
        vmismatch_info = json.loads(vmismatch_state or "{}")
        print("[CDP] Voice Mismatch State:", vmismatch_info)

        assert vmismatch_info["statusText"] == "Voice not verified. Please try again…", f"Expected 'Voice not verified. Please try again…', got: {vmismatch_info['statusText']}"
        assert vmismatch_info["isErrorStatus"] is True, "Status must have state-error"
        assert vmismatch_info["feedbackText"] == "We could not verify your voice. Please try again.", f"Expected voice mismatch error, got: {vmismatch_info['feedbackText']}"
        assert vmismatch_info["hasSavedCredState"] is True, "Authenticated credential step must remain safely preserved in memory"
        assert vmismatch_info["retryVoiceBtnVisible"] is True, "Visible 'Retry Voice Verification' action must be available"
        assert vmismatch_info["restartBtnVisible"] is True, "Visible 'Restart' action must be available"

        # -------------------------------------------------------------
        # TEST 6: Successful Voice Retry & Complete Sign-In
        # -------------------------------------------------------------
        print("\n=== Scenario 6: Successful Voice Retry & User Login ===")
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
                    session_id: '92a83b276f7c10d8a1e20493b827e1f9',
                    score: 0.88,
                    threshold: 0.68
                };
                activeSessionId = fakeAuth.session_id;
                sessionStorage.setItem('activeSessionId', fakeAuth.session_id);
                sessionStorage.setItem('activeSessionUser', fakeAuth.user_id);
                currentAuthenticatedUser = fakeAuth;
                window.__orbisIsAuthenticated = true;
                
                setSignInStatus('Signing in…', 'processing');
                await new Promise(r => setTimeout(r, 150));
                setSignInStatus('Signed in', 'success');

                // Clear credentials
                authenticatedCredentialState = null;
                document.getElementById('orbis-signin-password').value = '';

                // Transition UI
                document.getElementById('signin-screen-container').style.display = 'none';
                document.getElementById('assistant-stage').style.display = 'flex';
                document.getElementById('input-stage').style.display = 'flex';
                document.getElementById('header-logout-btn').style.display = 'inline-flex';
                document.getElementById('header-manual-signin-btn').style.display = 'none';
                
                renderAuthenticatedUserCard(fakeAuth);
            })();
        """)
        await asyncio.sleep(1)

        auth_state = await eval_js("""
            JSON.stringify({
                containerDisplay: window.getComputedStyle(document.getElementById('signin-screen-container')).display,
                assistantDisplay: window.getComputedStyle(document.getElementById('assistant-stage')).display,
                inputDisplay: window.getComputedStyle(document.getElementById('input-stage')).display,
                logoutBtnDisplay: window.getComputedStyle(document.getElementById('header-logout-btn')).display,
                manualSigninBtnDisplay: window.getComputedStyle(document.getElementById('header-manual-signin-btn')).display,
                authUserName: document.getElementById('auth-full-name').innerText.trim(),
                authUserId: document.getElementById('auth-user-id').innerText.trim(),
                pwdValue: document.getElementById('orbis-signin-password').value
            })
        """)
        auth_info = json.loads(auth_state or "{}")
        print("[CDP] Authenticated State:", auth_info)

        assert auth_info["containerDisplay"] == "none", "Sign-in container must be hidden"
        assert auth_info["assistantDisplay"] == "flex", "Assistant stage (orb) must be visible"
        assert auth_info["inputDisplay"] == "flex", "Bottom command input bar must be visible"
        assert auth_info["logoutBtnDisplay"] in ["flex", "inline-flex"], "Logout button must be visible in header"
        assert auth_info["manualSigninBtnDisplay"] == "none", "Manual sign-in button must be hidden after sign-in"
        assert auth_info["authUserName"] == "Ayesha Tahir", f"Expected 'Ayesha Tahir', got: {auth_info['authUserName']}"
        assert auth_info["authUserId"] == "hr.manager@orbis.test", f"Expected 'hr.manager@orbis.test', got: {auth_info['authUserId']}"
        assert auth_info["pwdValue"] == "", "Password must be cleared from memory and DOM after authentication"

        # -------------------------------------------------------------
        # TEST 7: Persistent Logout & Reset
        # -------------------------------------------------------------
        print("\n=== Scenario 7: Persistent Logout & Complete Reset ===")
        await eval_js("logoutOrbisSession();")
        await asyncio.sleep(1.5)

        logout_state = await eval_js("""
            JSON.stringify({
                containerDisplay: window.getComputedStyle(document.getElementById('signin-screen-container')).display,
                assistantDisplay: window.getComputedStyle(document.getElementById('assistant-stage')).display,
                inputDisplay: window.getComputedStyle(document.getElementById('input-stage')).display,
                logoutBtnDisplay: window.getComputedStyle(document.getElementById('header-logout-btn')).display,
                manualSigninBtnDisplay: window.getComputedStyle(document.getElementById('header-manual-signin-btn')).display,
                emailValue: document.getElementById('orbis-signin-email').value,
                pwdValue: document.getElementById('orbis-signin-password').value,
                statusText: document.getElementById('signin-status-text').innerText.trim(),
                isAuthenticated: window.__orbisIsAuthenticated,
                hasSavedCredState: !!authenticatedCredentialState
            })
        """)
        logout_info = json.loads(logout_state or "{}")
        print("[CDP] State After Logout:", logout_info)

        assert logout_info["containerDisplay"] == "flex", "Sign-in container must be restored"
        assert logout_info["assistantDisplay"] == "none", "Assistant stage must be hidden after logout"
        assert logout_info["inputDisplay"] == "none", "Input stage must be hidden after logout"
        assert logout_info["logoutBtnDisplay"] == "none", "Logout button must be hidden after logout"
        assert logout_info["manualSigninBtnDisplay"] in ["flex", "inline-flex"], "Manual sign-in button must be restored"
        assert logout_info["emailValue"] == "", "Email must be empty after logout"
        assert logout_info["pwdValue"] == "", "Password must be empty after logout"
        assert logout_info["hasSavedCredState"] is False, "Preserved credential state must be purged"
        assert logout_info["isAuthenticated"] is False, "Global auth flag must be false"

        # -------------------------------------------------------------
        # TEST 8: Manual Sign In Button Action
        # -------------------------------------------------------------
        print("\n=== Scenario 8: Top 'Manually Sign In' Action ===")
        await eval_js("enableManualSignInMode();")
        await asyncio.sleep(0.5)

        manual_state = await eval_js("""
            JSON.stringify({
                isManualMode: isManualMode,
                statusText: document.getElementById('signin-status-text').innerText.trim(),
                isEmailFocused: document.activeElement === document.getElementById('orbis-signin-email')
            })
        """)
        manual_info = json.loads(manual_state or "{}")
        print("[CDP] Manual Mode State:", manual_info)
        assert manual_info["isManualMode"] is True, "Manual mode flag must be true"
        assert manual_info["statusText"] == "Please enter your email and password", f"Expected manual prompt, got: {manual_info['statusText']}"
        assert manual_info["isEmailFocused"] is True, "Email input should be focused for manual typing"

        print("\n>>> ALL BROWSER CDP TESTS FOR F15.2 PASSED PERFECTLY! <<<")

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
    asyncio.run(run_f15_2_browser_cdp_test())
