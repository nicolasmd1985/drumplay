import requests
import json

url = "https://dqsljvtekg760.cloudfront.net/11194/7608154/v0-3-2-UhoAXcT1badJKJAL/0.json"
print(f"[*] Fetching: {url}")
resp = requests.get(url)
print("Status:", resp.status_code)
if resp.status_code == 200:
    data = resp.json()
    print("Type of data:", type(data))
    if isinstance(data, dict):
        print("Keys:", list(data.keys()))
    elif isinstance(data, list):
        print("List length:", len(data))
        print("First item keys/type:", type(data[0]), list(data[0].keys()) if isinstance(data[0], dict) else "Not dict")
        
        # Save a sample of the first few items
        with open("scratch/songsterr_cdn_0_sample.json", "w") as f:
            json.dump(data[:5], f, indent=2)
        print("[✓] Saved sample to scratch/songsterr_cdn_0_sample.json")
