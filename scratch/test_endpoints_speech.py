import asyncio
import io
import sys
sys.path.insert(0, r"e:\orbis-Erp\ai-backend")
import requests
from app.voice.tts_engine import TTSEngine
from app.voice.audio_processor import AudioProcessor

async def test_speech():
    tts = TTSEngine()
    audio_proc = AudioProcessor()

    # 1. Test dictate-email with "hr dot manager at orbis dot test"
    audio_data = await tts.synthesize("hr dot manager at orbis dot test")
    import base64
    wav_bytes = base64.b64decode(audio_data["audio_base64"])
    
    r1 = requests.post("http://127.0.0.1:8000/api/voice/dictate-email", files={"audio": ("email.mp3", wav_bytes, "audio/mp3")})
    print("Spoken email response:", r1.json())

    # 2. Test dictate-password with "SecretPassword123"
    pwd_audio = await tts.synthesize("SecretPassword123")
    pwd_bytes = base64.b64decode(pwd_audio["audio_base64"])
    r2 = requests.post("http://127.0.0.1:8000/api/voice/dictate-password", files={"audio": ("password.mp3", pwd_bytes, "audio/mp3")})
    print("Spoken password response:", r2.json())

    # 3. Test confirm intent with "theek hai sign in kar do"
    confirm_audio = await tts.synthesize("theek hai sign in kar do")
    c_bytes = base64.b64decode(confirm_audio["audio_base64"])
    r3 = requests.post("http://127.0.0.1:8000/api/voice/confirm-credentials-intent", files={"audio": ("confirm.mp3", c_bytes, "audio/mp3")})
    print("Spoken confirm response:", r3.json())

    # 4. Test change intent with "nahi password change karna hai"
    change_audio = await tts.synthesize("nahi password change karna hai")
    ch_bytes = base64.b64decode(change_audio["audio_base64"])
    r4 = requests.post("http://127.0.0.1:8000/api/voice/confirm-credentials-intent", files={"audio": ("change.mp3", ch_bytes, "audio/mp3")})
    print("Spoken change response:", r4.json())

if __name__ == "__main__":
    asyncio.run(test_speech())
