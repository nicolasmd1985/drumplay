import requests
import json

url = "https://www.songsterr.com/api/meta/11194/revisions?translateTo=en"
headers = {
    "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36"
}
print(f"[*] Fetching metadata from Songsterr: {url}")

try:
    resp = requests.get(url, headers=headers)
    print("Status Code:", resp.status_code)
    if resp.status_code == 200:
        data = resp.json()
        print("Metadata data type:", type(data))
        # Print first few elements or keys
        if isinstance(data, list):
            print(f"List of length {len(data)}")
            # Let's save the metadata to study it
            with open("scratch/songsterr_meta_revisions.json", "w") as f:
                json.dump(data, f, indent=2)
            print("[✓] Saved metadata list to scratch/songsterr_meta_revisions.json")
            
            # Print keys of the first item
            first_item = data[0]
            print(f"First item keys: {list(first_item.keys())}")
            # Print important values
            for k in ["id", "songId", "revisionId", "attachmentUrl", "guitarProUrl"]:
                if k in first_item:
                    print(f"  {k}: {first_item[k]}")
        else:
            print("Keys:", list(data.keys()))
    else:
        print("Response text:", resp.text)
except Exception as e:
    print("[!] Error:", e)
