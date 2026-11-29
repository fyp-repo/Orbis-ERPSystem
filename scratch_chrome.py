import subprocess
import time
import urllib.request
import json

cmd = [
    r"C:\Program Files\Google\Chrome\Application\chrome.exe",
    "--headless=new",
    "--remote-debugging-port=9222",
    r"--user-data-dir=C:\Users\User\AppData\Local\Temp\cdp_prof_2",
    "about:blank"
]

proc = subprocess.Popen(cmd)
print("Process PID:", proc.pid)
time.sleep(2)

try:
    with urllib.request.urlopen("http://127.0.0.1:9222/json/version", timeout=3) as resp:
        print("CDP response:", resp.read().decode())
finally:
    proc.terminate()
    print("Terminated process")
