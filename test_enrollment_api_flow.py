import asyncio
import io
import json
import base64
import requests
import numpy as np
from pathlib import Path
import wave

BASE_URL = "http://127.0.0.1:8000"

def make_wav_bytes(duration_sec=3.0, freq=220.0, sample_rate=16000, noise=0.01):
    t = np.linspace(0, duration_sec, int(sample_rate * duration_sec), endpoint=False, dtype=np.float32)
    sig = 0.4 * np.sin(2 * np.pi * freq * t) + noise * np.random.randn(len(t)).astype(np.float32)
    sig_int16 = (np.clip(sig, -1.0, 1.0) * 32767).astype(np.int16)
    buf = io.BytesIO()
    with wave.open(buf, 'wb') as wf:
        wf.setnchannels(1)
        wf.setsampwidth(2)
        wf.setframerate(sample_rate)
        wf.writeframes(sig_int16.tobytes())
    return buf.getvalue()

async def generate_five_samples():
    import sys
    sys.path.insert(0, r"E:\Orbis-GitHub\Orbis-updated\ai-backend")
    from app.voice.tts_engine import TTSEngine
    tts = TTSEngine(voice="en-US-AriaNeural")
    
    phrases = [
        "Orbis, check stock levels for car manufacturing materials.",
        "Orbis, show current balance for the assembly warehouse.",
        "Orbis, generate summary of pending purchase orders.",
        "Orbis, verify production inventory and engine supplies.",
        "Orbis, confirm my authorized speaker identity for ERPNext."
    ]
    
    sample_bytes_list = []
    for p in phrases:
        res = await tts.synthesize(p)
        sample_bytes_list.append(base64.b64decode(res["audio_base64"]))
    return sample_bytes_list

def run_test():
    print("=" * 80)
    print("  TEST: Live 5-Sample Biometric Enrollment & Response Schema Verification")
    print("=" * 80)
    
    print("\n[Step 1] Synthesizing 5 realistic human voice samples using Edge-TTS (en-US-AriaNeural)...")
    samples = asyncio.run(generate_five_samples())
    print(f"  Generated {len(samples)} distinct voice samples.")
    
    print("\n[Step 2] Sending POST /api/voice/enroll to AI backend...")
    files = {
        f"sample{i+1}": (f"sample{i+1}.wav", s, "audio/wav")
        for i, s in enumerate(samples)
    }
    data = {
        "user_id": "sales.officer@orbis.test",
        "session_id": "test_session_id_123"
    }
    
    resp = requests.post(f"{BASE_URL}/api/voice/enroll", data=data, files=files, timeout=30)
    print(f"  HTTP Status Code: {resp.status_code}")
    assert resp.status_code == 200, f"Enrollment returned error: {resp.status_code} - {resp.text}"
    
    resp_data = resp.json()
    print("\n[Step 3] Validating Backend Response Schema:")
    print(json.dumps({k: v for k, v in resp_data.items() if k != "audio_base64"}, indent=2))
    
    assert resp_data.get("status") == "success", f"Expected status 'success', got {resp_data.get('status')}"
    assert resp_data.get("samples_enrolled") == 5, f"Expected 5 samples, got {resp_data.get('samples_enrolled')}"
    assert resp_data.get("user_id") == "sales.officer@orbis.test"
    assert resp_data.get("full_name") == "Ali Khan", f"Expected 'Ali Khan', got {resp_data.get('full_name')}"
    assert resp_data.get("department") == "Sales & Distribution"
    assert "Sales" in resp_data.get("authorized_modules", [])
    assert resp_data.get("consistency_score") >= 0.55, f"Score below 0.55: {resp_data.get('consistency_score')}"
    assert "Your account and voice have been successfully registered." in resp_data.get("welcome_message", "")
    assert len(resp_data.get("audio_base64", "")) > 1000
    
    print("\n  --> Biometric Consistency Score:", resp_data.get("consistency_score"))
    print("  --> Minimum Threshold:", resp_data.get("threshold"))
    print("  --> Welcome Message:", resp_data.get("welcome_message"))
    print("\n[PASS] 5-Sample Enrollment & Response Contract 100% Verified!")

if __name__ == "__main__":
    run_test()

