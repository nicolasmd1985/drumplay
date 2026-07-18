import requests
import os

url = "http://localhost:5000/api/process-song"
audio_path = "/home/nicolas/Development/DrumPlay/uploads/83e0296240ca4c1ab5421beaf15f7ad3_Korn - Blind.mp3"

print(f"[*] Posting to endpoint: {url}")
print(f"[*] File: {audio_path}")

with open(audio_path, 'rb') as f:
    files = {'audio_file': (os.path.basename(audio_path), f, 'audio/mpeg')}
    resp = requests.post(url, files=files, timeout=600)
    
print("Response Status Code:", resp.status_code)
if resp.status_code == 200:
    data = resp.json()
    print("[✓] Success!")
    print(f"Song Title: {data.get('title')}")
    print(f"Artist/Subtitle: {data.get('artist')}")
    print(f"BPM: {data.get('bpm')}")
    print(f"Total Notes: {data.get('total_notes')}")
    print(f"Applied Lag: {data.get('applied_lag_ms')} ms")
else:
    print("[!] Failed!")
    print("Response text:", resp.text)
