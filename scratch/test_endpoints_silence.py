import numpy as np
import io
import soundfile as sf
import requests

buf = io.BytesIO()
silence = np.zeros(16000, dtype=np.float32)
sf.write(buf, silence, 16000, format="WAV", subtype="FLOAT")
raw_wav = buf.getvalue()

r1 = requests.post("http://127.0.0.1:8000/api/voice/dictate-email", files={"audio": ("silence.wav", raw_wav, "audio/wav")})
print("Email silence response:", r1.json())

r2 = requests.post("http://127.0.0.1:8000/api/voice/dictate-password", files={"audio": ("silence.wav", raw_wav, "audio/wav")})
print("Password silence response:", r2.json())

r3 = requests.post("http://127.0.0.1:8000/api/voice/confirm-credentials-intent", files={"audio": ("silence.wav", raw_wav, "audio/wav")})
print("Confirm intent silence response:", r3.json())
