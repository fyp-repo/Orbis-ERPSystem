"""
Step 32: Setup Orbis Pre-Login Portal Foundation (Step 3A, 3B, 3C Complete Rework)
==================================================================================
Orbis Car Manufacturing (Pvt.) Ltd.

Fully functional Layer 1, Layer 2, Layer 3, and Layer 4 implementation:
- Layer 1: Real-time Audio-Reactive Web Audio API Waveform inside the Luminous Orb
- Layer 2: Automatic Hands-free Wake-Word Spotting ("Orbis") without mouse clicks
           Voice activity detection + 10-Second Silence Confirmation with Auto-Reset on Resumed Speech
           Dedicated Voice Email Dictation with local faster-whisper transcription
           Female TTS (en-US-AriaNeural via Edge-TTS)
- Layer 3: SpeechBrain ECAPA-TDNN (192-dim neural embeddings) for genuine voice biometrics
           5-Sample Enrollment & Intra-Speaker Consistency Scoring
- Layer 4: Genuine ERPNext Authenticated Session Establishment (Frappe sid)
           Strict identity mapping with existing ERPNext accounts
"""

import os
import frappe
from pathlib import Path

CONTAINER_WWW_DIR = Path("/home/frappe/frappe-bench/apps/erpnext/erpnext/www")

ORBIS_PY_CONTENT = r'''import frappe
from frappe import _

no_cache = 1

def get_context(context):
    context.no_cache = 1
    user = frappe.session.user
    is_authenticated = bool(user and user != "Guest")
    
    context.is_authenticated = is_authenticated
    context.user = user
    
    if is_authenticated:
        context.session_id = getattr(frappe.session, 'sid', '')
        context.user_fullname = frappe.utils.get_fullname(user) or user
        roles = frappe.get_roles(user)
        display_roles = [r for r in roles if r not in ["All", "Guest", "Blogger", "Customer", "Supplier"]]
        context.user_roles = display_roles[:3] if display_roles else ["User"]
        context.voice_admin = user == "Administrator" or "System Manager" in frappe.get_roles(user)
    else:
        context.session_id = ""
        context.user_fullname = None
        context.user_roles = []
        context.voice_admin = False
    
    context.app_name = "Orbis ERP | Orbis Car Manufacturing (Pvt.) Ltd."
    context.title = "OrbisERP"
    context.csrf_token = frappe.sessions.get_csrf_token()
    return context
'''

ORBIS_API_CONTENT = r'''import frappe
from frappe.sessions import Session

@frappe.whitelist()
def restore_user_session(user_id):
    if frappe.session.user != 'Administrator':
        frappe.throw('Unauthorized. Administrator token required.')
    
    user_info = frappe.db.get_value('User', user_id, ['name', 'enabled', 'full_name'], as_dict=True)
    if not user_info:
        user_info = frappe.db.get_value('User', {'email': user_id}, ['name', 'enabled', 'full_name'], as_dict=True)
    if not user_info:
        frappe.throw(f'User {user_id} not found.')
    if not user_info.enabled:
        frappe.throw(f'User {user_id} is disabled.')
    
    canonical_user = user_info.name
    full_name = user_info.full_name or canonical_user
    
    frappe.local.form_dict = frappe._dict({'sid': 'orbis_voice_session'})
    sess = Session(user=canonical_user, resume=False, full_name=full_name)
    frappe.db.commit()
    return {'success': True, 'user_id': canonical_user, 'session_id': sess.sid, 'full_name': full_name}

@frappe.whitelist()
def check_read_permissions(doctypes):
    """Evaluate read access using the identity bound to this real Frappe session."""
    if not frappe.session.user or frappe.session.user == 'Guest':
        frappe.throw('Authenticated ERPNext session required.')
    if isinstance(doctypes, str):
        import json
        doctypes = json.loads(doctypes)
    permissions = {}
    for doctype in doctypes or []:
        try:
            permissions[str(doctype)] = bool(frappe.has_permission(str(doctype), ptype='read'))
        except Exception:
            permissions[str(doctype)] = False
    return {'user': frappe.session.user, 'permissions': permissions}
'''

ORBIS_HTML_CONTENT = r'''<html lang="en">

<head>
  <meta charset="UTF-8">
  <meta name="viewport" content="width=device-width, initial-scale=1.0, viewport-fit=cover">
  <title>{{ title or "Orbis ERP" }}</title>
  <link rel="shortcut icon" href="/assets/erpnext/images/erpnext-favicon.svg" type="image/x-icon">
  <style>
    :root {
      --bg-midnight: #02060D;
      --sky-blue: #70CCFF;
      --pale-cyan: #9FDDFF;
      --icy-white: #E0F2FE;
      --highlight-white: #F3FBFF;
      --muted-text: #728A9C;
      --glass-navy: rgba(5, 15, 30, 0.78);
      --glass-border: rgba(40, 95, 145, 0.35);
      --success-cyan: #22d3ee;
      --warning-amber: #f59e0b;
      --error-red: #ef4444;
    }

    * {
      box-sizing: border-box;
      margin: 0;
      padding: 0;
      -webkit-font-smoothing: antialiased;
      -moz-osx-font-smoothing: grayscale;
    }

    html,
    body {
      width: 100%;
      height: 100%;
      min-height: 100vh;
      overflow-x: hidden;
      background-color: var(--bg-midnight);
      color: var(--icy-white);
      font-family: -apple-system, BlinkMacSystemFont, "Segoe UI", Roboto, "Helvetica Neue", Arial, sans-serif;
    }

    /* Cosmic dark space background */
    body {
      position: relative;
      display: flex;
      flex-direction: column;
      justify-content: space-between;
      align-items: center;
      background:
        radial-gradient(circle at 50% 48%, rgba(25, 110, 180, 0.28) 0%, rgba(4, 22, 45, 0.72) 42%, var(--bg-midnight) 84%),
        radial-gradient(circle at 15% 15%, rgba(22, 139, 208, 0.06) 0%, transparent 40%),
        radial-gradient(circle at 85% 85%, rgba(7, 85, 139, 0.08) 0%, transparent 45%);
      padding: max(24px, env(safe-area-inset-top)) max(28px, env(safe-area-inset-right)) max(28px, env(safe-area-inset-bottom)) max(28px, env(safe-area-inset-left));
    }

    #space-particles {
      position: fixed;
      top: 0;
      left: 0;
      width: 100%;
      height: 100%;
      pointer-events: none;
      z-index: 1;
    }

    /* Header Bar */
    .header-bar {
      position: relative;
      z-index: 20;
      width: 100%;
      display: flex;
      justify-content: space-between;
      align-items: center;
    }

    .wordmark-wrap {
      text-decoration: none;
      display: inline-flex;
      align-items: center;
      user-select: none;
    }

    .wordmark-svg {
      display: block;
      height: clamp(34px, 4vw, 44px);
      width: auto;
      overflow: visible;
    }

    .title-star {
      filter: drop-shadow(0 0 4px #70CCFF);
      animation: titleStarTwinkle 4s ease-in-out infinite alternate;
    }

    @keyframes titleStarTwinkle {
      0% {
        opacity: 0.6;
        transform: scale(0.9);
      }

      100% {
        opacity: 1;
        transform: scale(1.2);
      }
    }

    .svg-orbis-text {
      font-family: -apple-system, BlinkMacSystemFont, "Segoe UI", Roboto, "Helvetica Neue", Arial, sans-serif;
      font-size: 34px;
      font-weight: 500;
      letter-spacing: 4px;
      fill: rgba(4, 18, 36, 0.12);
      stroke: url(#neonWaveGrad);
      stroke-width: 1.4px;
      stroke-linejoin: round;
      paint-order: stroke fill;
      filter: drop-shadow(0 0 3px rgba(112, 204, 255, 0.95)) drop-shadow(0 0 10px rgba(45, 155, 230, 0.75)) drop-shadow(0 0 22px rgba(22, 139, 208, 0.45));
      animation: orbisGlowBreathe 8s ease-in-out infinite alternate;
    }

    @keyframes orbisGlowBreathe {
      0% {
        filter: drop-shadow(0 0 3px rgba(112, 204, 255, 0.95)) drop-shadow(0 0 10px rgba(45, 155, 230, 0.75)) drop-shadow(0 0 22px rgba(22, 139, 208, 0.45));
      }

      100% {
        filter: drop-shadow(0 0 5px rgba(200, 240, 255, 1)) drop-shadow(0 0 14px rgba(70, 185, 255, 0.9)) drop-shadow(0 0 28px rgba(30, 150, 225, 0.6));
      }
    }

    .svg-erp-text {
      font-family: "Playfair Display", "Cormorant Garamond", Georgia, "Times New Roman", serif;
      font-size: 24px;
      font-style: italic;
      font-weight: 500;
      fill: #B5EAFF;
      letter-spacing: 1px;
      filter: drop-shadow(0 0 8px rgba(112, 204, 255, 0.75)) drop-shadow(0 0 18px rgba(35, 145, 225, 0.4));
    }

    .top-controls {
      display: flex;
      align-items: center;
      gap: 10px;
    }

    .glass-nav-btn {
      display: inline-flex;
      align-items: center;
      gap: 8px;
      background: rgba(5, 18, 38, 0.72);
      border: 1px solid rgba(112, 204, 255, 0.28);
      border-radius: 9999px;
      padding: 8px 18px;
      color: var(--icy-white);
      font-size: 13px;
      font-weight: 500;
      text-decoration: none;
      backdrop-filter: blur(14px);
      -webkit-backdrop-filter: blur(14px);
      transition: all 0.25s ease;
      box-shadow: 0 4px 14px rgba(0, 0, 0, 0.4);
      cursor: pointer;
    }

    .glass-nav-btn:hover {
      color: #ffffff;
      border-color: rgba(112, 204, 255, 0.65);
      box-shadow: 0 0 18px rgba(32, 144, 224, 0.4);
      transform: translateY(-1px);
    }

    .glass-nav-btn.enroll-btn {
      border-color: rgba(34, 211, 238, 0.45);
      color: #7dd3fc;
    }

    .glass-nav-btn.enroll-btn:hover {
      border-color: #38bdf8;
      box-shadow: 0 0 18px rgba(56, 189, 248, 0.5);
    }

    .glass-nav-btn.logout-btn {
      color: #94a3b8;
      border-color: rgba(148, 163, 184, 0.22);
    }

    .glass-nav-btn.logout-btn:hover {
      color: #f87171;
      border-color: rgba(248, 113, 113, 0.4);
      box-shadow: 0 0 14px rgba(239, 68, 68, 0.25);
    }

    /* Central Floating Orb Stage */
    .assistant-stage {
      position: relative;
      z-index: 10;
      display: flex;
      flex-direction: column;
      align-items: center;
      justify-content: center;
      width: 100%;
      margin: auto 0;
      padding: 10px 0;
    }

    .orb-floating-assembly {
      position: relative;
      display: flex;
      flex-direction: column;
      align-items: center;
      justify-content: center;
      animation: orbLevitate 6s ease-in-out infinite;
    }

    @keyframes orbLevitate {
      0% {
        transform: translateY(0px);
      }

      50% {
        transform: translateY(-16px);
      }

      100% {
        transform: translateY(0px);
      }
    }

    .orb-scene {
      position: relative;
      width: clamp(340px, 44vw, 540px);
      height: clamp(340px, 44vw, 540px);
      display: flex;
      align-items: center;
      justify-content: center;
    }

    .orb-halo {
      position: absolute;
      width: clamp(380px, 48vw, 580px);
      height: clamp(380px, 48vw, 580px);
      border-radius: 50%;
      background: radial-gradient(circle, rgba(65, 165, 230, 0.38) 0%, rgba(30, 105, 175, 0.25) 36%, rgba(10, 45, 80, 0.12) 60%, transparent 74%);
      filter: blur(52px);
      pointer-events: none;
      z-index: 1;
      animation: haloBreath 8s ease-in-out infinite alternate;
    }

    @keyframes haloBreath {
      0% {
        transform: scale(0.96);
        opacity: 0.85;
      }

      100% {
        transform: scale(1.04);
        opacity: 1.0;
      }
    }

    .concentric-ring {
      position: absolute;
      border-radius: 50%;
      pointer-events: none;
      z-index: 3;
    }

    .c-ring-1 {
      width: clamp(270px, 34vw, 420px);
      height: clamp(270px, 34vw, 420px);
      border: 1px solid rgba(75, 175, 235, 0.42);
      box-shadow: 0 0 10px rgba(45, 145, 215, 0.25);
      animation: ringSlowRotate 130s linear infinite;
    }

    .c-ring-2 {
      width: clamp(340px, 43vw, 530px);
      height: clamp(340px, 43vw, 530px);
      border: 1px solid rgba(55, 140, 205, 0.3);
      box-shadow: 0 0 12px rgba(35, 120, 185, 0.18);
      animation: ringSlowRotate 180s linear infinite reverse;
    }

    .c-ring-3 {
      width: clamp(400px, 51vw, 620px);
      height: clamp(400px, 51vw, 620px);
      border: 0.75px solid rgba(35, 105, 165, 0.22);
      animation: ringSlowRotate 240s linear infinite;
    }

    @keyframes ringSlowRotate {
      from {
        transform: rotate(0deg);
      }

      to {
        transform: rotate(360deg);
      }
    }

    /* Luminous Volumetric Blue Energy Sphere */
    .orb-body {
      position: relative;
      width: clamp(230px, 30vw, 340px);
      height: clamp(230px, 30vw, 340px);
      border-radius: 50%;
      background: radial-gradient(circle at 50% 50%, #164875 0%, #0c3359 55%, #051e36 82%, #021120 100%);
      box-shadow:
        0 0 65px rgba(55, 165, 235, 0.45),
        0 0 130px rgba(25, 105, 180, 0.35),
        0 0 210px rgba(10, 50, 95, 0.25),
        inset 0 0 45px rgba(4, 18, 36, 0.85),
        inset 0 0 16px rgba(110, 195, 245, 0.35);
      overflow: hidden;
      z-index: 5;
      cursor: pointer;
      transition: transform 0.3s ease, box-shadow 0.4s ease;
    }

    .orb-body:hover {
      box-shadow:
        0 0 85px rgba(85, 195, 255, 0.65),
        0 0 160px rgba(45, 145, 225, 0.5),
        inset 0 0 45px rgba(4, 18, 36, 0.85),
        inset 0 0 24px rgba(150, 220, 255, 0.55);
    }

    .orb-core-glow {
      position: absolute;
      top: 25%;
      left: 18%;
      width: 64%;
      height: 64%;
      border-radius: 50%;
      background: radial-gradient(circle at 50% 50%, rgba(72, 173, 217, 0.95) 0%, rgba(45, 150, 215, 0.85) 35%, rgba(20, 95, 165, 0.5) 65%, transparent 85%);
      filter: blur(18px);
      pointer-events: none;
      z-index: 2;
      animation: corePulse 7s ease-in-out infinite alternate;
    }

    @keyframes corePulse {
      0% {
        transform: scale(0.96) translate(0, 0);
        opacity: 0.88;
      }

      50% {
        transform: scale(1.04) translate(2px, -3px);
        opacity: 1.0;
      }

      100% {
        transform: scale(0.98) translate(-2px, 2px);
        opacity: 0.92;
      }
    }

    .orb-energy-cloud-1 {
      position: absolute;
      top: -10%;
      left: -10%;
      width: 120%;
      height: 120%;
      border-radius: 50%;
      background: radial-gradient(circle at 45% 55%, rgba(65, 175, 235, 0.75) 0%, rgba(35, 130, 205, 0.5) 40%, rgba(15, 75, 140, 0.25) 65%, transparent 80%);
      filter: blur(20px);
      mix-blend-mode: screen;
      pointer-events: none;
      z-index: 3;
      animation: cloudSwirl1 13s ease-in-out infinite alternate;
    }

    @keyframes cloudSwirl1 {
      0% {
        transform: rotate(0deg) scale(1);
      }

      50% {
        transform: rotate(18deg) scale(1.06);
      }

      100% {
        transform: rotate(-15deg) scale(0.97);
      }
    }

    .orb-energy-cloud-2 {
      position: absolute;
      top: 5%;
      left: 10%;
      width: 100%;
      height: 100%;
      border-radius: 50%;
      background: radial-gradient(circle at 60% 45%, rgba(55, 165, 230, 0.65) 0%, rgba(25, 105, 175, 0.45) 45%, transparent 75%);
      filter: blur(22px);
      mix-blend-mode: screen;
      pointer-events: none;
      z-index: 3;
      animation: cloudSwirl2 17s ease-in-out infinite alternate;
    }

    @keyframes cloudSwirl2 {
      0% {
        transform: rotate(0deg) scale(0.98);
      }

      50% {
        transform: rotate(-22deg) scale(1.05);
      }

      100% {
        transform: rotate(16deg) scale(1.01);
      }
    }

    .orb-depth-shadow {
      position: absolute;
      top: 15%;
      right: -6%;
      width: 52%;
      height: 72%;
      border-radius: 50%;
      background: radial-gradient(ellipse at 75% 50%, rgba(4, 20, 42, 0.65) 0%, rgba(7, 32, 60, 0.42) 42%, transparent 74%);
      filter: blur(14px);
      pointer-events: none;
      z-index: 4;
      animation: depthBreathe 10s ease-in-out infinite alternate;
    }

    @keyframes depthBreathe {
      0% {
        opacity: 0.8;
      }

      100% {
        opacity: 0.95;
      }
    }

    .orb-highlight-cloud {
      position: absolute;
      top: 10%;
      left: 16%;
      width: 48%;
      height: 38%;
      border-radius: 50%;
      background: radial-gradient(ellipse at 46% 42%, rgba(225, 242, 255, 0.82) 0%, rgba(135, 195, 235, 0.55) 38%, rgba(55, 135, 195, 0.2) 68%, transparent 85%);
      filter: blur(12px);
      pointer-events: none;
      z-index: 4;
      animation: highlightDrift 9s ease-in-out infinite alternate;
    }

    @keyframes highlightDrift {
      0% {
        transform: translate(0, 0) scale(1);
        opacity: 0.85;
      }

      50% {
        transform: translate(3px, -3px) scale(1.04);
        opacity: 0.98;
      }

      100% {
        transform: translate(-2px, 2px) scale(0.97);
        opacity: 0.88;
      }
    }

    .orb-center-highlight {
      position: absolute;
      top: 42%;
      left: 45%;
      width: 36%;
      height: 36%;
      border-radius: 50%;
      background: radial-gradient(circle at center, rgba(95, 205, 250, 0.65) 0%, rgba(45, 155, 225, 0.3) 45%, transparent 70%);
      filter: blur(15px);
      mix-blend-mode: screen;
      pointer-events: none;
      z-index: 4;
    }

    /* REAL-TIME AUDIO-REACTIVE CANVAS VISUALIZER */
    .orb-canvas-visualizer {
      position: absolute;
      inset: 0;
      width: 100%;
      height: 100%;
      border-radius: 50%;
      pointer-events: none;
      z-index: 6;
      mix-blend-mode: screen;
    }

    .orb-glass-rim {
      position: absolute;
      inset: 0;
      border-radius: 50%;
      background: radial-gradient(circle at 50% 50%, transparent 68%, rgba(10, 42, 75, 0.35) 80%, rgba(4, 18, 36, 0.75) 92%, rgba(2, 10, 22, 0.92) 100%);
      pointer-events: none;
      z-index: 7;
    }

    /* Orb Dynamic Glow States */
    .orb-body.state-idle {
      box-shadow:
        0 0 65px rgba(55, 165, 235, 0.45),
        0 0 130px rgba(25, 105, 180, 0.35),
        inset 0 0 45px rgba(4, 18, 36, 0.85);
    }

    .orb-body.state-wake-detected {
      box-shadow:
        0 0 120px rgba(112, 204, 255, 0.95),
        0 0 200px rgba(56, 189, 248, 0.85),
        inset 0 0 60px rgba(224, 242, 254, 0.8) !important;
      animation: wakePulse 0.5s ease-out 1 alternate !important;
    }

    @keyframes wakePulse {
      0% {
        transform: scale(1.0);
      }

      50% {
        transform: scale(1.1);
      }

      100% {
        transform: scale(1.03);
      }
    }

    .orb-body.state-command-listening {
      box-shadow:
        0 0 100px rgba(56, 189, 248, 0.9),
        0 0 185px rgba(14, 165, 233, 0.7),
        inset 0 0 50px rgba(255, 255, 255, 0.6) !important;
    }

    .orb-body.state-vad-countdown {
      box-shadow:
        0 0 85px rgba(147, 197, 253, 0.75),
        0 0 160px rgba(59, 130, 246, 0.55),
        inset 0 0 45px rgba(191, 219, 254, 0.45) !important;
    }

    .orb-body.state-transcribing {
      box-shadow:
        0 0 110px rgba(96, 165, 250, 0.85),
        0 0 190px rgba(37, 99, 235, 0.65),
        inset 0 0 50px rgba(147, 197, 253, 0.6) !important;
    }

    .orb-body.state-verifying {
      box-shadow:
        0 0 105px rgba(34, 211, 238, 0.85),
        0 0 185px rgba(6, 182, 212, 0.6),
        inset 0 0 45px rgba(165, 243, 252, 0.5) !important;
    }

    .orb-body.state-speaking {
      box-shadow:
        0 0 115px rgba(125, 211, 252, 0.9),
        0 0 195px rgba(14, 165, 233, 0.7),
        inset 0 0 50px rgba(240, 249, 255, 0.7) !important;
    }

    .orb-body.state-enrolling {
      box-shadow:
        0 0 115px rgba(34, 211, 238, 0.9),
        0 0 200px rgba(8, 145, 178, 0.75),
        inset 0 0 55px rgba(207, 250, 254, 0.65) !important;
    }

    .orb-body.state-authenticated {
      box-shadow:
        0 0 120px rgba(16, 185, 129, 0.95),
        0 0 210px rgba(5, 150, 105, 0.75),
        inset 0 0 55px rgba(209, 250, 229, 0.7) !important;
      animation: authPulse 2s ease-in-out infinite alternate !important;
    }

    @keyframes authPulse {
      0% {
        transform: scale(1.0);
      }

      100% {
        transform: scale(1.04);
      }
    }

    .orb-body.state-processing {
      box-shadow:
        0 0 110px rgba(96, 165, 250, 0.85),
        0 0 190px rgba(37, 99, 235, 0.65),
        inset 0 0 50px rgba(147, 197, 253, 0.6) !important;
    }

    .orb-body.state-error {
      box-shadow:
        0 0 110px rgba(239, 68, 68, 0.9),
        0 0 190px rgba(185, 28, 28, 0.7),
        inset 0 0 50px rgba(254, 202, 202, 0.55) !important;
    }

    /* Status Area */
    .status-area {
      margin-top: 18px;
      text-align: center;
      user-select: none;
      position: relative;
      z-index: 10;
      min-height: 52px;
      display: flex;
      flex-direction: column;
      align-items: center;
      justify-content: center;
    }

    .status-text {
      font-size: clamp(16px, 2vw, 20px);
      font-weight: 300;
      letter-spacing: 0.6px;
      color: var(--icy-white);
      text-shadow: 0 0 12px rgba(112, 204, 255, 0.45);
      transition: color 0.3s ease, text-shadow 0.3s ease;
      max-width: 760px;
      margin: 0 auto;
      line-height: 1.45;
    }

    .status-text.state-error {
      color: #fca5a5 !important;
      text-shadow: 0 0 14px rgba(239, 68, 68, 0.6) !important;
    }

    .status-subtext {
      font-size: 13px;
      color: var(--muted-text);
      margin-top: 4px;
      letter-spacing: 0.4px;
    }

    /* Mic Onboarding Banner */
    .mic-onboarding-banner {
      display: inline-flex;
      align-items: center;
      gap: 10px;
      margin-top: 12px;
      padding: 8px 18px;
      border-radius: 9999px;
      background: rgba(14, 116, 144, 0.45);
      border: 1px solid rgba(34, 211, 238, 0.55);
      color: #7dd3fc;
      font-size: 13px;
      font-weight: 500;
      cursor: pointer;
      box-shadow: 0 0 20px rgba(34, 211, 238, 0.35);
      transition: all 0.25s ease;
      animation: pulseBanner 2.5s infinite alternate;
    }

    @keyframes pulseBanner {
      0% {
        transform: scale(0.98);
        box-shadow: 0 0 10px rgba(34, 211, 238, 0.2);
      }

      100% {
        transform: scale(1.02);
        box-shadow: 0 0 25px rgba(34, 211, 238, 0.5);
      }
    }

    .mic-onboarding-banner:hover {
      background: rgba(14, 116, 144, 0.7);
      border-color: #38bdf8;
      color: #ffffff;
    }

    /* Authenticated User Card */
    .auth-card {
      width: min(620px, 94vw);
      background: rgba(4, 18, 38, 0.92);
      border: 1px solid rgba(34, 211, 238, 0.45);
      border-radius: 16px;
      padding: 16px 20px;
      margin-top: 14px;
      box-shadow: 0 16px 36px rgba(0, 0, 0, 0.65), 0 0 25px rgba(34, 211, 238, 0.2);
      backdrop-filter: blur(14px);
      -webkit-backdrop-filter: blur(14px);
      animation: slideInUp 0.35s ease-out;
    }

    @keyframes slideInUp {
      from {
        opacity: 0;
        transform: translateY(12px);
      }

      to {
        opacity: 1;
        transform: translateY(0);
      }
    }

    .auth-card-header {
      display: flex;
      align-items: center;
      gap: 12px;
      border-bottom: 1px solid rgba(112, 204, 255, 0.15);
      padding-bottom: 12px;
    }

    .auth-avatar {
      width: 42px;
      height: 42px;
      border-radius: 50%;
      background: rgba(34, 211, 238, 0.15);
      border: 1px solid rgba(34, 211, 238, 0.4);
      display: flex;
      align-items: center;
      justify-content: center;
      flex-shrink: 0;
    }

    .auth-user-meta {
      flex: 1;
      min-width: 0;
    }

    .auth-full-name {
      font-size: 16px;
      font-weight: 600;
      color: #ffffff;
    }

    .auth-user-id {
      font-size: 12px;
      color: #7dd3fc;
      overflow: hidden;
      text-overflow: ellipsis;
      white-space: nowrap;
    }

    .auth-dept-badge {
      background: rgba(34, 211, 238, 0.2);
      border: 1px solid rgba(34, 211, 238, 0.5);
      border-radius: 9999px;
      padding: 4px 12px;
      font-size: 12px;
      font-weight: 500;
      color: #38bdf8;
      white-space: nowrap;
    }

    .auth-card-body {
      padding-top: 10px;
    }

    .auth-section-title {
      font-size: 11px;
      text-transform: uppercase;
      letter-spacing: 0.8px;
      color: #728A9C;
      margin-bottom: 6px;
    }

    .auth-roles-list,
    .auth-ops-list {
      display: flex;
      flex-wrap: wrap;
      gap: 6px;
    }

    .auth-role-pill {
      background: rgba(2, 132, 199, 0.25);
      border: 1px solid rgba(56, 189, 248, 0.35);
      color: #bae6fd;
      font-size: 11px;
      border-radius: 6px;
      padding: 3px 8px;
    }

    .auth-op-pill {
      background: rgba(5, 150, 105, 0.2);
      border: 1px solid rgba(16, 185, 129, 0.35);
      color: #a7f3d0;
      font-size: 11px;
      border-radius: 6px;
      padding: 3px 8px;
    }

    /* Results Card */
    .results-card {
      width: min(720px, 94vw);
      background: rgba(6, 20, 42, 0.94);
      border: 1px solid rgba(112, 204, 255, 0.35);
      border-radius: 16px;
      padding: 16px 20px;
      margin-top: 14px;
      box-shadow: 0 16px 36px rgba(0, 0, 0, 0.7), 0 0 25px rgba(22, 139, 208, 0.2);
      backdrop-filter: blur(14px);
      -webkit-backdrop-filter: blur(14px);
      animation: slideInUp 0.35s ease-out;
      max-height: 380px;
      overflow-y: auto;
    }

    .results-header {
      display: flex;
      justify-content: space-between;
      align-items: center;
      margin-bottom: 8px;
    }

    .results-tag {
      background: rgba(14, 165, 233, 0.25);
      border: 1px solid rgba(56, 189, 248, 0.4);
      color: #7dd3fc;
      border-radius: 9999px;
      padding: 3px 10px;
      font-size: 11px;
      font-weight: 500;
    }

    .results-close {
      background: transparent;
      border: none;
      color: #94a3b8;
      font-size: 18px;
      cursor: pointer;
    }

    .results-close:hover {
      color: #f87171;
    }

    .results-query {
      font-size: 13px;
      font-style: italic;
      color: #94a3b8;
      margin-bottom: 6px;
    }

    .results-summary {
      font-size: 14px;
      color: #e0f2fe;
      line-height: 1.5;
      margin-bottom: 10px;
    }

    .results-table-wrap table {
      width: 100%;
      border-collapse: collapse;
      font-size: 12px;
      color: #e0f2fe;
      margin-top: 6px;
    }

    .results-table-wrap th {
      background: rgba(2, 10, 22, 0.85);
      border-bottom: 1px solid rgba(56, 189, 248, 0.3);
      padding: 7px 10px;
      text-align: left;
      font-weight: 600;
      color: #7dd3fc;
    }

    .results-table-wrap td {
      border-bottom: 1px solid rgba(255, 255, 255, 0.08);
      padding: 7px 10px;
    }

    .results-table-wrap tr:hover td {
      background: rgba(56, 189, 248, 0.08);
    }

    .badge-status {
      display: inline-block;
      padding: 2px 7px;
      border-radius: 4px;
      font-size: 10px;
      font-weight: 600;
      text-transform: uppercase;
    }

    .badge-status.completed,
    .badge-status.paid,
    .badge-status.submitted {
      background: rgba(16, 185, 129, 0.25);
      color: #6ee7b7;
      border: 1px solid rgba(16, 185, 129, 0.4);
    }

    .badge-status.pending,
    .badge-status.draft,
    .badge-status.in-process,
    .badge-status.not-started {
      background: rgba(245, 158, 11, 0.25);
      color: #fcd34d;
      border: 1px solid rgba(245, 158, 11, 0.4);
    }

    .badge-status.overdue,
    .badge-status.cancelled {
      background: rgba(239, 68, 68, 0.25);
      color: #fca5a5;
      border: 1px solid rgba(239, 68, 68, 0.4);
    }

    /* Bottom Input Bar */
    .input-stage {
      position: relative;
      z-index: 20;
      width: 100%;
      display: flex;
      justify-content: center;
      padding-top: 16px;
    }

    .input-bar {
      width: min(580px, 94vw);
      height: 52px;
      background: var(--glass-navy);
      backdrop-filter: blur(18px);
      -webkit-backdrop-filter: blur(18px);
      border-radius: 9999px;
      border: 1px solid var(--glass-border);
      display: flex;
      align-items: center;
      padding: 5px 6px 5px 18px;
      position: relative;
      box-shadow: 0 12px 36px rgba(0, 0, 0, 0.65), 0 0 20px rgba(22, 139, 208, 0.15);
      transition: all 0.3s ease;
    }

    .input-bar:focus-within {
      border-color: rgba(112, 204, 255, 0.55);
      box-shadow: 0 14px 40px rgba(0, 0, 0, 0.75), 0 0 28px rgba(112, 204, 255, 0.3);
    }

    .keyboard-icon {
      display: flex;
      align-items: center;
      justify-content: center;
      color: var(--muted-text);
      margin-right: 12px;
      flex-shrink: 0;
    }

    .text-input {
      flex: 1;
      background: transparent;
      border: none;
      outline: none;
      color: var(--icy-white);
      font-size: 15px;
      font-weight: 300;
      font-family: inherit;
      letter-spacing: 0.3px;
    }

    .text-input::placeholder {
      color: var(--muted-text);
      font-weight: 300;
    }

    .send-btn {
      width: 40px;
      height: 40px;
      border-radius: 50%;
      background: linear-gradient(135deg, #1C7EBF 0%, #2293DC 100%);
      border: none;
      outline: none;
      display: flex;
      align-items: center;
      justify-content: center;
      cursor: pointer;
      box-shadow: 0 0 12px rgba(32, 144, 224, 0.5);
      flex-shrink: 0;
      transition: all 0.25s ease;
    }

    .send-btn:hover {
      transform: scale(1.06);
      box-shadow: 0 0 18px rgba(112, 204, 255, 0.7);
    }

    /* Interactive CRUD Modal Dialog (Batch F14.2.1) */
    .orbis-crud-modal-backdrop {
      position: fixed;
      inset: 0;
      background: rgba(2, 6, 13, 0.85);
      backdrop-filter: blur(14px);
      -webkit-backdrop-filter: blur(14px);
      display: none;
      align-items: center;
      justify-content: center;
      z-index: 105;
      padding: 16px;
      animation: orbis-crud-fade-in 180ms ease-out;
    }
    .orbis-crud-modal-backdrop.active {
      display: flex;
    }
    @keyframes orbis-crud-fade-in {
      from { opacity: 0; transform: scale(0.97); }
      to { opacity: 1; transform: scale(1); }
    }
    .orbis-crud-card {
      width: min(500px, 92vw);
      max-height: 84vh;
      background: rgba(8, 22, 44, 0.96);
      border: 1px solid rgba(112, 204, 255, 0.35);
      border-radius: 18px;
      padding: 22px 26px;
      box-shadow: 0 20px 50px rgba(0, 0, 0, 0.8), 0 0 35px rgba(34, 211, 238, 0.25);
      color: var(--icy-white);
      position: relative;
      display: flex;
      flex-direction: column;
      overflow: hidden;
    }
    .orbis-crud-modal-body {
      flex: 1;
      overflow-y: auto;
      padding: 6px 2px;
      margin: 10px 0 14px 0;
      display: flex;
      flex-direction: column;
      gap: 12px;
      scrollbar-width: thin;
      scrollbar-color: rgba(112, 204, 255, 0.3) transparent;
    }
    .orbis-crud-modal-footer {
      display: flex;
      align-items: center;
      justify-content: flex-end;
      gap: 10px;
      padding-top: 14px;
      border-top: 1px solid rgba(112, 204, 255, 0.15);
    }
    .orbis-form-group {
      display: flex;
      flex-direction: column;
      gap: 5px;
    }
    .orbis-form-label {
      font-size: 13px;
      font-weight: 500;
      color: #93c5fd;
      display: flex;
      align-items: center;
      justify-content: space-between;
    }
    .orbis-form-label .req-star {
      color: #f87171;
      margin-left: 4px;
      font-weight: 700;
    }
    .orbis-input-row {
      display: flex;
      align-items: center;
      gap: 8px;
    }
    .orbis-form-input, .orbis-form-select {
      flex: 1;
      background: rgba(2, 6, 13, 0.75);
      border: 1px solid rgba(112, 204, 255, 0.25);
      border-radius: 8px;
      padding: 9px 12px;
      color: #f8fafc;
      font-size: 13px;
      outline: none;
      transition: all 120ms ease;
      box-sizing: border-box;
    }
    .orbis-form-input:focus, .orbis-form-select:focus {
      border-color: #38bdf8;
      box-shadow: 0 0 10px rgba(56, 189, 248, 0.3);
    }
    .orbis-form-input.input-error {
      border-color: #ef4444 !important;
      background: rgba(239, 68, 68, 0.1) !important;
    }
    .orbis-field-error {
      color: #f87171;
      font-size: 11px;
      font-weight: 500;
      display: none;
      margin-top: 2px;
    }
    .orbis-field-error.visible {
      display: block;
    }
    .orbis-field-mic-btn {
      background: rgba(14, 165, 233, 0.15);
      border: 1px solid rgba(56, 189, 248, 0.35);
      border-radius: 8px;
      color: #38bdf8;
      width: 38px;
      height: 38px;
      display: flex;
      align-items: center;
      justify-content: center;
      cursor: pointer;
      font-size: 16px;
      transition: all 120ms ease;
      flex-shrink: 0;
    }
    .orbis-field-mic-btn:hover {
      background: rgba(14, 165, 233, 0.3);
      border-color: #38bdf8;
    }
    .orbis-field-mic-btn.listening {
      background: #ef4444 !important;
      border-color: #f87171 !important;
      color: #ffffff !important;
      animation: orbis-mic-pulse 1s infinite alternate;
    }
    .orbis-optional-accordion {
      background: rgba(2, 6, 13, 0.4);
      border: 1px solid rgba(112, 204, 255, 0.15);
      border-radius: 8px;
      padding: 8px 12px;
      margin-top: 4px;
    }
    .orbis-optional-summary {
      color: #94a3b8;
      font-size: 12px;
      cursor: pointer;
      user-select: none;
      outline: none;
    }
    .orbis-optional-summary:hover {
      color: #38bdf8;
    }
    .orbis-optional-content {
      padding-top: 12px;
      display: flex;
      flex-direction: column;
      gap: 12px;
    }
    .orbis-select-item {
      background: rgba(2, 6, 13, 0.65);
      border: 1px solid rgba(112, 204, 255, 0.2);
      border-radius: 8px;
      padding: 10px 14px;
      cursor: pointer;
      display: flex;
      flex-direction: column;
      gap: 3px;
      transition: all 120ms ease;
    }
    .orbis-select-item:hover {
      background: rgba(14, 165, 233, 0.18);
      border-color: #38bdf8;
      transform: translateY(-1px);
    }
    .orbis-select-item-title {
      font-size: 14px;
      font-weight: 600;
      color: #f1f5f9;
    }
    .orbis-select-item-subtitle {
      font-size: 12px;
      color: #94a3b8;
    }
    .orbis-diff-table {
      width: 100%;
      border-collapse: collapse;
      font-size: 13px;
    }
    .orbis-diff-table th, .orbis-diff-table td {
      border: 1px solid rgba(112, 204, 255, 0.2);
      padding: 8px 10px;
      text-align: left;
    }
    .orbis-diff-table th {
      background: rgba(14, 165, 233, 0.15);
      color: #93c5fd;
    }
    .btn-danger {
      background: linear-gradient(135deg, #dc2626, #b91c1c);
      border: none;
      border-radius: 8px;
      padding: 8px 18px;
      color: #ffffff;
      cursor: pointer;
      font-weight: 500;
      transition: all 150ms ease;
    }
    .btn-danger:hover {
      background: linear-gradient(135deg, #ef4444, #dc2626);
      box-shadow: 0 0 15px rgba(239, 68, 68, 0.5);
    }

    /* Enrollment Modal */
    .enrollment-modal-backdrop {
      position: fixed;
      inset: 0;
      background: rgba(2, 6, 13, 0.85);
      backdrop-filter: blur(14px);
      -webkit-backdrop-filter: blur(14px);
      display: none;
      align-items: center;
      justify-content: center;
      z-index: 100;
      padding: 20px;
    }

    .enrollment-modal-backdrop.active {
      display: flex;
    }

    .enrollment-card {
      width: min(540px, 94vw);
      background: rgba(8, 22, 44, 0.94);
      border: 1px solid rgba(112, 204, 255, 0.35);
      border-radius: 20px;
      padding: 28px;
      box-shadow: 0 20px 50px rgba(0, 0, 0, 0.8), 0 0 35px rgba(34, 211, 238, 0.25);
      color: var(--icy-white);
      position: relative;
    }

    .modal-header {
      display: flex;
      justify-content: space-between;
      align-items: center;
      margin-bottom: 20px;
      border-bottom: 1px solid rgba(112, 204, 255, 0.15);
      padding-bottom: 12px;
    }

    .modal-title {
      font-size: 19px;
      font-weight: 500;
      color: #93c5fd;
      display: flex;
      align-items: center;
      gap: 10px;
    }

    .modal-close-btn {
      background: transparent;
      border: none;
      color: var(--muted-text);
      font-size: 22px;
      cursor: pointer;
      line-height: 1;
    }

    .modal-close-btn:hover {
      color: #f87171;
    }

    .step-indicator {
      display: flex;
      align-items: center;
      justify-content: space-between;
      margin-bottom: 22px;
      padding: 0 6px;
    }

    .step-node {
      display: flex;
      flex-direction: column;
      align-items: center;
      gap: 5px;
      font-size: 11px;
      color: var(--muted-text);
      flex: 1;
    }

    .step-dot {
      width: 24px;
      height: 24px;
      border-radius: 50%;
      background: rgba(255, 255, 255, 0.1);
      border: 1px solid rgba(255, 255, 255, 0.2);
      display: flex;
      align-items: center;
      justify-content: center;
      font-weight: 600;
      color: var(--muted-text);
    }

    .step-node.active .step-dot {
      background: #0284c7;
      border-color: #38bdf8;
      color: #ffffff;
      box-shadow: 0 0 12px rgba(56, 189, 248, 0.6);
    }

    .step-node.completed .step-dot {
      background: #059669;
      border-color: #34d399;
      color: #ffffff;
    }

    .enrollment-step-content {
      display: none;
      flex-direction: column;
      gap: 16px;
    }

    .enrollment-step-content.active {
      display: flex;
    }

    .modal-instruction {
      font-size: 14px;
      line-height: 1.5;
      color: #cbd5e1;
    }

    .voice-mic-box {
      display: flex;
      flex-direction: column;
      align-items: center;
      justify-content: center;
      padding: 18px;
      background: rgba(3, 14, 30, 0.7);
      border: 1px dashed rgba(56, 189, 248, 0.4);
      border-radius: 12px;
      gap: 10px;
    }

    .mic-record-btn {
      width: 54px;
      height: 54px;
      border-radius: 50%;
      background: linear-gradient(135deg, #0284c7, #0ea5e9);
      border: none;
      color: #ffffff;
      display: flex;
      align-items: center;
      justify-content: center;
      cursor: pointer;
      box-shadow: 0 0 16px rgba(14, 165, 233, 0.5);
      transition: all 0.25s ease;
    }

    .mic-record-btn.recording {
      background: #ef4444 !important;
      animation: micPulsing 1s infinite alternate;
      box-shadow: 0 0 20px rgba(239, 68, 68, 0.8) !important;
    }

    @keyframes micPulsing {
      0% {
        transform: scale(1.0);
      }

      100% {
        transform: scale(1.12);
      }
    }

    .form-group {
      display: flex;
      flex-direction: column;
      gap: 6px;
    }

    .form-label {
      font-size: 13px;
      color: #94a3b8;
    }

    .form-input {
      background: rgba(2, 10, 22, 0.75);
      border: 1px solid rgba(112, 204, 255, 0.3);
      border-radius: 8px;
      padding: 10px 14px;
      color: #ffffff;
      font-size: 14px;
      outline: none;
    }

    .form-input:focus {
      border-color: #38bdf8;
      box-shadow: 0 0 10px rgba(56, 189, 248, 0.35);
    }

    .action-row {
      display: flex;
      justify-content: flex-end;
      gap: 10px;
      margin-top: 10px;
    }

    .btn-secondary {
      background: rgba(255, 255, 255, 0.08);
      border: 1px solid rgba(255, 255, 255, 0.15);
      border-radius: 8px;
      padding: 8px 16px;
      color: #cbd5e1;
      cursor: pointer;
      font-size: 13px;
    }

    .btn-primary {
      background: linear-gradient(135deg, #0284c7, #0ea5e9);
      border: none;
      border-radius: 8px;
      padding: 8px 18px;
      color: #ffffff;
      font-weight: 500;
      cursor: pointer;
      font-size: 13px;
      box-shadow: 0 0 12px rgba(14, 165, 233, 0.4);
    }

    .sample-progress-dots {
      display: flex;
      justify-content: center;
      gap: 8px;
      margin: 12px 0;
    }

    .sample-dot {
      width: 14px;
      height: 14px;
      border-radius: 50%;
      background: rgba(255, 255, 255, 0.12);
      border: 1px solid rgba(255, 255, 255, 0.25);
    }

    .sample-dot.done {
      background: #10b981;
      border-color: #34d399;
      box-shadow: 0 0 8px rgba(52, 211, 153, 0.6);
    }

    .sample-dot.recording {
      background: #ef4444;
      border-color: #f87171;
    }
  </style>
</head>

<body data-erp-user="{{ user | e }}">

  <canvas id="space-particles"></canvas>

  <header class="header-bar">
    <a href="/" class="wordmark-wrap" title="Orbis ERP">
      <svg class="wordmark-svg" viewBox="0 0 215 48" height="42" fill="none" xmlns="http://www.w3.org/2000/svg">
        <defs>
          <linearGradient id="neonWaveGrad" x1="0%" y1="0%" x2="100%" y2="0%">
            <stop offset="0%" stop-color="#70CCFF"></stop>
            <stop offset="50%" stop-color="#38A5EC"></stop>
            <stop offset="100%" stop-color="#70CCFF"></stop>
          </linearGradient>
        </defs>
        <circle cx="21" cy="7" r="1.3" fill="#D0F2FF" class="title-star" />
        <text x="2" y="34" class="svg-orbis-text">ORBIS</text>
        <text x="148" y="33" class="svg-erp-text">ERP</text>
      </svg>
    </a>

    <nav class="top-controls">
      <button class="glass-nav-btn enroll-btn" onclick="openEnrollmentModal()" title="Enroll voiceprint">
        <svg width="15" height="15" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2"
          stroke-linecap="round" stroke-linejoin="round">
          <path d="M12 2a3 3 0 0 0-3 3v7a3 3 0 0 0 6 0V5a3 3 0 0 0-3-3Z"></path>
          <path d="M19 10v2a7 7 0 0 1-14 0v-2"></path>
          <line x1="12" y1="19" x2="12" y2="22"></line>
        </svg>
        <span>Enroll Voice</span>
      </button>

      <a href="/login" class="glass-nav-btn" title="Manually Sign In">
        <svg width="15" height="15" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2"
          stroke-linecap="round" stroke-linejoin="round">
          <path d="M15 3h4a2 2 0 0 1 2 2v14a2 2 0 0 1-2 2h-4"></path>
          <polyline points="10 17 15 12 10 7"></polyline>
          <line x1="15" y1="12" x2="3" y2="12"></line>
        </svg>
        <span>Manually Sign In</span>
      </a>

      {% if is_authenticated %}
      <a href="/logout" class="glass-nav-btn logout-btn" title="Log Out" onclick="logoutOrbisSession(event)">
        <svg width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2"
          stroke-linecap="round" stroke-linejoin="round">
          <path d="M9 21H5a2 2 0 0 1-2-2V5a2 2 0 0 1 2-2h4"></path>
          <polyline points="16 17 21 12 16 7"></polyline>
          <line x1="21" y1="12" x2="9" y2="12"></line>
        </svg>
        <span>Log Out</span>
      </a>
      {% endif %}
    </nav>
  </header>

  <main class="assistant-stage">
    <div class="orb-floating-assembly">
      <div class="orb-scene">
        <div class="orb-halo"></div>
        <div class="concentric-ring c-ring-1"></div>
        <div class="concentric-ring c-ring-2"></div>
        <div class="concentric-ring c-ring-3"></div>

        <div class="orb-body state-idle" id="orb-trigger" onclick="onOrbClick()"
          title="Orbis Voice Assistant (Say 'Orbis' or click to speak)">
          <div class="orb-core-glow"></div>
          <div class="orb-energy-cloud-1"></div>
          <div class="orb-energy-cloud-2"></div>
          <div class="orb-depth-shadow"></div>
          <div class="orb-highlight-cloud"></div>
          <div class="orb-center-highlight"></div>

          <!-- Real-Time Waveform & Biometric Canvas -->
          <canvas id="orb-visualizer" class="orb-canvas-visualizer"></canvas>

          <div class="orb-glass-rim"></div>
        </div>
      </div>
    </div>

    <div class="status-area">
      <div class="status-text" id="status-text">Listening for “Orbis”...</div>
      <div class="status-subtext" id="status-subtext">Hands-free voice active &bull; Speak "Orbis" to begin</div>

      <!-- Mic Onboarding Banner (if browser blocked auto permission) -->
      <div class="mic-onboarding-banner" id="mic-banner" onclick="requestMicrophonePermission()" style="display:none;">
        <svg width="18" height="18" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2">
          <path d="M12 2a3 3 0 0 0-3 3v7a3 3 0 0 0 6 0V5a3 3 0 0 0-3-3Z"></path>
          <path d="M19 10v2a7 7 0 0 1-14 0v-2"></path>
        </svg>
        <span>Microphone ready &bull; Click to enable hands-free voice assistant</span>
      </div>

      <!-- Authenticated User Profile Card -->
      <div class="auth-card" id="auth-user-card" style="display:none;">
        <div class="auth-card-header">
          <div class="auth-avatar" id="auth-avatar">
            <svg width="22" height="22" viewBox="0 0 24 24" fill="none" stroke="#22d3ee" stroke-width="2">
              <path d="M20 21v-2a4 4 0 0 0-4-4H8a4 4 0 0 0-4 4v2"></path>
              <circle cx="12" cy="7" r="4"></circle>
            </svg>
          </div>
          <div class="auth-user-meta">
            <div class="auth-full-name" id="auth-full-name">Ali Khan</div>
            <div class="auth-user-id" id="auth-user-id">sales.officer@orbis.test</div>
          </div>
          <div class="auth-dept-badge" id="auth-dept-badge">Sales &amp; Distribution</div>
        </div>
        <div class="auth-card-body">
          <div class="auth-section-title">Roles &amp; Assigned Access</div>
          <div class="auth-roles-list" id="auth-roles-list"></div>
          <div class="auth-section-title" style="margin-top:10px;">Authorized Modules &amp; Operations</div>
          <div class="auth-ops-list" id="auth-ops-list"></div>
        </div>
      </div>

      <!-- Rich Results Display Card -->
      <div class="results-card" id="results-card" style="display:none;">
        <div class="results-header">
          <div class="results-tag" id="results-module-tag">ERP Operation</div>
          <button class="results-close" onclick="closeResultsCard()">&times;</button>
        </div>
        <div class="results-query" id="results-query-text"></div>
        <div class="results-summary" id="results-summary-text"></div>
        <div class="results-query" id="task-report-meta"></div>
        <div class="results-table-wrap" id="results-table-wrap"></div>
      </div>

      {% if voice_admin %}
      <div class="results-card" id="voice-admin-card" style="display:none;">
        <div class="results-header">
          <div class="results-tag">Voice Profile Administration</div><button class="results-close"
            onclick="document.getElementById('voice-admin-card').style.display='none'">&times;</button>
        </div>
        <div class="results-summary">De-enrolling removes voice biometrics and the saved voice session. ERPNext accounts
          and business records stay intact.</div>
        <div class="results-table-wrap" id="voice-admin-table"></div>
        <div class="results-table-wrap" id="voice-admin-audit"></div>
      </div>
      <button class="results-tag" id="voice-admin-open" style="margin:12px auto;display:block;cursor:pointer;"
        onclick="loadVoiceAdmin()">Manage enrolled voices</button>
      {% endif %}
    </div>
  </main>

  <footer class="input-stage">
    <div class="input-bar">
      <div class="keyboard-icon">
        <svg width="20" height="20" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8"
          stroke-linecap="round" stroke-linejoin="round">
          <rect x="2" y="4" width="20" height="16" rx="2" ry="2"></rect>
          <line x1="6" y1="8" x2="6.01" y2="8"></line>
          <line x1="10" y1="8" x2="10.01" y2="8"></line>
          <line x1="14" y1="8" x2="14.01" y2="8"></line>
          <line x1="18" y1="8" x2="18.01" y2="8"></line>
        </svg>
      </div>

      <input type="text" class="text-input" id="query-input" placeholder="Or type your request here..."
        autocomplete="off" onkeydown="if(event.key==='Enter') submitQuery()" />

      <button class="send-btn" id="send-btn" onclick="submitQuery()" aria-label="Send message">
        <svg width="18" height="18" viewBox="0 0 24 24" fill="none" stroke="#FFFFFF" stroke-width="2.5"
          stroke-linecap="round" stroke-linejoin="round">
          <line x1="5" y1="12" x2="19" y2="12"></line>
          <polyline points="12 5 19 12 12 19"></polyline>
        </svg>
      </button>
    </div>
  </footer>

  <!-- Interactive CRUD Modal Dialog (Batch F14.2.1) -->
  <div class="orbis-crud-modal-backdrop" id="orbis-crud-modal">
    <div class="orbis-crud-card" id="orbis-crud-card">
      <div class="modal-header">
        <div class="modal-title">
          <svg width="20" height="20" viewBox="0 0 24 24" fill="none" stroke="#38bdf8" stroke-width="2" stroke-linecap="round" stroke-linejoin="round">
            <path d="M14 2H6a2 2 0 0 0-2 2v16a2 2 0 0 0 2 2h12a2 2 0 0 0 2-2V8z"></path>
            <polyline points="14 2 14 8 20 8"></polyline>
            <line x1="16" y1="13" x2="8" y2="13"></line>
            <line x1="16" y1="17" x2="8" y2="17"></line>
            <polyline points="10 9 9 9 8 9"></polyline>
          </svg>
          <span id="orbis-crud-title-text">New Record Details</span>
        </div>
        <button class="modal-close-btn" id="orbis-crud-close-btn" onclick="closeCrudModal(); submitCustomQuery('cancel');">&times;</button>
      </div>

      <div class="orbis-crud-modal-body" id="orbis-crud-modal-body"></div>

      <div class="orbis-crud-modal-footer" id="orbis-crud-modal-footer"></div>
    </div>
  </div>

  <!-- Enrollment Modal -->
  <div class="enrollment-modal-backdrop" id="enrollment-modal">
    <div class="enrollment-card">
      <div class="modal-header">
        <div class="modal-title">
          <svg width="20" height="20" viewBox="0 0 24 24" fill="none" stroke="#38bdf8" stroke-width="2"
            stroke-linecap="round" stroke-linejoin="round">
            <path d="M12 2a3 3 0 0 0-3 3v7a3 3 0 0 0 6 0V5a3 3 0 0 0-3-3Z"></path>
            <path d="M19 10v2a7 7 0 0 1-14 0v-2"></path>
            <line x1="12" y1="19" x2="12" y2="22"></line>
          </svg>
          <span>Voice Biometric Enrollment (Layers 1–4)</span>
        </div>
        <button class="modal-close-btn" onclick="closeEnrollmentModal()">&times;</button>
      </div>

      <div class="step-indicator">
        <div class="step-node active" id="step-node-1">
          <div class="step-dot">1</div>
          <span>Account Email</span>
        </div>
        <div class="step-node" id="step-node-2">
          <div class="step-dot">2</div>
          <span>Verify Password</span>
        </div>
        <div class="step-node" id="step-node-3">
          <div class="step-dot">3</div>
          <span>5 Voice Samples</span>
        </div>
        <div class="step-node" id="step-node-4">
          <div class="step-dot">4</div>
          <span>Ready</span>
        </div>
      </div>

      <!-- Step 1: Dedicated Voice Email Dictation -->
      <div class="enrollment-step-content active" id="enroll-step-1">
        <p class="modal-instruction">
          Dictate your registered ERPNext email aloud (e.g. <em>“ayesha dot tahir at gmail dot com”</em>) using local
          speech recognition:
        </p>
        <div class="voice-mic-box">
          <button class="mic-record-btn" id="email-mic-btn" onclick="toggleEmailVoiceDictation()"
            title="Click to dictate email">
            <svg width="24" height="24" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2"
              stroke-linecap="round" stroke-linejoin="round">
              <path d="M12 2a3 3 0 0 0-3 3v7a3 3 0 0 0 6 0V5a3 3 0 0 0-3-3Z"></path>
              <path d="M19 10v2a7 7 0 0 1-14 0v-2"></path>
            </svg>
          </button>
          <span style="font-size:13px; color:#38bdf8;" id="email-mic-status">Click mic and dictate your email</span>
        </div>
        <div class="form-group">
          <label class="form-label" for="enroll-email-input">ERPNext User Email or Username:</label>
          <input type="text" class="form-input" id="enroll-email-input"
            placeholder="e.g. sales.officer@orbis.test or Administrator"
            onkeydown="if(event.key==='Enter') proceedToStep2()" />
        </div>
        <div class="action-row">
          <button class="btn-secondary" onclick="closeEnrollmentModal()">Cancel</button>
          <button class="btn-primary" onclick="proceedToStep2()">Confirm Account &rarr;</button>
        </div>
      </div>

      <!-- Step 2: Secure Password & Session Establishment -->
      <div class="enrollment-step-content" id="enroll-step-2">
        <p class="modal-instruction">
          Enter your existing ERPNext password in the secure masked field below to establish an authentic Frappe
          session:
        </p>
        <div class="form-group">
          <label class="form-label" for="enroll-password-input">Password for <span id="pwd-email-display"
              style="color:#38bdf8;"></span>:</label>
          <input type="password" class="form-input" id="enroll-password-input" placeholder="••••••••••••"
            autocomplete="current-password" onkeydown="if(event.key==='Enter') verifyPasswordAndEstablishSession()" />
        </div>
        <div id="pwd-error-msg" style="font-size:12px; color:#f87171; display:none;"></div>
        <div class="action-row">
          <button class="btn-secondary" onclick="setEnrollStep(1)">Back</button>
          <button class="btn-primary" id="btn-verify-pwd" onclick="verifyPasswordAndEstablishSession()">Verify &amp;
            Establish Session &rarr;</button>
        </div>
      </div>

      <!-- Step 3: Five Voice Sample Recordings (ECAPA-TDNN) -->
      <div class="enrollment-step-content" id="enroll-step-3">
        <p class="modal-instruction" id="sample-prompt-text">
          Record <strong>5 separate voice samples</strong> to calibrate your ECAPA-TDNN biometric profile. Read phrase
          aloud:
        </p>
        <div
          style="background:rgba(2,10,22,0.85); border:1px solid rgba(56,189,248,0.3); border-radius:10px; padding:14px; text-align:center; font-size:14px; color:#e0f2fe; margin-bottom:10px;"
          id="reading-phrase">
          “Orbis, check stock levels for car manufacturing materials.”
        </div>

        <div class="sample-progress-dots">
          <div class="sample-dot" id="sdot-1"></div>
          <div class="sample-dot" id="sdot-2"></div>
          <div class="sample-dot" id="sdot-3"></div>
          <div class="sample-dot" id="sdot-4"></div>
          <div class="sample-dot" id="sdot-5"></div>
        </div>

        <div class="voice-mic-box">
          <button class="mic-record-btn" id="sample-record-btn" onclick="toggleSampleRecording()">
            <svg width="24" height="24" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2"
              stroke-linecap="round" stroke-linejoin="round">
              <path d="M12 2a3 3 0 0 0-3 3v7a3 3 0 0 0 6 0V5a3 3 0 0 0-3-3Z"></path>
              <path d="M19 10v2a7 7 0 0 1-14 0v-2"></path>
            </svg>
          </button>
          <span style="font-size:13px; color:#38bdf8;" id="sample-record-status">Click mic to record Sample 1 of
            5</span>
        </div>

        <div class="action-row">
          <button class="btn-secondary" onclick="closeEnrollmentModal()">Cancel</button>
        </div>
      </div>

      <!-- Step 4: Ready -->
      <div class="enrollment-step-content" id="enroll-step-4">
        <div style="text-align:center; padding:16px 0;">
          <div
            style="width:56px; height:56px; border-radius:50%; background:#059669; display:inline-flex; align-items:center; justify-content:center; margin-bottom:12px; box-shadow:0 0 20px rgba(16,185,129,0.5);">
            <svg width="30" height="30" viewBox="0 0 24 24" fill="none" stroke="#ffffff" stroke-width="2.5"
              stroke-linecap="round" stroke-linejoin="round">
              <polyline points="20 6 9 17 4 12"></polyline>
            </svg>
          </div>
          <h3 style="color:#e0f2fe; font-size:18px; margin-bottom:6px;">ECAPA-TDNN Voiceprint Calibrated!</h3>
          <p class="modal-instruction" id="enroll-final-msg">
            Your voice profile is now bound to your authenticated ERPNext session. Say <strong>“Orbis”</strong>
            hands-free to test your first voice command!
          </p>
        </div>
        <div class="action-row" style="justify-content:center;">
          <button class="btn-primary" onclick="finishEnrollment()">Start Hands-Free Voice Assistant &rarr;</button>
        </div>
      </div>

    </div>
  </div>

  <script>
    /* Background Particles */
    (function initStars() {
      const canvas = document.getElementById('space-particles');
      const ctx = canvas.getContext('2d');
      let w, h;
      const count = 100;
      const particles = [];

      function setSize() {
        w = canvas.width = window.innerWidth;
        h = canvas.height = window.innerHeight;
      }
      window.addEventListener('resize', setSize);
      setSize();

      for (let i = 0; i < count; i++) {
        particles.push({
          x: Math.random() * w,
          y: Math.random() * h,
          r: Math.random() * 0.9 + 0.4,
          vx: (Math.random() - 0.5) * 0.2,
          vy: -Math.random() * 0.25 - 0.05,
          alpha: Math.random() * 0.5 + 0.2,
          pulse: Math.random() * Math.PI * 2
        });
      }

      function draw() {
        ctx.clearRect(0, 0, w, h);
        for (let i = 0; i < count; i++) {
          const p = particles[i];
          p.x += p.vx;
          p.y += p.vy;
          p.pulse += 0.02;
          if (p.x < 0) p.x = w;
          if (p.x > w) p.x = 0;
          if (p.y < 0) p.y = h;
          if (p.y > h) p.y = 0;
          const a = Math.min(0.7, Math.max(0.12, p.alpha + Math.sin(p.pulse) * 0.15));
          ctx.beginPath();
          ctx.arc(p.x, p.y, p.r, 0, Math.PI * 2);
          ctx.fillStyle = `rgba(224, 242, 254, ${a})`;
          ctx.fill();
        }
        requestAnimationFrame(draw);
      }
      requestAnimationFrame(draw);
    })();

    /* ==========================================================================
       LAYER 1: REAL-TIME PHYSICAL AUDIO WAVEFORM & ORB STATES
       ========================================================================== */
    const ORBIS_API_BASE = `${window.location.protocol}//${window.location.hostname}:8000`;
    const SERVER_ERP_USER = (document.body.dataset.erpUser || 'Guest').trim();
    const VAD_ENDPOINT_SILENCE_SECONDS = 3;
    const SPEECH_RMS_THRESHOLD = 0.025; // Real normalized RMS threshold for speech

    let currentOrbState = 'state-idle';
    let isCommandRecording = false;
    let wakeWordActive = false;
    let commandMediaRecorder = null;
    let commandAudioChunks = [];
    let currentAudioPlayback = null;
    let ambientRecognition = null;
    let activeRequestId = 0;
    let isRequestProcessing = false;
    let activeAbortController = null;

    // Web Audio API State
    let audioCtx = null;
    let analyserNode = null;
    let persistentMicStream = null;
    let micStreamSource = null;
    let currentPhysicalRMS = 0;
    let timeDomainData = null;
    let freqData = null;

    // VAD Countdown State
    let hasUserStartedSpeaking = false;
    let silenceCountdownRemaining = VAD_ENDPOINT_SILENCE_SECONDS;
    let silenceCountdownInterval = null;
    let maxRecordingTimeout = null;

    const orbEl = document.getElementById('orb-trigger');
    const statusTextEl = document.getElementById('status-text');
    const statusSubtextEl = document.getElementById('status-subtext');
    const visualizerCanvas = document.getElementById('orb-visualizer');
    const vCtx = visualizerCanvas.getContext('2d');

    function resizeVisualizerCanvas() {
      visualizerCanvas.width = orbEl.clientWidth || 300;
      visualizerCanvas.height = orbEl.clientHeight || 300;
    }
    window.addEventListener('resize', resizeVisualizerCanvas);
    setTimeout(resizeVisualizerCanvas, 100);

    function getCookie(name) {
      const match = document.cookie.match(new RegExp('(^| )' + name + '=([^;]+)'));
      return match ? decodeURIComponent(match[2]) : null;
    }

    async function logoutOrbisSession(event) {
      event.preventDefault();
      stopWakeWordListener();
      const logoutUrl = event.currentTarget.href;
      sessionStorage.removeItem('activeSessionId');
      sessionStorage.removeItem('activeSessionUser');
      sessionStorage.removeItem('activeBiometricToken');
      activeSessionId = '';
      activeSessionUser = '';
      activeBiometricToken = '';
      try {
        await fetch(`${ORBIS_API_BASE}/api/voice/session/logout`, { method: 'POST', credentials: 'include', keepalive: true });
      } catch (e) { console.warn('[Orbis] Could not clear voice session cache during logout.'); }
      window.location.assign(logoutUrl);
    }

    let cookieSid = getCookie('sid');
    if (cookieSid === 'Guest') {
      sessionStorage.removeItem('activeSessionId');
    }
    let activeSessionId = (cookieSid && cookieSid !== 'Guest') ? cookieSid : (sessionStorage.getItem('activeSessionId') || '');
    let activeSessionUser = sessionStorage.getItem('activeSessionUser') || '';
    sessionStorage.removeItem('activeBiometricToken');
    let activeBiometricToken = '';
    if (SERVER_ERP_USER !== 'Guest' && activeSessionId && activeSessionUser.toLowerCase() !== SERVER_ERP_USER.toLowerCase()) {
      sessionStorage.removeItem('activeSessionId');
      sessionStorage.removeItem('activeSessionUser');
      sessionStorage.removeItem('activeBiometricToken');
      activeSessionId = '';
      activeSessionUser = '';
      activeBiometricToken = '';
    }
    let currentAuthenticatedUser = null;
    let inactivityTimer = null;

    async function syncActiveSession() {
      const cSid = getCookie('sid');
      if (cSid === 'Guest') {
        sessionStorage.removeItem('activeSessionId');
        sessionStorage.removeItem('activeSessionUser');
        activeSessionId = '';
        activeSessionUser = '';
        currentAuthenticatedUser = null;
        const card = document.getElementById('auth-user-card');
        if (card) card.style.display = 'none';
        return;
      }

      const sidToTest = (cSid && cSid !== 'Guest') ? cSid : (sessionStorage.getItem('activeSessionId') || '');
      if (sidToTest) {
        try {
          const resp = await fetch(`${ORBIS_API_BASE}/api/voice/session-info?session_id=${encodeURIComponent(sidToTest)}`, { credentials: 'include' });
          if (resp.ok) {
            const data = await resp.json();
            if (data.is_authenticated) {
              activeSessionId = sidToTest;
              sessionStorage.setItem('activeSessionId', sidToTest);
              currentAuthenticatedUser = data;
              renderAuthenticatedUserCard(data);
              setOrbState('state-idle', 'Listening for “Orbis”...', `${data.full_name || data.user_id} (${data.department})`);
              return;
            }
          }
        } catch (e) {
          console.warn('[Orbis] Session info sync failed:', e);
        }
      }
      activeSessionId = '';
      sessionStorage.removeItem('activeSessionId');
      sessionStorage.removeItem('activeSessionUser');
      activeSessionUser = '';
      currentAuthenticatedUser = null;
      const card = document.getElementById('auth-user-card');
      if (card) card.style.display = 'none';
    }

    function resetInactivityTimer() {
      if (inactivityTimer) clearTimeout(inactivityTimer);
      inactivityTimer = setTimeout(() => {
        if (currentOrbState !== 'state-idle' && currentOrbState !== 'state-enrolling') {
          console.log('[Orbis] 30s inactivity timeout: auto-returning to IDLE');
          setOrbState('state-idle');
          scheduleWakeWordRestart(300);
        }
      }, 30000);
    }

    const ALL_ORB_CLASSES = [
      'state-idle', 'state-wake-detected', 'state-command-listening', 'state-listening',
      'state-vad-countdown', 'state-transcribing', 'state-processing', 'state-verifying',
      'state-authenticated', 'state-speaking', 'state-enrolling', 'state-error'
    ];

    function setOrbState(stateClass, text, subtext) {
      currentOrbState = stateClass;
      orbEl.classList.remove(...ALL_ORB_CLASSES);
      orbEl.classList.add(stateClass);
      statusTextEl.classList.remove('state-error');

      if (stateClass !== 'state-idle' && stateClass !== 'state-enrolling') {
        resetInactivityTimer();
      }

      if (text) {
        statusTextEl.innerText = text;
      } else {
        switch (stateClass) {
          case 'state-idle':
            statusTextEl.innerText = 'Listening for “Orbis”...';
            break;
          case 'state-wake-detected':
            statusTextEl.innerText = 'Wake word detected: “Orbis”';
            break;
          case 'state-listening':
          case 'state-command-listening':
            statusTextEl.innerText = 'I’m listening...';
            break;
          case 'state-vad-countdown':
            statusTextEl.innerText = `Silence detected... Submitting in ${Math.ceil(silenceCountdownRemaining)}s`;
            break;
          case 'state-transcribing':
          case 'state-processing':
            statusTextEl.innerText = 'Querying Orbis ERP...';
            break;
          case 'state-verifying':
            statusTextEl.innerText = 'Verifying speaker biometrics...';
            break;
          case 'state-authenticated':
            statusTextEl.innerText = 'Speaker Authenticated';
            break;
          case 'state-speaking':
            statusTextEl.innerText = 'Speaking...';
            break;
          case 'state-enrolling':
            statusTextEl.innerText = 'Voice biometric enrollment active...';
            break;
          case 'state-error':
            statusTextEl.innerText = 'Interaction failed.';
            break;
        }
      }

      if (subtext !== undefined) {
        statusSubtextEl.innerText = subtext;
      } else if (stateClass === 'state-idle') {
        statusSubtextEl.innerText = 'Hands-free voice active • Speak "Orbis" to begin';
      }

      if (stateClass === 'state-error') {
        statusTextEl.classList.add('state-error');
      }
    }

    /* CONTINUOUS REAL-TIME WAVEFORM RENDERING (Web Audio API Oscilloscope) */
    let wavePhase = 0;
    (function renderRealTimeWaveform() {
      requestAnimationFrame(renderRealTimeWaveform);
      wavePhase += 0.04;

      const w = visualizerCanvas.width;
      const h = visualizerCanvas.height;
      if (!w || !h) return;
      vCtx.clearRect(0, 0, w, h);

      const cx = w / 2;
      const cy = h / 2;
      const radius = Math.min(w, h) * 0.44;

      // Calculate real RMS from physical mic time-domain buffer
      if (analyserNode && persistentMicStream) {
        if (!timeDomainData) {
          timeDomainData = new Uint8Array(analyserNode.frequencyBinCount);
          freqData = new Uint8Array(analyserNode.frequencyBinCount);
        }
        analyserNode.getByteTimeDomainData(timeDomainData);
        analyserNode.getByteFrequencyData(freqData);

        let sumSquares = 0;
        for (let i = 0; i < timeDomainData.length; i++) {
          const norm = (timeDomainData[i] - 128) / 128.0;
          sumSquares += norm * norm;
        }
        currentPhysicalRMS = Math.sqrt(sumSquares / timeDomainData.length);
      } else {
        currentPhysicalRMS = 0;
      }

      // STATE RENDERING:
      if (currentOrbState === 'state-command-listening' || currentOrbState === 'state-speaking') {
        // Continuous organic oscilloscope multi-wave responding directly to voice
        vCtx.save();
        vCtx.beginPath();
        vCtx.arc(cx, cy, radius, 0, Math.PI * 2);
        vCtx.clip();

        const ampMultiplier = Math.min(currentPhysicalRMS * 220, 75);
        const waveCount = 3;
        const colors = [
          'rgba(112, 204, 255, 0.95)',
          'rgba(56, 189, 248, 0.75)',
          'rgba(224, 242, 254, 0.85)'
        ];

        for (let wIdx = 0; wIdx < waveCount; wIdx++) {
          vCtx.beginPath();
          const pOffset = wIdx * 0.8;
          const sliceWidth = (radius * 1.6) / (timeDomainData ? timeDomainData.length : 64);
          let startX = cx - radius * 0.8;

          for (let i = 0; i < (timeDomainData ? timeDomainData.length : 64); i++) {
            const rawVal = timeDomainData ? (timeDomainData[i] - 128) / 128.0 : 0.0;
            const x = startX + i * sliceWidth;
            const sineHarmonic = Math.sin((i * 0.15) + wavePhase + pOffset) * (Math.max(ampMultiplier * 0.4, 4));
            const y = cy + (rawVal * ampMultiplier) + sineHarmonic;

            if (i === 0) vCtx.moveTo(x, y);
            else vCtx.lineTo(x, y);
          }

          vCtx.lineWidth = wIdx === 2 ? 1.5 : 2.5;
          vCtx.strokeStyle = colors[wIdx];
          vCtx.shadowBlur = 12;
          vCtx.shadowColor = '#38bdf8';
          vCtx.stroke();
        }
        vCtx.restore();

      } else if (currentOrbState === 'state-vad-countdown') {
        // VAD Countdown Circular Arc + Settling Wave
        vCtx.save();
        vCtx.beginPath();
        const startAngle = -Math.PI / 2;
        const progress = (VAD_ENDPOINT_SILENCE_SECONDS - silenceCountdownRemaining) / VAD_ENDPOINT_SILENCE_SECONDS;
        const endAngle = startAngle + (Math.PI * 2 * (1 - progress));

        vCtx.arc(cx, cy, radius * 0.85, startAngle, endAngle);
        vCtx.lineWidth = 4;
        vCtx.strokeStyle = 'rgba(147, 197, 253, 0.9)';
        vCtx.shadowBlur = 12;
        vCtx.shadowColor = '#60a5fa';
        vCtx.stroke();

        // Calm settling wave
        vCtx.beginPath();
        for (let x = cx - radius * 0.6; x <= cx + radius * 0.6; x += 4) {
          const y = cy + Math.sin((x + wavePhase * 15) * 0.05) * 6;
          if (x === cx - radius * 0.6) vCtx.moveTo(x, y);
          else vCtx.lineTo(x, y);
        }
        vCtx.lineWidth = 2;
        vCtx.strokeStyle = 'rgba(224, 242, 254, 0.65)';
        vCtx.stroke();

        // Center Countdown Digits
        vCtx.font = "600 24px -apple-system, sans-serif";
        vCtx.fillStyle = "#ffffff";
        vCtx.textAlign = "center";
        vCtx.textBaseline = "middle";
        vCtx.fillText(`${Math.ceil(silenceCountdownRemaining)}s`, cx, cy);
        vCtx.restore();

      } else if (currentOrbState === 'state-transcribing') {
        // Horizontal Scanning Beam
        vCtx.save();
        const scanY = cy + Math.sin(wavePhase * 2.2) * (radius * 0.65);
        const grad = vCtx.createLinearGradient(cx - radius * 0.7, scanY, cx + radius * 0.7, scanY);
        grad.addColorStop(0, 'transparent');
        grad.addColorStop(0.5, 'rgba(224, 242, 254, 0.95)');
        grad.addColorStop(1, 'transparent');

        vCtx.strokeStyle = grad;
        vCtx.lineWidth = 3;
        vCtx.shadowBlur = 14;
        vCtx.shadowColor = '#93c5fd';
        vCtx.beginPath();
        vCtx.moveTo(cx - radius * 0.7, scanY);
        vCtx.lineTo(cx + radius * 0.7, scanY);
        vCtx.stroke();
        vCtx.restore();

      } else if (currentOrbState === 'state-verifying' || currentOrbState === 'state-enrolling') {
        // ECAPA Biometric Radar Scanner
        vCtx.save();
        vCtx.beginPath();
        vCtx.arc(cx, cy, radius * 0.75, 0, Math.PI * 2);
        vCtx.strokeStyle = 'rgba(34, 211, 238, 0.45)';
        vCtx.lineWidth = 1.5;
        vCtx.stroke();

        const radarAngle = wavePhase * 2.5;
        vCtx.beginPath();
        vCtx.moveTo(cx, cy);
        vCtx.arc(cx, cy, radius * 0.75, radarAngle, radarAngle + 0.65);
        vCtx.closePath();
        vCtx.fillStyle = 'rgba(34, 211, 238, 0.28)';
        vCtx.fill();
        vCtx.restore();

      } else if (currentOrbState === 'state-idle') {
        // Subtle Breathing Wave (minimal resting amplitude)
        vCtx.save();
        vCtx.beginPath();
        for (let x = cx - radius * 0.55; x <= cx + radius * 0.55; x += 4) {
          const y = cy + Math.sin((x + wavePhase * 10) * 0.04) * 3;
          if (x === cx - radius * 0.55) vCtx.moveTo(x, y);
          else vCtx.lineTo(x, y);
        }
        vCtx.lineWidth = 1.5;
        vCtx.strokeStyle = 'rgba(112, 204, 255, 0.35)';
        vCtx.stroke();
        vCtx.restore();
      }
    })();

    /* Female Edge-TTS Playback */
    function playAudioResponse(base64Audio, format, onEndCallback) {
      if (currentAudioPlayback) {
        const oldAudio = currentAudioPlayback;
        currentAudioPlayback = null;
        oldAudio.onended = null;
        oldAudio.onerror = null;
        try { oldAudio.pause(); oldAudio.currentTime = 0; } catch (_) { }
      }
      if (!base64Audio) {
        if (onEndCallback) onEndCallback();
        return;
      }
      try {
        const mime = format || 'audio/mp3';
        currentAudioPlayback = new Audio('data:' + mime + ';base64,' + base64Audio);
        setOrbState('state-speaking', null, 'Female voice response (en-US-AriaNeural)');

        currentAudioPlayback.onended = () => {
          currentAudioPlayback = null;
          if (onEndCallback) onEndCallback();
          else {
            setOrbState('state-idle');
            scheduleWakeWordRestart(400);
          }
        };
        currentAudioPlayback.onerror = () => {
          currentAudioPlayback = null;
          if (onEndCallback) onEndCallback();
          else {
            setOrbState('state-idle');
            scheduleWakeWordRestart(400);
          }
        };
        currentAudioPlayback.play().catch(() => {
          currentAudioPlayback = null;
          setTimeout(() => {
            if (onEndCallback) onEndCallback();
            else {
              setOrbState('state-idle');
              scheduleWakeWordRestart(400);
            }
          }, 3200);
        });
        // Listen for "Stop" command during TTS playback
        startAmbientWakeWord();
        scheduleWakeWordRestart(300);
      } catch (err) {
        currentAudioPlayback = null;
        if (onEndCallback) onEndCallback();
        else {
          setOrbState('state-idle');
          scheduleWakeWordRestart(400);
        }
      }
    }

    /* Immediately Halt TTS Playback */
    function stopTTSPlayback() {
      if (currentAudioPlayback) {
        const audio = currentAudioPlayback;
        currentAudioPlayback = null;
        audio.onended = null;
        audio.onerror = null;
        try {
          audio.pause();
          audio.currentTime = 0;
        } catch (_) { }
      }
      setOrbState('state-idle', 'Speech stopped.', currentAuthenticatedUser ? `${currentAuthenticatedUser.full_name || currentAuthenticatedUser.user_id} (${currentAuthenticatedUser.department})` : 'Hands-free voice assistant ready');
      scheduleWakeWordRestart(400);
    }

    /* Web Audio API Persistent Stream Setup */
    async function initPersistentMic() {
      if (persistentMicStream) {
        const mb = document.getElementById('mic-banner');
        if (mb) mb.style.display = 'none';
        return true;
      }
      try {
        const audioConstraints = {
          audio: {
            channelCount: 1,
            sampleRate: 48000,
            echoCancellation: true,
            noiseSuppression: true,
            autoGainControl: true,
          }
        };
        try {
          persistentMicStream = await navigator.mediaDevices.getUserMedia(audioConstraints);
        } catch (e) {
          persistentMicStream = await navigator.mediaDevices.getUserMedia({ audio: true });
        }
        const AudioContext = window.AudioContext || window.webkitAudioContext;
        audioCtx = new AudioContext();
        if (audioCtx.state === 'suspended') {
          await audioCtx.resume();
        }
        analyserNode = audioCtx.createAnalyser();
        analyserNode.fftSize = 128;
        micStreamSource = audioCtx.createMediaStreamSource(persistentMicStream);
        micStreamSource.connect(analyserNode);
        const mb = document.getElementById('mic-banner');
        if (mb) mb.style.display = 'none';
        return true;
      } catch (err) {
        console.warn('[Orbis Mic] Microphone access blocked:', err);
        const mb = document.getElementById('mic-banner');
        if (mb) mb.style.display = 'inline-flex';
        setOrbState('state-error', 'Microphone blocked. Click banner or allow mic permission.', 'Permission denied');
        return false;
      }
    }

    // Chrome may require a user gesture before granting microphone access.
    async function requestMicrophonePermission() {
      const ok = await initPersistentMic();
      if (ok) {
        setOrbState('state-idle', 'Listening for “Orbis”…', 'Hands-free voice active');
        startAmbientWakeWord();
      }
    }

    /* ==========================================================================
       LAYER 2: AUTOMATIC HANDS-FREE WAKE-WORD DETECTION ("ORBIS")
       ========================================================================== */
    const WAKE_WORD_TRIGGERS = [
      'orbis', 'orbit', 'albis', 'orvis', 'aurbis', 'all this', 'always',
      'artist', 'office', 'or bis', 'orb', 'our bus', 'aur bis'
    ];

    const STOP_COMMAND_TRIGGERS = [
      'stop', 'orbis stop', 'be quiet', 'quiet', 'cancel speaking', 'stop speaking',
      'shut up', 'cancel', 'halt', 'silence', 'ruk jao', 'roko', 'band karo'
    ];

    function isWakeWordMatch(transcript) {
      if (!transcript) return false;
      const words = transcript.toLowerCase().replace(/[^a-z0-9]+/g, ' ').trim().split(/\s+/);
      return WAKE_WORD_TRIGGERS.some(trigger => {
        const phrase = trigger.toLowerCase().replace(/[^a-z0-9]+/g, ' ').trim().split(/\s+/);
        return words.some((_, index) => words.slice(index, index + phrase.length).join(' ') === phrase.join(' '));
      });
    }

    function isStopWordMatch(transcript) {
      if (!transcript) return false;
      const lower = transcript.toLowerCase().trim();
      const stopPatterns = [
        /\b(?:orbis\s+)?stop(?:\s+speaking)?\b/i,
        /\b(?:be\s+)?quiet\b/i,
        /\b(?:cancel|halt|silence)\b/i,
        /\bcancel\s+speaking\b/i,
        /\bshut\s+up\b/i,
        /\b(?:ruk\s+jao|roko|band\s+karo)\b/i
      ];
      return stopPatterns.some(p => p.test(lower));
    }

    function startAmbientWakeWord() {
      if (isCommandRecording || isRequestProcessing || currentOrbState === 'state-transcribing' || currentOrbState === 'state-processing' || currentOrbState === 'state-verifying' || currentOrbState === 'state-enrolling' || wakeWordActive) {
        return;
      }

      const SpeechRec = window.SpeechRecognition || window.webkitSpeechRecognition;
      if (!SpeechRec) {
        console.log('[Orbis WakeWord] SpeechRecognition unsupported in browser; use manual click.');
        return;
      }

      if (ambientRecognition) {
        try { ambientRecognition.abort(); } catch (e) { }
        ambientRecognition = null;
      }

      try {
        ambientRecognition = new SpeechRec();
        ambientRecognition.continuous = true;
        ambientRecognition.interimResults = true;
        ambientRecognition.lang = 'en-US';

        ambientRecognition.onstart = () => {
          wakeWordActive = true;
          if (currentOrbState === 'state-idle') {
            statusTextEl.innerText = 'Listening for “Orbis”...';
          }
        };

        ambientRecognition.onresult = (event) => {
          if (isCommandRecording || isRequestProcessing || currentOrbState === 'state-transcribing' || currentOrbState === 'state-processing' || currentOrbState === 'state-verifying') return;

          for (let i = event.resultIndex; i < event.results.length; ++i) {
            const transcript = event.results[i][0].transcript;

            // During TTS playback: ONLY listen for stop commands
            if (currentOrbState === 'state-speaking') {
              if (isStopWordMatch(transcript)) {
                console.log('[Orbis Voice] Recognized stop command during TTS:', transcript);
                stopTTSPlayback();
                return;
              }
              // Strictly ignore wake words and normal commands during TTS
              continue;
            }

            // Normal idle state: check for wake word
            if (currentOrbState === 'state-idle' && isWakeWordMatch(transcript)) {
              console.log('[Orbis WakeWord] Hands-free wake word recognized:', transcript);
              wakeWordActive = false;
              try { ambientRecognition.stop(); } catch (e) { }

              // Automatic Hands-Free Workflow: Acknowledge & Verify!
              playWakeAcknowledgmentThenVerify();
              return;
            }
          }
        };

        ambientRecognition.onerror = (e) => {
          wakeWordActive = false;
          if (e.error !== 'no-speech' && e.error !== 'aborted') {
            console.warn('[Orbis WakeWord] Event:', e.error);
          }
        };

        ambientRecognition.onend = () => {
          wakeWordActive = false;
          if ((currentOrbState === 'state-idle' || currentOrbState === 'state-speaking') && !isCommandRecording && !isRequestProcessing) {
            scheduleWakeWordRestart(400);
          }
        };

        ambientRecognition.start();
      } catch (err) {
        wakeWordActive = false;
        scheduleWakeWordRestart(1200);
      }
    }

    let restartTimer = null;
    function scheduleWakeWordRestart(delayMs) {
      if (restartTimer) clearTimeout(restartTimer);
      restartTimer = setTimeout(() => {
        if ((currentOrbState === 'state-idle' || currentOrbState === 'state-speaking') && !isCommandRecording && !isRequestProcessing && !wakeWordActive) {
          startAmbientWakeWord();
        }
      }, delayMs);
    }

    function stopWakeWordListener() {
      wakeWordActive = false;
      if (ambientRecognition) {
        try { ambientRecognition.abort(); } catch (e) { }
        ambientRecognition = null;
      }
    }

    /* ==========================================================================
       LAYER 2A: WAKE ACKNOWLEDGMENT & AUTOMATIC VOICE BIOMETRICS (ECAPA-TDNN)
       ========================================================================== */
    async function playWakeAcknowledgmentThenVerify() {
      if (isRequestProcessing || isCommandRecording) return;
      setOrbState('state-wake-detected', 'Wake word detected: “Orbis”', 'Acknowledging...');

      try {
        const resp = await fetch(`${ORBIS_API_BASE}/api/voice/wake-acknowledgment`);
        const data = await resp.json();

        playAudioResponse(data.audio_base64, data.audio_format, () => {
          // Authenticate from the command itself; the wake word never counts as a command.
          setOrbState('state-command-listening', 'I’m listening...', 'Ask your Orbis ERP request');
          setTimeout(() => {
            if (!isRequestProcessing) startCommandRecordingWithVAD(false, true);
          }, 300);
        });
      } catch (e) {
        setOrbState('state-command-listening', 'I’m listening...', 'Ask your Orbis ERP request');
        setTimeout(() => {
          if (!isRequestProcessing) startCommandRecordingWithVAD(false, true);
        }, 300);
      }
    }

    async function captureVoiceForBiometricAuth() {
      const ok = await initPersistentMic();
      if (!ok) return;

      setOrbState('state-verifying', 'Verifying speaker biometrics...', 'Capturing voice sample for ECAPA-TDNN...');

      try {
        const authChunks = [];
        const authRecorder = new MediaRecorder(persistentMicStream);

        authRecorder.ondataavailable = (e) => {
          if (e.data && e.data.size > 0) authChunks.push(e.data);
        };

        authRecorder.onstop = async () => {
          const authBlob = new Blob(authChunks, { type: authRecorder.mimeType || 'audio/webm' });
          setOrbState('state-verifying', 'Matching neural voiceprints...', 'Comparing 192-dim embeddings');

          const formData = new FormData();
          formData.append('audio', authBlob, 'auth_sample.webm');
          formData.append('file', authBlob, 'auth_sample.webm');
          if (activeSessionId) {
            formData.append('session_id', activeSessionId);
          }

          try {
            const resp = await fetch(`${ORBIS_API_BASE}/api/voice/authenticate-voice`, {
              method: 'POST',
              body: formData,
              credentials: 'include'
            });

            const data = await resp.json();

            if (data.is_authenticated) {
              activeSessionId = data.session_id || activeSessionId;
              activeSessionUser = data.user_id || '';
              if (activeSessionId) {
                sessionStorage.setItem('activeSessionId', activeSessionId);
                sessionStorage.setItem('activeSessionUser', activeSessionUser);
                document.cookie = `sid=${activeSessionId}; path=/`;
              }
              if (data.biometric_grant) {
                activeBiometricToken = data.biometric_grant;
                sessionStorage.setItem('activeBiometricToken', activeBiometricToken);
              }
              currentAuthenticatedUser = data;
              renderAuthenticatedUserCard(data);
              renderResultsCard('Voice Biometric Sign-In', data);
              setOrbState('state-authenticated', `Verified: ${data.full_name || data.user_id}`, `${data.department} • Authorized`);

              playAudioResponse(data.audio_base64, data.audio_format, () => {
                setOrbState('state-command-listening', 'I’m listening...', 'Ask your Orbis ERP request');
                setTimeout(() => {
                  startCommandRecordingWithVAD(false, true);
                }, 400);
              });
            } else if (data.status === 'no_speech') {
              setOrbState('state-idle', 'No speech detected. Say “Orbis” to activate.');
              scheduleWakeWordRestart(1200);
            } else if (data.status === 'ambiguous_speaker') {
              setOrbState('state-error', data.response_text || 'Multiple speaker profiles matched.', 'Access denied');
              playAudioResponse(data.audio_base64, data.audio_format, () => {
                scheduleWakeWordRestart(3500);
              });
            } else if (data.status === 'enrollment_required') {
              setOrbState('state-error', data.response_text || 'Voice enrollment required.', 'Opening enrollment');
              playAudioResponse(data.audio_base64, data.audio_format, () => {
                openEnrollmentModal();
              });
            } else {
              setOrbState('state-error', data.response_text || 'Voice not verified.', 'Please speak clearly or register');
              playAudioResponse(data.audio_base64, data.audio_format, () => {
                scheduleWakeWordRestart(3000);
              });
            }
          } catch (err) {
            setOrbState('state-error', 'Biometric service error.', 'Backend unreachable');
            scheduleWakeWordRestart(3500);
          }
        };

        authRecorder.start();
        setTimeout(() => {
          if (authRecorder.state !== 'inactive') {
            authRecorder.stop();
          }
        }, 2600);

      } catch (err) {
        setOrbState('state-error', 'Biometric recording error.');
        scheduleWakeWordRestart(3000);
      }
    }

    /* ==========================================================================
       LAYER 2B: SILERO VAD & 10-SECOND SILENCE RECORDING
       ========================================================================== */
    async function startCommandRecordingWithVAD(isManual = false, isWakeWordVerified = false) {
      if (isCommandRecording || isRequestProcessing) return;
      stopWakeWordListener();
      if (currentAudioPlayback || currentOrbState === 'state-speaking') {
        stopTTSPlayback();
      }

      const ok = await initPersistentMic();
      if (!ok) return;

      try {
        commandAudioChunks = [];
        commandMediaRecorder = new MediaRecorder(persistentMicStream);

        commandMediaRecorder.ondataavailable = (e) => {
          if (e.data && e.data.size > 0) commandAudioChunks.push(e.data);
        };

        commandMediaRecorder.onstop = () => {
          clearInterval(silenceCountdownInterval);
          clearTimeout(maxRecordingTimeout);

          const audioBlob = new Blob(commandAudioChunks, { type: commandMediaRecorder.mimeType || 'audio/webm' });
          if (audioBlob.size > 800) {
            sendAudioToBackend(audioBlob, isManual, isWakeWordVerified);
          } else {
            setOrbState('state-idle', 'No audible command detected. Say “Orbis” to activate.');
            scheduleWakeWordRestart(1200);
          }
        };

        commandMediaRecorder.start();
        isCommandRecording = true;
        hasUserStartedSpeaking = false;
        silenceCountdownRemaining = VAD_ENDPOINT_SILENCE_SECONDS;

        setOrbState('state-command-listening', 'I’m listening...', 'Speak your request now');

        // Check real physical RMS energy every 250ms for speech & silence transitions
        silenceCountdownInterval = setInterval(() => {
          if (!isCommandRecording) return;

          // 1. Detect when user starts speaking
          if (!hasUserStartedSpeaking) {
            if (currentPhysicalRMS >= SPEECH_RMS_THRESHOLD) {
              hasUserStartedSpeaking = true;
              setOrbState('state-command-listening', 'I’m listening...', 'Speech detected');
            }
            return;
          }

          // 2. Once speech detected, monitor for continuous silence
          if (currentPhysicalRMS < SPEECH_RMS_THRESHOLD) {
            if (currentOrbState !== 'state-vad-countdown') {
              silenceCountdownRemaining = VAD_ENDPOINT_SILENCE_SECONDS;
              setOrbState('state-vad-countdown', `Silence detected... Submitting in ${Math.ceil(silenceCountdownRemaining)}s`, 'Speak to continue');
            } else {
              silenceCountdownRemaining -= 0.25;
              if (silenceCountdownRemaining <= 0) {
                // Five continuous seconds of silence reached; submit immediately.
                clearInterval(silenceCountdownInterval);
                finishCommandRecording();
                return;
              }
              setOrbState('state-vad-countdown', `Silence detected... Submitting in ${Math.ceil(silenceCountdownRemaining)}s (speak to continue)`);
            }
          } else {
            // Speech resumed! Reset countdown to five seconds and keep listening.
            if (currentOrbState === 'state-vad-countdown') {
              silenceCountdownRemaining = VAD_ENDPOINT_SILENCE_SECONDS;
              setOrbState('state-command-listening', 'I’m listening...', 'Speech resumed');
            }
          }
        }, 250);

        // Maximum 60-second safeguard
        maxRecordingTimeout = setTimeout(() => {
          if (isCommandRecording) finishCommandRecording();
        }, 60000);

      } catch (err) {
        isCommandRecording = false;
        setOrbState('state-error', 'Microphone error recording command.', 'Recording error');
        scheduleWakeWordRestart(4000);
      }
    }

    function finishCommandRecording() {
      if (isCommandRecording && commandMediaRecorder && commandMediaRecorder.state !== 'inactive') {
        commandMediaRecorder.stop();
        isCommandRecording = false;
      }
    }

    function onOrbClick() {
      if (currentAudioPlayback || currentOrbState === 'state-speaking') {
        stopTTSPlayback();
        return;
      }
      if (isCommandRecording) {
        finishCommandRecording();
      } else {
        if (isRequestProcessing || currentOrbState === 'state-processing') return;
        setOrbState('state-wake-detected', 'Orbis activated.', 'Listening for command...');
        setTimeout(() => {
          if (!isRequestProcessing) startCommandRecordingWithVAD(true, false);
        }, 300);
      }
    }

    /* User Profile & Results Card Renderers */
    function renderAuthenticatedUserCard(user) {
      const card = document.getElementById('auth-user-card');
      if (!card || !user) return;

      const nameEl = document.getElementById('auth-full-name') || document.getElementById('auth-user-fullname');
      if (nameEl) nameEl.innerText = user.full_name || user.user_id || 'Authenticated User';

      const idEl = document.getElementById('auth-user-id') || document.getElementById('auth-user-email');
      if (idEl) idEl.innerText = user.canonical_user_id || user.user_id || '';

      const deptEl = document.getElementById('auth-dept-badge');
      if (deptEl) deptEl.innerText = user.department || 'General Operations';

      const rolesList = document.getElementById('auth-roles-list');
      if (rolesList) {
        rolesList.innerHTML = '';
        const rawRoles = user.roles || [];
        const roles = Array.isArray(rawRoles) ? rawRoles : [rawRoles];
        roles.forEach(r => {
          if (r) {
            const pill = document.createElement('span');
            pill.className = 'auth-role-pill';
            pill.innerText = r;
            rolesList.appendChild(pill);
          }
        });
      }

      const opsList = document.getElementById('auth-ops-list');
      if (opsList) {
        opsList.innerHTML = '';
        const rawOps = user.available_operations || user.authorized_modules || [];
        const ops = Array.isArray(rawOps) ? rawOps : [rawOps];
        ops.forEach(op => {
          if (op) {
            const pill = document.createElement('span');
            pill.className = 'auth-op-pill';
            pill.innerText = op;
            opsList.appendChild(pill);
          }
        });
      }

      card.style.display = 'block';
    }

    function clearAuthenticatedUserUI() {
      currentAuthenticatedUser = null;
      activeSessionId = '';
      activeSessionUser = '';
      activeBiometricToken = '';
      sessionStorage.removeItem('activeSessionId');
      sessionStorage.removeItem('activeSessionUser');
      sessionStorage.removeItem('activeBiometricToken');
      const card = document.getElementById('auth-user-card');
      if (card) card.style.display = 'none';
      const nameEl = document.getElementById('auth-full-name') || document.getElementById('auth-user-fullname');
      if (nameEl) nameEl.innerText = '';
      const idEl = document.getElementById('auth-user-id') || document.getElementById('auth-user-email');
      if (idEl) idEl.innerText = '';
      const deptEl = document.getElementById('auth-dept-badge');
      if (deptEl) deptEl.innerText = '';
      const rolesList = document.getElementById('auth-roles-list');
      if (rolesList) rolesList.innerHTML = '';
      const opsList = document.getElementById('auth-ops-list');
      if (opsList) opsList.innerHTML = '';
    }

    function closeResultsCard() {
      const card = document.getElementById('results-card');
      if (card) card.style.display = 'none';
    }

    function renderResultsCard(query, data) {
      const card = document.getElementById('results-card');
      if (!card || !data) return;

      const tagEl = document.getElementById('results-module-tag');
      const queryEl = document.getElementById('results-query-text');
      const summaryEl = document.getElementById('results-summary-text');
      const reportMetaEl = document.getElementById('task-report-meta');
      const wrapEl = document.getElementById('results-table-wrap');

      tagEl.innerText = data.intent || 'Orbis ERP Result';
      queryEl.innerText = query ? `“${query}”` : '';
      summaryEl.innerText = data.response_text || '';
      const report = data.task_report;
      if (reportMetaEl) reportMetaEl.innerText = report ? `Status: ${report.status} • ${report.user} • ${new Date(report.timestamp).toLocaleString()} • ${report.operation}` : '';

      wrapEl.innerHTML = '';

      const erpData = data.erp_data || data.data || {};
      const records = erpData.records || [];

      if (Array.isArray(records) && records.length > 0) {
        const table = document.createElement('table');
        table.className = 'results-table';

        const thead = document.createElement('thead');
        const headerRow = document.createElement('tr');
        const keys = Object.keys(records[0]).filter(k => !k.startsWith('_')).slice(0, 5);

        keys.forEach(k => {
          const th = document.createElement('th');
          th.innerText = k.replace(/_/g, ' ').toUpperCase();
          headerRow.appendChild(th);
        });
        thead.appendChild(headerRow);
        table.appendChild(thead);

        const tbody = document.createElement('tbody');
        records.slice(0, 8).forEach(rec => {
          const tr = document.createElement('tr');
          keys.forEach(k => {
            const td = document.createElement('td');
            const val = rec[k];
            td.innerText = (typeof val === 'number') ? val.toLocaleString() : (val || '-');
            tr.appendChild(td);
          });
          tbody.appendChild(tr);
        });
        table.appendChild(tbody);
        wrapEl.appendChild(table);
      }

      card.style.display = 'block';
    }

    async function loadVoiceAdmin() {
      const card = document.getElementById('voice-admin-card');
      const tableWrap = document.getElementById('voice-admin-table');
      const auditWrap = document.getElementById('voice-admin-audit');
      if (!card || !tableWrap || !auditWrap) return;
      card.style.display = 'block';
      tableWrap.textContent = 'Loading profiles…';
      try {
        const [profilesResponse, auditResponse] = await Promise.all([
          fetch(`${ORBIS_API_BASE}/api/voice/admin/voice-profiles`, { credentials: 'include' }),
          fetch(`${ORBIS_API_BASE}/api/voice/admin/voice-profile-audit`, { credentials: 'include' })
        ]);
        if (!profilesResponse.ok || !auditResponse.ok) throw new Error('System Manager session could not be verified.');
        const profiles = (await profilesResponse.json()).profiles || [];
        const audit = (await auditResponse.json()).audit || [];
        tableWrap.replaceChildren();
        const table = document.createElement('table'); table.className = 'results-table';
        table.innerHTML = '<thead><tr><th>User</th><th>Status</th><th>Enrolled</th><th>Action</th></tr></thead>';
        const tbody = document.createElement('tbody');
        profiles.forEach(profile => {
          const tr = document.createElement('tr');
          [profile.user_id, profile.is_active ? 'Active' : 'De-enrolled', profile.enrolled_at || ''].forEach(value => { const td = document.createElement('td'); td.textContent = String(value); tr.appendChild(td); });
          const action = document.createElement('td');
          if (profile.is_active) { const button = document.createElement('button'); button.textContent = 'De-enroll'; button.onclick = () => deEnrollVoice(profile.user_id); action.appendChild(button); }
          tr.appendChild(action); tbody.appendChild(tr);
        });
        table.appendChild(tbody); tableWrap.appendChild(table);
        auditWrap.replaceChildren();
        const heading = document.createElement('div'); heading.className = 'results-summary'; heading.textContent = 'Recent voice profile audit'; auditWrap.appendChild(heading);
        audit.forEach(item => { const row = document.createElement('div'); row.className = 'results-query'; row.textContent = `${item.occurred_at}: ${item.actor} ${item.action} ${item.user_id}`; auditWrap.appendChild(row); });
      } catch (error) { tableWrap.textContent = error.message; }
    }

    async function deEnrollVoice(userId) {
      if (!window.confirm(`De-enroll voice recognition for ${userId}? Their ERPNext account and business data will remain.`)) return;
      try {
        const response = await fetch(`${ORBIS_API_BASE}/api/voice/admin/voice-profiles/${encodeURIComponent(userId)}`, { method: 'DELETE', credentials: 'include' });
        const body = await response.json();
        if (!response.ok) throw new Error(body.detail || 'Could not de-enroll this profile.');
        await loadVoiceAdmin();
      } catch (error) { window.alert(error.message); }
    }

    /* Process Audio with Backend (Layers 2, 3, 4) */
    async function sendAudioToBackend(audioBlob, isManual = false, isWakeWordVerified = false) {
      if (isRequestProcessing) return;
      const requestId = ++activeRequestId;
      isRequestProcessing = true;
      activeAbortController = new AbortController();

      setOrbState('state-processing', 'Understanding your command...', 'faster-whisper & DSPy reasoning');

      const formData = new FormData();
      formData.append('audio', audioBlob, 'voice_query.webm');
      formData.append('file', audioBlob, 'voice_query.webm');
      formData.append('manual_trigger', isManual ? 'true' : 'false');
      formData.append('wake_word_verified', isWakeWordVerified ? 'true' : 'false');

      const sid = activeSessionId || (document.cookie.match(/(?:^|;\s*)sid=([^;]+)/) || [])[1] || '';
      if (sid) {
        formData.append('session_id', sid);
      }

      try {
        const resp = await fetch(`${ORBIS_API_BASE}/api/voice/process`, {
          method: 'POST',
          body: formData,
          credentials: 'include',
          signal: activeAbortController.signal
        });

        if (requestId !== activeRequestId) return;

        if (!resp.ok) {
          let errData = null;
          try { errData = await resp.json(); } catch (_) { errData = {}; }
          const errorMsg = (errData && (errData.response_text || errData.detail || errData.reason)) ||
            (resp.status === 409
              ? 'Another request is currently processing for this session. Please wait a moment.'
              : `Request failed (${resp.status})`);
          const subText = resp.status === 409 ? 'Session busy' : 'Backend error';
          setOrbState('state-error', errorMsg, subText);
          scheduleWakeWordRestart(4000);
          return;
        }

        const data = await resp.json();
        if (requestId !== activeRequestId) return;

        // Conclude network request processing before initiating audio playback
        isRequestProcessing = false;
        activeAbortController = null;

        const responseText = data.response_text || 'Completed.';

        const isAuthFailure = (data.status === 'unverified_speaker' || data.status === 'unauthorized_speaker' || data.status === 'ambiguous_speaker' || data.status === 'mismatched_speaker');

        if (isAuthFailure) {
          clearAuthenticatedUserUI();
        } else {
          if (data.session_id) {
            activeSessionId = data.session_id;
            activeSessionUser = data.authenticated_user || '';
            sessionStorage.setItem('activeSessionId', activeSessionId);
            sessionStorage.setItem('activeSessionUser', activeSessionUser);
            document.cookie = `sid=${activeSessionId}; path=/`;
          }

          if (data.biometric_grant) {
            activeBiometricToken = data.biometric_grant;
            sessionStorage.setItem('activeBiometricToken', activeBiometricToken);
          }

          if (data.authenticated_user && !currentAuthenticatedUser) {
            currentAuthenticatedUser = data;
            renderAuthenticatedUserCard(data);
          }
        }

        if (data.status === 'no_speech') {
          setOrbState('state-idle', 'No speech detected. Say “Orbis” to activate.');
          playAudioResponse(data.audio_base64, data.audio_format, () => scheduleWakeWordRestart(1200));
          return;
        }

        if (data.status === 'wake_word_required') {
          setOrbState('state-idle', 'Say “Orbis” to activate.');
          scheduleWakeWordRestart(2000);
          return;
        }

        if (data.status === 'unverified_speaker' || data.status === 'unauthorized_speaker') {
          setOrbState('state-error', responseText, 'Speaker verification failed');
          playAudioResponse(data.audio_base64, data.audio_format, () => {
            scheduleWakeWordRestart(3000);
          });
          return;
        }

        if (data.status === 'mismatched_speaker') {
          setOrbState('state-error', responseText, 'Voice does not match ERP session');
          playAudioResponse(data.audio_base64, data.audio_format, () => {
            scheduleWakeWordRestart(3000);
          });
          return;
        }

        if (data.status === 'ambiguous_speaker') {
          setOrbState('state-error', responseText, 'Multiple speaker profiles matched');
          playAudioResponse(data.audio_base64, data.audio_format, () => {
            scheduleWakeWordRestart(3500);
          });
          return;
        }

        if (data.status === 'session_unavailable') {
          clearAuthenticatedUserUI();
          setOrbState('state-error', responseText, 'Please use Manually Sign In, then try again');
          playAudioResponse(data.audio_base64, data.audio_format, () => scheduleWakeWordRestart(4000));
          return;
        }

        if (data.status === 'enrollment_required') {
          setOrbState('state-error', responseText, 'Voice enrollment required');
          playAudioResponse(data.audio_base64, data.audio_format, () => {
            openEnrollmentModal();
          });
          return;
        }

        // Render rich results card
        renderResultsCard(data.clean_query || data.transcript, data);
        handleAssistantResponse(data);

        setOrbState('state-speaking', responseText, `Result for ${data.authenticated_user || 'User'}`);
        playAudioResponse(data.audio_base64, data.audio_format, () => {
          setOrbState('state-idle', 'Listening for “Orbis”...', currentAuthenticatedUser ? `${currentAuthenticatedUser.full_name || currentAuthenticatedUser.user_id} (${currentAuthenticatedUser.department})` : 'Hands-free voice assistant ready');
          scheduleWakeWordRestart(400);
        });

      } catch (err) {
        if (requestId !== activeRequestId) return;
        if (err.name === 'AbortError') return;
        setOrbState('state-error', 'AI backend not reachable at 127.0.0.1:8000.');
        scheduleWakeWordRestart(4000);
      } finally {
        if (requestId === activeRequestId) {
          isRequestProcessing = false;
          activeAbortController = null;
        }
      }
    }

    /* Submit Text Query */
    async function submitQuery() {
      if (isCommandRecording || isRequestProcessing || currentOrbState === 'state-command-listening' || currentOrbState === 'state-vad-countdown' || currentOrbState === 'state-processing' || currentOrbState === 'state-transcribing' || currentOrbState === 'state-verifying' || currentOrbState === 'state-enrolling') {
        return;
      }

      const input = document.getElementById('query-input');
      const text = (input.value || '').trim();
      if (!text) return;

      // Stop any current TTS playback cleanly before submitting query
      if (currentAudioPlayback || currentOrbState === 'state-speaking') {
        stopTTSPlayback();
      }

      const requestId = ++activeRequestId;
      isRequestProcessing = true;
      activeAbortController = new AbortController();

      input.value = '';
      setOrbState('state-processing', `Processing: “${text}”`, 'Query submission');

      const sessionId = activeSessionId || getCookie('sid') || null;
      const biometricToken = activeBiometricToken || sessionStorage.getItem('activeBiometricToken') || null;
      activeBiometricToken = '';
      sessionStorage.removeItem('activeBiometricToken');

      try {
        const resp = await fetch(`${ORBIS_API_BASE}/api/voice/text-query`, {
          method: 'POST',
          headers: { 'Content-Type': 'application/json' },
          body: JSON.stringify({ query: text, session_id: sessionId, biometric_token: biometricToken }),
          credentials: 'include',
          signal: activeAbortController.signal
        });

        if (requestId !== activeRequestId) return;

        let data = null;
        try {
          data = await resp.json();
        } catch (_) {
          data = {};
        }

        if (requestId !== activeRequestId) return;

        if (!resp.ok) {
          const errorMsg = (data && (data.response_text || data.detail || data.reason)) ||
            (resp.status === 409
              ? 'Another request is currently processing for this session. Please wait a moment.'
              : `Service returned error ${resp.status}`);
          const subText = resp.status === 409 ? 'Session busy' : 'Request error';
          setOrbState('state-error', errorMsg, subText);
          scheduleWakeWordRestart(4000);
          return;
        }

        // Conclude network request processing before initiating audio playback
        isRequestProcessing = false;
        activeAbortController = null;

        const responseText = data.response_text || 'Processed successfully.';
        renderResultsCard(text, data);
        handleAssistantResponse(data);

        setOrbState('state-speaking', responseText, 'Text Result');
        playAudioResponse(data.audio_base64, data.audio_format, () => {
          setOrbState('state-idle', 'Listening for “Orbis”...', currentAuthenticatedUser ? `${currentAuthenticatedUser.full_name || currentAuthenticatedUser.user_id} (${currentAuthenticatedUser.department})` : 'Hands-free voice assistant ready');
          scheduleWakeWordRestart(400);
        });
      } catch (err) {
        if (requestId !== activeRequestId) return;
        if (err.name === 'AbortError') return;
        setOrbState('state-error', 'AI backend not available at 127.0.0.1:8000.');
        scheduleWakeWordRestart(4000);
      } finally {
        if (requestId === activeRequestId) {
          isRequestProcessing = false;
          activeAbortController = null;
        }
      }
    }

    /* ==========================================================================
       INTERACTIVE UNIVERSAL CRUD MODALS (Batch F14.2.1)
       ========================================================================== */
    function submitCustomQuery(text) {
      const input = document.getElementById('query-input');
      if (input) {
        input.value = text;
        submitQuery();
      }
    }

    function closeCrudModal() {
      const modal = document.getElementById('orbis-crud-modal');
      if (modal) modal.classList.remove('active');
      const body = document.getElementById('orbis-crud-modal-body');
      if (body) body.innerHTML = '';
      const footer = document.getElementById('orbis-crud-modal-footer');
      if (footer) footer.innerHTML = '';
    }

    function startFieldDictation(btn, input) {
      const SpeechRecognition = window.SpeechRecognition || window.webkitSpeechRecognition;
      if (!SpeechRecognition) {
        input.placeholder = "Voice dictation not supported in browser.";
        return;
      }
      if (btn._activeRecognition) {
        try { btn._activeRecognition.abort(); } catch (_) {}
        btn._activeRecognition = null;
      }
      const recognition = new SpeechRecognition();
      btn._activeRecognition = recognition;
      recognition.lang = navigator.language || "en-US";
      recognition.interimResults = false;
      recognition.maxAlternatives = 1;
      btn.classList.add("listening");
      recognition.onresult = (event) => {
        input.value = event.results[0][0].transcript;
        input.dispatchEvent(new Event("input", { bubbles: true }));
        input.focus();
      };
      recognition.onerror = () => {
        btn.classList.remove("listening");
      };
      recognition.onend = () => {
        btn._activeRecognition = null;
        btn.classList.remove("listening");
      };
      recognition.start();
    }

    function openDetailsModal(formData) {
      const modal = document.getElementById('orbis-crud-modal');
      const titleEl = document.getElementById('orbis-crud-title-text');
      const body = document.getElementById('orbis-crud-modal-body');
      const footer = document.getElementById('orbis-crud-modal-footer');
      if (!modal || !body || !footer) return;

      const doctype = formData.doctype || "Record";
      const op = (formData.operation || "create").toLowerCase();
      const prefilled = formData.prefilled || {};
      const mandatory = formData.mandatory_fields || [];
      const optional = formData.optional_fields || [];

      if (titleEl) {
        titleEl.innerText = `${op === 'update' ? 'Update ' : 'New '}${doctype} Details`;
      }

      body.innerHTML = '';
      footer.innerHTML = '';

      const instr = document.createElement('p');
      instr.className = 'modal-instruction';
      instr.style.marginBottom = '12px';
      instr.innerText = 'Please complete the required fields below or use the mic to speak values:';
      body.appendChild(instr);

      const fieldRefs = [];

      function createFieldElement(f, isMandatory) {
        const fn = f.fieldname;
        const label = f.label || fn;
        const ftype = f.fieldtype || "Data";
        const defVal = prefilled[fn] !== undefined ? prefilled[fn] : (f.default || "");
        const isReq = isMandatory && !f.default;

        const group = document.createElement('div');
        group.className = 'orbis-form-group';

        const lbl = document.createElement('label');
        lbl.className = 'orbis-form-label';
        lbl.innerHTML = `<span>${label}${isReq ? ' <span class="req-star">*</span>' : ''}</span>`;
        group.appendChild(lbl);

        const row = document.createElement('div');
        row.className = 'orbis-input-row';

        let inputEl;
        if (ftype === 'Select' && f.options && Array.isArray(f.options)) {
          inputEl = document.createElement('select');
          inputEl.className = 'orbis-form-select';
          inputEl.name = fn;
          f.options.forEach(opt => {
            const optEl = document.createElement('option');
            optEl.value = opt;
            optEl.innerText = opt;
            if (opt === defVal) optEl.selected = true;
            inputEl.appendChild(optEl);
          });
        } else {
          inputEl = document.createElement('input');
          inputEl.className = 'orbis-form-input';
          inputEl.name = fn;
          inputEl.type = (ftype === 'Date') ? 'date' : ((ftype === 'Float' || ftype === 'Currency' || ftype === 'Int') ? 'number' : 'text');
          inputEl.value = defVal;
          inputEl.placeholder = isReq ? `Enter ${label} (required)` : `Optional ${label.toLowerCase()}`;
        }
        row.appendChild(inputEl);

        if (inputEl.tagName === 'INPUT' && inputEl.type === 'text') {
          const micBtn = document.createElement('button');
          micBtn.type = 'button';
          micBtn.className = 'orbis-field-mic-btn';
          micBtn.innerText = '🎙';
          micBtn.setAttribute('title', `Speak ${label}`);
          micBtn.onclick = () => startFieldDictation(micBtn, inputEl);
          row.appendChild(micBtn);
        }

        group.appendChild(row);

        const errSpan = document.createElement('span');
        errSpan.className = 'orbis-field-error';
        errSpan.innerText = `${label} is required.`;
        group.appendChild(errSpan);

        inputEl.addEventListener('input', () => {
          inputEl.classList.remove('input-error');
          errSpan.classList.remove('visible');
        });

        return { group, inputEl, errSpan, isReq };
      }

      mandatory.forEach(f => {
        const ref = createFieldElement(f, true);
        body.appendChild(ref.group);
        fieldRefs.push(ref);
      });

      if (optional.length > 0) {
        const detailsEl = document.createElement('details');
        detailsEl.className = 'orbis-optional-accordion';
        const sumEl = document.createElement('summary');
        sumEl.className = 'orbis-optional-summary';
        sumEl.innerText = '+ Additional Fields (Optional)';
        detailsEl.appendChild(sumEl);

        const optContent = document.createElement('div');
        optContent.className = 'orbis-optional-content';
        optional.forEach(f => {
          const ref = createFieldElement(f, false);
          optContent.appendChild(ref.group);
          fieldRefs.push(ref);
        });
        detailsEl.appendChild(optContent);
        body.appendChild(detailsEl);
      }

      // Footer buttons
      const cancelBtn = document.createElement('button');
      cancelBtn.type = 'button';
      cancelBtn.className = 'btn-secondary';
      cancelBtn.innerText = 'Cancel';
      cancelBtn.onclick = () => {
        closeCrudModal();
        submitCustomQuery('cancel');
      };

      let skipBtn = null;
      if (optional.length > 0) {
        skipBtn = document.createElement('button');
        skipBtn.type = 'button';
        skipBtn.className = 'btn-secondary';
        skipBtn.style.color = '#70CCFF';
        skipBtn.innerText = 'Skip Optional';
        skipBtn.onclick = () => {
          closeCrudModal();
          submitCustomQuery('skip optional fields');
        };
      }

      const submitBtn = document.createElement('button');
      submitBtn.type = 'button';
      submitBtn.className = 'btn-primary';
      submitBtn.innerText = 'Continue';
      submitBtn.onclick = () => {
        const payload = {};
        let hasError = false;
        let firstErrInput = null;

        for (const ref of fieldRefs) {
          const val = (ref.inputEl.value || '').trim();
          if (ref.isReq && !val) {
            ref.inputEl.classList.add('input-error');
            ref.errSpan.classList.add('visible');
            if (!firstErrInput) firstErrInput = ref.inputEl;
            hasError = true;
          } else {
            ref.inputEl.classList.remove('input-error');
            ref.errSpan.classList.remove('visible');
          }
          if (val) {
            payload[ref.inputEl.name] = val;
          }
        }

        if (hasError) {
          if (firstErrInput) firstErrInput.focus();
          return;
        }

        closeCrudModal();
        submitCustomQuery(JSON.stringify(payload));
      };

      if (skipBtn) footer.appendChild(skipBtn);
      footer.appendChild(cancelBtn);
      footer.appendChild(submitBtn);

      modal.classList.add('active');
    }

    function openRecordSelectionModal(selectionData) {
      const modal = document.getElementById('orbis-crud-modal');
      const titleEl = document.getElementById('orbis-crud-title-text');
      const body = document.getElementById('orbis-crud-modal-body');
      const footer = document.getElementById('orbis-crud-modal-footer');
      if (!modal || !body || !footer) return;

      const doctype = selectionData.doctype || "Record";
      const matches = selectionData.matches || [];

      if (titleEl) {
        titleEl.innerText = `Select ${doctype} Record`;
      }

      body.innerHTML = '';
      footer.innerHTML = '';

      const instr = document.createElement('p');
      instr.className = 'modal-instruction';
      instr.style.marginBottom = '14px';
      instr.innerText = selectionData.prompt || `Multiple ${doctype} records matched. Please select the intended record:`;
      body.appendChild(instr);

      matches.forEach(item => {
        const itemEl = document.createElement('div');
        itemEl.className = 'orbis-select-item';

        const recordName = item.name || item;
        const details = item.title || item.details || item.supplier_name || item.customer_name || item.item_name || '';

        const titleSpan = document.createElement('div');
        titleSpan.className = 'orbis-select-item-title';
        titleSpan.innerText = recordName;
        itemEl.appendChild(titleSpan);

        if (details && details !== recordName) {
          const subSpan = document.createElement('div');
          subSpan.className = 'orbis-select-item-subtitle';
          subSpan.innerText = details;
          itemEl.appendChild(subSpan);
        }

        itemEl.onclick = () => {
          closeCrudModal();
          submitCustomQuery(recordName);
        };

        body.appendChild(itemEl);
      });

      const cancelBtn = document.createElement('button');
      cancelBtn.type = 'button';
      cancelBtn.className = 'btn-secondary';
      cancelBtn.innerText = 'Cancel';
      cancelBtn.onclick = () => {
        closeCrudModal();
        submitCustomQuery('cancel');
      };
      footer.appendChild(cancelBtn);

      modal.classList.add('active');
    }

    function openConfirmationModal(pendingOp) {
      const modal = document.getElementById('orbis-crud-modal');
      const titleEl = document.getElementById('orbis-crud-title-text');
      const body = document.getElementById('orbis-crud-modal-body');
      const footer = document.getElementById('orbis-crud-modal-footer');
      if (!modal || !body || !footer) return;

      const opType = (pendingOp.operation_type || 'OPERATION').toUpperCase();
      const doctype = pendingOp.doctype || 'Record';

      if (titleEl) {
        titleEl.innerText = `Review ${opType} — ${doctype}`;
      }

      body.innerHTML = '';
      footer.innerHTML = '';

      if (opType === 'DELETE') {
        const warnBox = document.createElement('div');
        warnBox.style.cssText = 'background:rgba(239,68,68,0.12); border:1px solid rgba(239,68,68,0.4); border-radius:10px; padding:14px; color:#fca5a5;';
        warnBox.innerHTML = `
          <div style="font-weight:700; font-size:14px; margin-bottom:6px; color:#f87171;">⚠️ Confirm Permanent Deletion</div>
          <div style="color:#f1f5f9; margin-bottom:8px;"><strong>Record:</strong> ${pendingOp.docname || 'Selected Record'} (${doctype})</div>
          <div>${pendingOp.consequences || 'This action will permanently delete the record from ERPNext. This operation cannot be undone.'}</div>
        `;
        body.appendChild(warnBox);

        const cancelBtn = document.createElement('button');
        cancelBtn.type = 'button';
        cancelBtn.className = 'btn-secondary';
        cancelBtn.innerText = 'Cancel';
        cancelBtn.onclick = () => {
          closeCrudModal();
          submitCustomQuery('cancel');
        };

        const delBtn = document.createElement('button');
        delBtn.type = 'button';
        delBtn.className = 'btn-danger';
        delBtn.innerText = '⚠️ Yes, Delete Permanently';
        delBtn.onclick = () => {
          closeCrudModal();
          submitCustomQuery('yes');
        };

        footer.appendChild(cancelBtn);
        footer.appendChild(delBtn);
      } else if (opType === 'UPDATE' && pendingOp.changes) {
        const sumP = document.createElement('p');
        sumP.style.cssText = 'margin-bottom:10px; font-size:13px; color:#cbd5e1;';
        sumP.innerText = pendingOp.summary || 'Please review the proposed changes:';
        body.appendChild(sumP);

        const table = document.createElement('table');
        table.className = 'orbis-diff-table';
        table.innerHTML = `<thead><tr><th>Field</th><th>Current Value</th><th>New Value</th></tr></thead><tbody>` +
          Object.entries(pendingOp.changes).map(([k, [oldVal, newVal]]) => `<tr><td><strong>${k}</strong></td><td>${oldVal || 'None'}</td><td><span style="color:#65e6cf;font-weight:600;">${newVal}</span></td></tr>`).join('') +
          `</tbody>`;
        body.appendChild(table);

        const cancelBtn = document.createElement('button');
        cancelBtn.type = 'button';
        cancelBtn.className = 'btn-secondary';
        cancelBtn.innerText = 'Cancel';
        cancelBtn.onclick = () => {
          closeCrudModal();
          submitCustomQuery('cancel');
        };

        const confBtn = document.createElement('button');
        confBtn.type = 'button';
        confBtn.className = 'btn-primary';
        confBtn.innerText = 'Confirm Update';
        confBtn.onclick = () => {
          closeCrudModal();
          submitCustomQuery('yes');
        };

        footer.appendChild(cancelBtn);
        footer.appendChild(confBtn);
      } else {
        const sumP = document.createElement('p');
        sumP.style.cssText = 'margin-bottom:10px; font-size:13px; color:#cbd5e1;';
        sumP.innerText = pendingOp.summary || 'Please review the proposed record:';
        body.appendChild(sumP);

        if (pendingOp.proposed_data) {
          const table = document.createElement('table');
          table.className = 'orbis-diff-table';
          table.innerHTML = `<thead><tr><th>Field</th><th>Proposed Value</th></tr></thead><tbody>` +
            Object.entries(pendingOp.proposed_data).map(([k, v]) => `<tr><td><strong>${k}</strong></td><td>${v}</td></tr>`).join('') +
            `</tbody>`;
          body.appendChild(table);
        }

        const cancelBtn = document.createElement('button');
        cancelBtn.type = 'button';
        cancelBtn.className = 'btn-secondary';
        cancelBtn.innerText = 'Cancel';
        cancelBtn.onclick = () => {
          closeCrudModal();
          submitCustomQuery('cancel');
        };

        const confBtn = document.createElement('button');
        confBtn.type = 'button';
        confBtn.className = 'btn-primary';
        confBtn.innerText = 'Confirm Create';
        confBtn.onclick = () => {
          closeCrudModal();
          submitCustomQuery('yes');
        };

        footer.appendChild(cancelBtn);
        footer.appendChild(confBtn);
      }

      modal.classList.add('active');
    }

    function handleAssistantResponse(data) {
      if (!data) return;
      const selectionData = data.selection_data || data.data?.selection_data || (data.selection_required ? data.data : null);
      if (selectionData && (data.selection_required || data.data?.selection_required)) {
        openRecordSelectionModal(selectionData);
      } else if (data.form_data && (data.form_required || data.data?.form_required)) {
        openDetailsModal(data.form_data);
      } else if (data.pending_operation && (data.confirmation_required || data.data?.confirmation_required)) {
        openConfirmationModal(data.pending_operation);
      } else {
        closeCrudModal();
      }
    }

    /* ==========================================================================
       LAYER 2D & LAYER 4: ENROLLMENT & AUTHENTICATED SESSION ESTABLISHMENT
       ========================================================================== */
    let enrollmentUserEmail = '';
    let enrollmentUserFullName = '';
    let emailAudioRecorder = null;
    let emailAudioChunks = [];
    let isEmailRecording = false;
    let emailVadInterval = null;
    let emailHasSpeech = false;
    let emailSilenceRemaining = VAD_ENDPOINT_SILENCE_SECONDS;
    let emailMaxRecordingTimeout = null;

    let currentSampleIndex = 1;
    let sampleBlobs = [];
    let sampleRecorder = null;
    let sampleAudioChunks = [];
    let isRecordingSample = false;
    let sampleTimer = null;
    let sampleSilenceInterval = null;
    let sampleHasSpeech = false;
    let sampleSilenceRemaining = VAD_ENDPOINT_SILENCE_SECONDS;

    const sampleReadingPhrases = [
      '“Orbis, check stock levels for car manufacturing materials.”',
      '“Orbis, show current balance for the assembly warehouse.”',
      '“Orbis, generate summary of pending purchase orders.”',
      '“Orbis, verify production inventory and engine supplies.”',
      '“Orbis, confirm my authorized speaker identity for ERPNext.”'
    ];

    function openEnrollmentModal() {
      stopWakeWordListener(); // Release microphone for dedicated enrollment dictation
      if (sampleTimer) { clearTimeout(sampleTimer); sampleTimer = null; }
      if (sampleRecorder && sampleRecorder.state !== 'inactive') { try { sampleRecorder.stop(); } catch (e) { } }
      if (emailAudioRecorder && emailAudioRecorder.state !== 'inactive') { try { emailAudioRecorder.stop(); } catch (e) { } }
      sampleBlobs = [];
      sampleAudioChunks = [];
      emailAudioChunks = [];
      currentSampleIndex = 1;
      document.getElementById('enrollment-modal').classList.add('active');
      setEnrollStep(1);
      setOrbState('state-enrolling', 'Voice Biometric Enrollment Active', '5-sample ECAPA calibration');
    }

    function closeEnrollmentModal() {
      document.getElementById('enrollment-modal').classList.remove('active');
      if (sampleTimer) { clearTimeout(sampleTimer); sampleTimer = null; }
      if (emailAudioRecorder && emailAudioRecorder.state !== 'inactive') {
        try { emailAudioRecorder.stop(); } catch (e) { }
      }
      if (sampleRecorder && sampleRecorder.state !== 'inactive') {
        try { sampleRecorder.stop(); } catch (e) { }
      }
      sampleBlobs = [];
      sampleAudioChunks = [];
      emailAudioChunks = [];
      setOrbState('state-idle');
      scheduleWakeWordRestart(500);
    }

    function setEnrollStep(stepNum) {
      for (let i = 1; i <= 4; i++) {
        const stepEl = document.getElementById(`enroll-step-${i}`);
        const nodeEl = document.getElementById(`step-node-${i}`);
        if (stepEl) stepEl.classList.remove('active');
        if (nodeEl) {
          nodeEl.classList.remove('active', 'completed');
          if (i < stepNum) nodeEl.classList.add('completed');
          else if (i === stepNum) nodeEl.classList.add('active');
        }
      }
      const activeStep = document.getElementById(`enroll-step-${stepNum}`);
      if (activeStep) activeStep.classList.add('active');

      if (stepNum === 2) {
        document.getElementById('pwd-email-display').innerText = enrollmentUserEmail;
        document.getElementById('enroll-password-input').value = '';
        document.getElementById('enroll-password-input').focus();
      } else if (stepNum === 3) {
        currentSampleIndex = 1;
        sampleBlobs = [];
        updateSampleUI();
      }
    }

    /* Dedicated Voice Email Dictation (Local faster-whisper) */
    async function toggleEmailVoiceDictation() {
      const micBtn = document.getElementById('email-mic-btn');
      const micStatus = document.getElementById('email-mic-status');

      if (isEmailRecording) {
        if (emailVadInterval) clearInterval(emailVadInterval);
        if (emailMaxRecordingTimeout) clearTimeout(emailMaxRecordingTimeout);
        if (emailAudioRecorder && emailAudioRecorder.state !== 'inactive') {
          emailAudioRecorder.stop();
        }
        emailVadInterval = null;
        emailMaxRecordingTimeout = null;
        isEmailRecording = false;
        micBtn.classList.remove('recording');
        micStatus.innerText = 'Transcribing voice dictation...';
        return;
      }

      const ok = await initPersistentMic();
      if (!ok) return;

      try {
        emailAudioChunks = [];
        emailAudioRecorder = new MediaRecorder(persistentMicStream);

        emailAudioRecorder.ondataavailable = (e) => {
          if (e.data && e.data.size > 0) emailAudioChunks.push(e.data);
        };

        emailAudioRecorder.onstop = async () => {
          if (emailVadInterval) clearInterval(emailVadInterval);
          if (emailMaxRecordingTimeout) clearTimeout(emailMaxRecordingTimeout);
          emailVadInterval = null;
          emailMaxRecordingTimeout = null;
          const blob = new Blob(emailAudioChunks, { type: emailAudioRecorder.mimeType || 'audio/webm' });
          micStatus.innerText = 'Processing with local faster-whisper...';

          const formData = new FormData();
          formData.append('audio', blob, 'email_dictation.webm');

          try {
            const resp = await fetch(`${ORBIS_API_BASE}/api/voice/dictate-email`, {
              method: 'POST',
              body: formData,
              credentials: 'include'
            });
            const data = await resp.json();
            if (data.is_valid_format && data.interpreted_email) {
              document.getElementById('enroll-email-input').value = data.interpreted_email;
              enrollmentUserEmail = data.interpreted_email;
              micStatus.innerText = `Interpreted: ${data.interpreted_email}`;
              playAudioResponse(data.audio_base64, data.audio_format);
            } else {
              micStatus.innerText = data.response_text || 'Could not parse a valid email. Please type below.';
              playAudioResponse(data.audio_base64, data.audio_format);
            }
          } catch (e) {
            micStatus.innerText = 'Transcription error. Please type email directly.';
          }
        };

        emailAudioRecorder.start();
        isEmailRecording = true;
        emailHasSpeech = false;
        emailSilenceRemaining = VAD_ENDPOINT_SILENCE_SECONDS;
        micBtn.classList.add('recording');
        micStatus.innerText = 'Listening... Say your email; recording ends after three seconds of silence';
        emailVadInterval = setInterval(() => {
          if (!isEmailRecording) return;
          if (currentPhysicalRMS >= SPEECH_RMS_THRESHOLD) {
            emailHasSpeech = true;
            emailSilenceRemaining = VAD_ENDPOINT_SILENCE_SECONDS;
          } else if (emailHasSpeech) {
            emailSilenceRemaining -= 0.25;
            micStatus.innerText = `Silence detected... processing in ${Math.max(0, Math.ceil(emailSilenceRemaining))}s`;
            if (emailSilenceRemaining <= 0) toggleEmailVoiceDictation();
          }
        }, 250);
        emailMaxRecordingTimeout = setTimeout(() => {
          if (isEmailRecording) toggleEmailVoiceDictation();
        }, 60000);

      } catch (err) {
        micStatus.innerText = 'Microphone access error.';
      }
    }

    function proceedToStep2() {
      const emailVal = (document.getElementById('enroll-email-input').value || '').trim();
      if (!emailVal) {
        alert('Please enter your registered ERPNext email address or username.');
        return;
      }
      enrollmentUserEmail = emailVal;
      setEnrollStep(2);
    }

    /* Verify Password, Establish Genuine ERPNext Session, Check frappe.auth.get_logged_user */
    async function verifyPasswordAndEstablishSession() {
      const pwdInput = document.getElementById('enroll-password-input');
      const pwdVal = pwdInput.value;
      const errMsg = document.getElementById('pwd-error-msg');
      const btn = document.getElementById('btn-verify-pwd');

      errMsg.style.display = 'none';
      if (!pwdVal) {
        errMsg.innerText = 'Please enter your ERPNext password.';
        errMsg.style.display = 'block';
        return;
      }

      btn.disabled = true;
      btn.innerText = 'Authenticating with ERPNext...';

      try {
        // 1. Establish Native Browser Frappe Session (Same-Origin call to /api/method/login)
        const frappeForm = new FormData();
        frappeForm.append('usr', enrollmentUserEmail);
        frappeForm.append('pwd', pwdVal);

        const frappeResp = await fetch('/api/method/login', {
          method: 'POST',
          body: frappeForm,
          credentials: 'include'
        });

        // 2. Also verify credentials against backend API
        const backendResp = await fetch(`${ORBIS_API_BASE}/api/voice/verify-credentials`, {
          method: 'POST',
          headers: { 'Content-Type': 'application/json' },
          body: JSON.stringify({ user_id: enrollmentUserEmail, password: pwdVal }),
          credentials: 'include'
        });

        // Wipe password immediately from DOM
        pwdInput.value = '';

        const backendData = await backendResp.json();
        if (!backendData.is_valid) {
          errMsg.innerText = backendData.reason || 'Invalid ERPNext password.';
          errMsg.style.display = 'block';
          btn.disabled = false;
          btn.innerText = 'Verify & Establish Session →';
          playAudioResponse(backendData.audio_base64, backendData.audio_format);
          return;
        }

        // Canonicalize user ID from verified ERPNext identity
        if (backendData.user_id) {
          enrollmentUserEmail = backendData.user_id;
        }

        // Store active authenticated session ID
        if (backendData.session_id) {
          activeSessionId = backendData.session_id;
          sessionStorage.setItem('activeSessionId', activeSessionId);
          sessionStorage.setItem('activeSessionUser', backendData.user_id || enrollmentUserEmail);
          document.cookie = `sid=${backendData.session_id}; path=/`;
        }

        // 3. Independent Verification: Call frappe.auth.get_logged_user to prove active session!
        const sessionCheck = await fetch('/api/method/frappe.auth.get_logged_user', { credentials: 'include' });
        const sessionData = await sessionCheck.json().catch(() => ({}));
        console.log('[Orbis ERPNext Session] Authenticated user confirmed:', sessionData.message);

        enrollmentUserFullName = backendData.full_name || enrollmentUserEmail;

        playAudioResponse(backendData.audio_base64, backendData.audio_format, () => {
          setEnrollStep(3);
        });

      } catch (err) {
        pwdInput.value = '';
        errMsg.innerText = 'Connection error verifying credentials.';
        errMsg.style.display = 'block';
        btn.disabled = false;
        btn.innerText = 'Verify & Establish Session →';
      }
    }

    /* Record 5 Voice Samples for ECAPA-TDNN */
    function updateSampleUI() {
      document.getElementById('reading-phrase').innerText = sampleReadingPhrases[currentSampleIndex - 1] || sampleReadingPhrases[0];
      document.getElementById('sample-record-status').innerText = `Click mic to record Sample ${currentSampleIndex} of 5`;

      for (let i = 1; i <= 5; i++) {
        const dot = document.getElementById(`sdot-${i}`);
        if (dot) {
          dot.classList.remove('done', 'recording');
          if (i < currentSampleIndex) dot.classList.add('done');
        }
      }
    }

    async function toggleSampleRecording() {
      const btn = document.getElementById('sample-record-btn');
      const statusLbl = document.getElementById('sample-record-status');
      const currentDot = document.getElementById(`sdot-${currentSampleIndex}`);

      if (isRecordingSample) {
        if (sampleTimer) {
          clearTimeout(sampleTimer);
          sampleTimer = null;
        }
        if (sampleSilenceInterval) {
          clearInterval(sampleSilenceInterval);
          sampleSilenceInterval = null;
        }
        if (sampleRecorder && sampleRecorder.state !== 'inactive') {
          sampleRecorder.stop();
        }
        isRecordingSample = false;
        btn.classList.remove('recording');
        if (currentDot) currentDot.classList.remove('recording');
        return;
      }

      const ok = await initPersistentMic();
      if (!ok) return;

      try {
        sampleAudioChunks = [];
        sampleRecorder = new MediaRecorder(persistentMicStream);
        const sampleStartTime = Date.now();

        sampleRecorder.ondataavailable = (e) => {
          if (e.data && e.data.size > 0) sampleAudioChunks.push(e.data);
        };

        sampleRecorder.onstop = async () => {
          if (sampleSilenceInterval) {
            clearInterval(sampleSilenceInterval);
            sampleSilenceInterval = null;
          }
          if (sampleTimer) {
            clearTimeout(sampleTimer);
            sampleTimer = null;
          }
          const durationSec = (Date.now() - sampleStartTime) / 1000;
          const blob = new Blob(sampleAudioChunks, { type: sampleRecorder.mimeType || 'audio/webm' });

          if (durationSec < 1.0 || blob.size < 1500) {
            statusLbl.innerText = `Sample too short (${durationSec.toFixed(1)}s). Please read the phrase aloud and clearly.`;
            if (currentDot) currentDot.classList.remove('recording');
            return;
          }

          sampleBlobs.push(blob);
          statusLbl.innerText = `Sample ${currentSampleIndex} captured (${durationSec.toFixed(1)}s, ${(blob.size / 1024).toFixed(1)}KB)`;

          if (currentDot) {
            currentDot.classList.remove('recording');
            currentDot.classList.add('done');
          }

          if (currentSampleIndex < 5) {
            currentSampleIndex++;
            updateSampleUI();
          } else {
            await submitAllSamplesToEnrollment();
          }
        };

        sampleRecorder.start();
        isRecordingSample = true;
        sampleHasSpeech = false;
        sampleSilenceRemaining = VAD_ENDPOINT_SILENCE_SECONDS;
        btn.classList.add('recording');
        if (currentDot) currentDot.classList.add('recording');
        statusLbl.innerText = `Recording Sample ${currentSampleIndex} of 5... Read the phrase; recording ends after three seconds of silence`;

        sampleSilenceInterval = setInterval(() => {
          if (!isRecordingSample) return;
          if (currentPhysicalRMS >= SPEECH_RMS_THRESHOLD) {
            sampleHasSpeech = true;
            sampleSilenceRemaining = VAD_ENDPOINT_SILENCE_SECONDS;
            statusLbl.innerText = `Speech detected. Keep speaking; recording ends after three seconds of silence.`;
          } else if (sampleHasSpeech) {
            sampleSilenceRemaining -= 0.25;
            statusLbl.innerText = `Silence detected... saving sample in ${Math.max(0, Math.ceil(sampleSilenceRemaining))}s`;
            if (sampleSilenceRemaining <= 0) toggleSampleRecording();
          }
        }, 250);

        // Safety cap in case the microphone detects constant background noise.
        sampleTimer = setTimeout(() => {
          if (isRecordingSample) toggleSampleRecording();
        }, 60000);

      } catch (e) {
        statusLbl.innerText = 'Microphone error recording sample.';
      }
    }

    async function submitAllSamplesToEnrollment() {
      const statusLbl = document.getElementById('sample-record-status');
      statusLbl.innerText = 'Calibrating 5-sample voice samples for your profile...';
      setOrbState('state-enrolling', 'Calibrating SpeechBrain ECAPA-TDNN voiceprint...', '192-dim neural embeddings');

      const formData = new FormData();
      formData.append('user_id', enrollmentUserEmail);
      const effectiveSid = activeSessionId || sessionStorage.getItem('activeSessionId') || (document.cookie.match(/(?:^|;\s*)sid=([^;]+)/) || [])[1] || '';
      if (effectiveSid) {
        formData.append('session_id', effectiveSid);
      }
      formData.append('sample1', sampleBlobs[0], 'sample1.webm');
      formData.append('sample2', sampleBlobs[1], 'sample2.webm');
      formData.append('sample3', sampleBlobs[2], 'sample3.webm');
      if (sampleBlobs[3]) formData.append('sample4', sampleBlobs[3], 'sample4.webm');
      if (sampleBlobs[4]) formData.append('sample5', sampleBlobs[4], 'sample5.webm');

      try {
        const resp = await fetch(`${ORBIS_API_BASE}/api/voice/enroll`, {
          method: 'POST',
          body: formData,
          credentials: 'include'
        });

        if (!resp.ok) {
          const err = await resp.json().catch(() => ({}));
          statusLbl.innerText = `Enrollment error: ${err.detail || 'Failed'}. Please click mic to re-record clean samples.`;
          setOrbState('state-error', 'Enrollment failed.');
          sampleBlobs = [];
          currentSampleIndex = 1;
          updateSampleUI();
          return;
        }

        const data = await resp.json();
        if (data.status && data.status !== 'success') {
          statusLbl.innerText = `Enrollment error: ${data.detail || data.message || 'Biometric enrollment failed'}. Please click mic to re-record clean samples.`;
          setOrbState('state-error', 'Enrollment failed.');
          sampleBlobs = [];
          currentSampleIndex = 1;
          updateSampleUI();
          return;
        }

        if (data.session_id) {
          activeSessionId = data.session_id;
          sessionStorage.setItem('activeSessionId', activeSessionId);
          sessionStorage.setItem('activeSessionUser', data.user_id || enrollmentUserEmail);
          document.cookie = `sid=${activeSessionId}; path=/`;
        }
        if (data.full_name) {
          enrollmentUserFullName = data.full_name;
        }
        currentAuthenticatedUser = data;

        try {
          renderAuthenticatedUserCard(data);
        } catch (cardErr) {
          console.warn('[Orbis Enrollment] User card render warning:', cardErr);
        }

        const finalMsgEl = document.getElementById('enroll-final-msg');
        if (finalMsgEl) {
          finalMsgEl.innerText = data.welcome_message ||
            'Your account and voice have been successfully registered. Next time, simply say Orbis and I will recognize you automatically.';
        }

        statusLbl.innerText = 'Voice profile registered successfully!';
        setEnrollStep(4);
        setOrbState('state-authenticated', `Registered: ${data.full_name || data.user_id}`, 'Biometrics calibrated');

        if (data.audio_base64) {
          try {
            playAudioResponse(data.audio_base64, data.audio_format);
          } catch (audioErr) {
            console.warn('[Orbis Enrollment] Audio response playback warning:', audioErr);
          }
        }

      } catch (err) {
        console.error('[Orbis Enrollment] Submission error:', err);
        statusLbl.innerText = 'Network error saving voice profile.';
      }
    }

    function finishEnrollment() {
      closeEnrollmentModal();
      setOrbState('state-authenticated', `Ready: ${enrollmentUserFullName || enrollmentUserEmail}`, 'Say “Orbis” to speak your command');
      resetInactivityTimer();
    }

    /* Auto-initialize persistent mic and start hands-free wake-word listener on load */
    window.addEventListener('DOMContentLoaded', async () => {
      document.querySelectorAll('.logout-btn').forEach(btn => {
        btn.addEventListener('click', () => {
          sessionStorage.removeItem('activeSessionId');
          activeSessionId = '';
          currentAuthenticatedUser = null;
        });
      });
      await syncActiveSession();
      const ok = await initPersistentMic();
      if (ok) {
        startAmbientWakeWord();
      }
    });
  </script>
</body>

</html>
'''


def deploy_portal_files():
    """Deploy orbis.py and orbis.html to erpnext/www directory."""
    print("  [1/4] Deploying Portal Files to erpnext/www/...")
    
    CONTAINER_WWW_DIR.mkdir(parents=True, exist_ok=True)
    
    py_path = CONTAINER_WWW_DIR / "orbis.py"
    with open(py_path, "w", encoding="utf-8") as f:
        f.write(ORBIS_PY_CONTENT)
    print(f"    [CREATED] {py_path}")

    html_path = CONTAINER_WWW_DIR / "orbis.html"
    with open(html_path, "w", encoding="utf-8") as f:
        maintained_html = Path("/tmp/orbis.html")
        f.write(maintained_html.read_text(encoding="utf-8") if maintained_html.exists() else ORBIS_HTML_CONTENT)
    print(f"    [CREATED] {html_path}")

    api_path = Path("/home/frappe/frappe-bench/apps/erpnext/erpnext/orbis_api.py")
    with open(api_path, "w", encoding="utf-8") as f:
        f.write(ORBIS_API_CONTENT)
    print(f"    [CREATED] {api_path}")


def configure_website_home_page(enable: bool = True):
    """Set home_page = 'orbis' in Website Settings so root / routes to Orbis portal."""
    action = "Setting" if enable else "Resetting"
    print(f"  [2/4] {action} Website Settings home_page...")
    
    target = "orbis" if enable else ""
    frappe.db.set_single_value("Website Settings", "home_page", target)
    frappe.clear_cache()
    print(f"    [OK] Website Settings home_page = '{target}'")


def configure_stock_workspace_shortcut(enable: bool = True):
    """Add or remove 'Orbis AI Portal' shortcut in Stock workspace."""
    action = "Adding" if enable else "Removing"
    print(f"  [3/4] {action} Stock Workspace shortcut...")

    if not frappe.db.exists("Workspace", "Stock"):
        print("    [NOTICE] Workspace 'Stock' not found. Skipping.")
        return

    ws = frappe.get_doc("Workspace", "Stock")
    label = "Orbis AI Portal"
    
    ws.shortcuts = [s for s in ws.shortcuts if s.label != label]
    
    if enable:
        ws.append("shortcuts", {
            "type": "URL",
            "url": "/",
            "label": label,
            "color": "Cyan"
        })
        print(f"    [ADDED] Shortcut '{label}' -> '/'")
    else:
        print(f"    [REMOVED] Shortcut '{label}'")

    ws.save(ignore_permissions=True)


def verify_routing():
    """Verify that root, login, and app routes resolve correctly."""
    print("  [4/4] Verifying Route Resolution...")
    from frappe.website.path_resolver import PathResolver
    
    r_root = PathResolver("/").resolve()[0]
    r_login = PathResolver("/login").resolve()[0]
    r_app = PathResolver("/app").resolve()[0]

    print(f"    Route '/'      -> '{r_root}' (Expected: 'orbis')")
    print(f"    Route '/login' -> '{r_login}' (Expected: 'login')")
    print(f"    Route '/app'   -> '{r_app}' (Expected: '/desk')")

    assert r_root == "orbis", f"Root route resolution mismatch: {r_root}"
    assert r_login == "login", f"Login route resolution mismatch: {r_login}"
    assert r_app == "/desk", f"App route resolution mismatch: {r_app}"
    print("    [PASS] All routes verified successfully!")


def run():
    print("=" * 80)
    print("  ORBIS ERP - STEP 32: SETUP ORBIS PRE-LOGIN PORTAL (LAYERS 1–4)")
    print("=" * 80)

    deploy_portal_files()
    configure_website_home_page(enable=True)
    configure_stock_workspace_shortcut(enable=True)
    verify_routing()

    frappe.db.commit()
    print("\n" + "=" * 80)
    print("  STEP 32 COMPLETE: PUBLIC ORBIS PORTAL IS ACTIVE AT http://localhost:8080/")
    print("=" * 80)


def main():
    frappe.init(site="frontend", sites_path="/home/frappe/frappe-bench/sites")
    frappe.connect()
    try:
        run()
    finally:
        frappe.destroy()


if __name__ == "__main__":
    main()
