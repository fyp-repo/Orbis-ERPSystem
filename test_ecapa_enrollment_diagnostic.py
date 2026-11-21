import sys
import asyncio
import io
import base64
import numpy as np
from pathlib import Path

backend_dir = Path(r"E:\Orbis-GitHub\Orbis-updated\ai-backend")
if str(backend_dir) not in sys.path:
    sys.path.insert(0, str(backend_dir))

from app.voice.tts_engine import TTSEngine
from app.voice.audio_processor import AudioProcessor
from app.voice.speaker_verifier import SpeakerVerifier

async def test_realistic_audio():
    print("=" * 70)
    print("TEST: Realistic Audio with Lead/Trail Pauses & Background Noise")
    print("=" * 70)

    tts = TTSEngine(voice="en-US-AriaNeural")
    ap = AudioProcessor()
    sv = SpeakerVerifier()

    phrases = [
        "Orbis, check stock levels for car manufacturing materials.",
        "Orbis, show current balance for the assembly warehouse.",
        "Orbis, generate summary of pending purchase orders.",
        "Orbis, verify production inventory and engine supplies.",
        "Orbis, confirm my authorized speaker identity for ERPNext."
    ]

    samples = []
    for p in phrases:
        res = await tts.synthesize(p)
        audio, sr = ap.load_audio(base64.b64decode(res["audio_base64"]))
        # Add 0.8s silence at start and 0.8s silence at end
        lead_silence = np.zeros(int(sr * 0.8), dtype=np.float32)
        trail_silence = np.zeros(int(sr * 0.8), dtype=np.float32)
        # Add ambient room noise (RMS ~0.005)
        raw_combined = np.concatenate([lead_silence, audio, trail_silence])
        room_noise = np.random.normal(0, 0.005, len(raw_combined)).astype(np.float32)
        full = raw_combined + room_noise
        samples.append((full, sr))

    print("\n--- Current VAD Trimming Behavior ---")
    vad_samples = []
    for i, (s, sr) in enumerate(samples):
        v = ap.process_vad(s)
        t = v["trimmed_audio"] if v.get("has_speech") else s
        vad_samples.append(t)
        print(f"Sample {i+1}: raw {len(s)/sr:.2f}s -> trimmed {len(t)/sr:.2f}s, speech_ratio={v['speech_ratio']:.2f}")

    embs = [sv.extract_embedding(s) for s in vad_samples]
    scores = []
    for i in range(len(embs)):
        for j in range(i+1, len(embs)):
            sim = sv.cosine_similarity(embs[i], embs[j])
            scores.append(sim)
            print(f"  Pair ({i+1}, {j+1}) similarity: {sim:.4f}")
    mean_score = float(np.mean(scores))
    print(f"\nMean consistency with CURRENT VAD: {mean_score:.4f}")

    # Now test with collect_chunks (pure speech concatenation)
    print("\n--- Testing with Silero collect_chunks (Pure Speech Extraction) ---")
    (get_speech_timestamps, _, _, _, collect_chunks) = AudioProcessor._silero_utils
    import torch
    collected_samples = []
    for i, (s, sr) in enumerate(samples):
        tensor = torch.from_numpy(s)
        ts = get_speech_timestamps(
            tensor,
            AudioProcessor._silero_model,
            sampling_rate=16000,
            threshold=0.4,
            min_speech_duration_ms=250,
            min_silence_duration_ms=100,
        )
        if ts:
            speech_tensor = collect_chunks(ts, tensor)
            clean_s = speech_tensor.numpy().astype(np.float32)
        else:
            clean_s = s
        collected_samples.append(clean_s)
        print(f"Sample {i+1}: speech chunks collected -> {len(clean_s)/sr:.2f}s (from raw {len(s)/sr:.2f}s)")

    embs_clean = [sv.extract_embedding(s) for s in collected_samples]
    clean_scores = []
    for i in range(len(embs_clean)):
        for j in range(i+1, len(embs_clean)):
            sim = sv.cosine_similarity(embs_clean[i], embs_clean[j])
            clean_scores.append(sim)
            print(f"  Clean pair ({i+1}, {j+1}) similarity: {sim:.4f}")
    clean_mean = float(np.mean(clean_scores))
    print(f"\nMean consistency with collect_chunks: {clean_mean:.4f} (Difference: +{clean_mean - mean_score:+.4f})")

if __name__ == "__main__":
    asyncio.run(test_realistic_audio())
