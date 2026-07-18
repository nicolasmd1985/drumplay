import requests
import urllib.parse
import json

headers = {
    "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36"
}

for pattern in ["blind", "korn blind"]:
    enc = urllib.parse.quote(pattern)
    url = f"https://www.songsterr.com/api/search?pattern={enc}"
    resp = requests.get(url, headers=headers)
    print(f"Pattern '{pattern}': status={resp.status_code}")
    if resp.status_code == 200:
        res = resp.json()
        print("Type of res:", type(res))
        print("Content:")
        print(json.dumps(res, indent=2)[:800])
