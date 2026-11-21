import asyncio
import base64
import sys
import sqlite3
import numpy as np
from pathlib import Path

backend_dir = Path(r"E:\Orbis-GitHub\Orbis-updated\ai-backend")
if str(backend_dir) not in sys.path:
    sys.path.insert(0, str(backend_dir))

from app.voice.tts_engine import TTSEngine
from app.voice.audio_processor import AudioProcessor
from app.voice.speaker_verifier import SpeakerVerifier

async def setup_profiles():
    print("=" * 80)
    print("  CALIBRATING DISTINCT EMPLOYEE VOICEPRINTS IN ORBIS ERP")
    print("=" * 80)

    db_path = backend_dir / "voice_profiles.db"
    sv = SpeakerVerifier(db_path=db_path)
    ap = AudioProcessor()

    # 1. Clean up orphan / non-ERPNext test records
    print("\n[Step 1] Purging orphan test profiles...")
    with sqlite3.connect(db_path) as conn:
        c = conn.cursor()
        c.execute("DELETE FROM voice_profiles WHERE user_id = 'test.diagnostic@orbis.test'")
        conn.commit()
    print("  Purged 'test.diagnostic@orbis.test' (not a Frappe user).")

    # 2. Calibrate Hassan Malik (production.manager@orbis.test) with distinct male baritone voice (en-US-GuyNeural)
    print("\n[Step 2] Synthesizing 5 samples for Hassan Malik (production.manager@orbis.test) using en-US-GuyNeural...")
    tts_male = TTSEngine(voice="en-US-GuyNeural")
    prod_phrases = [
        "Orbis, show current work orders in production.",
        "Orbis, check manufacturing status for vehicle assembly.",
        "Orbis, verify assembly line workstations and operations.",
        "Orbis, report job card progress for the car chassis.",
        "Orbis, confirm production manager biometric identity."
    ]

    prod_samples = []
    for p in prod_phrases:
        res = await tts_male.synthesize(p)
        audio_float32, _ = ap.load_audio(base64.b64decode(res["audio_base64"]))
        vad = ap.process_vad(audio_float32)
        trimmed = vad["trimmed_audio"] if vad["has_speech"] else audio_float32
        prod_samples.append(trimmed)

    # First remove the old duplicate embedding for production.manager so we can enroll cleanly
    sv.delete_profile("production.manager@orbis.test")

    res_prod = sv.enroll_speaker(
        user_id="production.manager@orbis.test",
        audio_samples=prod_samples,
        session_id="prod_mgr_session_verified"
    )
    print(f"  Enrolled Hassan Malik: consistency score = {res_prod['consistency_score']:.4f}")

    # 3. Verify Database State & Pairwise Cross-Speaker Similarities
    print("\n[Step 3] Validating Database Profiles & Cross-Speaker Discrimination:")
    profiles = sv.get_all_active_profiles()
    for uid, emb in profiles.items():
        print(f"  Employee: {uid} | Dim: {len(emb)} | Norm: {np.linalg.norm(emb):.4f}")

    uids = list(profiles.keys())
    for i in range(len(uids)):
        for j in range(i + 1, len(uids)):
            u1, u2 = uids[i], uids[j]
            sim = sv.cosine_similarity(profiles[u1], profiles[u2])
            print(f"\n  --> Cross-Speaker Similarity: {u1} <--> {u2}: {sim:.4f}")
            assert sim < 0.40, f"Cross-speaker similarity too high ({sim:.4f})!"
            print(f"      [PASS] Non-overlapping biometric space (sim {sim:.4f} << threshold {sv.threshold})")

    # 4. Verify Collision Detection at Enrollment Time
    print("\n[Step 4] Verifying Collision Prevention on Duplicate Enrollment Attempt...")
    try:
        # Attempt to enroll a third user using the exact same male voice (en-US-GuyNeural)
        sv.enroll_speaker("storekeeper@orbis.test", prod_samples)
        print("  [FAIL] Expected collision ValueError was not raised!")
    except ValueError as ve:
        print(f"  [PASS] Correctly blocked voice collision: {ve}")

if __name__ == "__main__":
    asyncio.run(setup_profiles())

