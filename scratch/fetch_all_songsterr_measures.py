import requests
import json

url = "https://dqsljvtekg760.cloudfront.net/11194/7608154/v0-3-2-UhoAXcT1badJKJAL/5.json"
print(f"[*] Downloading full drum track: {url}")
resp = requests.get(url)
print("Status:", resp.status_code)
if resp.status_code == 200:
    data = resp.json()
    measures = data.get("measures", [])
    print(f"[✓] Downloaded. Found {len(measures)} measures.")
    
    # Save the whole track JSON
    with open("scratch/songsterr_drums_full.json", "w") as f:
        json.dump(data, f, indent=2)
        
    fret_vals = set()
    for measure in measures:
        for voice in measure.get("voices", []):
            for beat in voice.get("beats", []):
                for note in beat.get("notes", []):
                    fret_vals.add(note.get("fret"))
                    
    clean_fret_vals = [f for f in fret_vals if f is not None]
    print("\nAll unique fret values in full drum track:")
    print(sorted(clean_fret_vals))
    if None in fret_vals:
        print("  Note: None is also present (ghost note / tie / rest?)")
else:
    print("[!] Download failed.")
