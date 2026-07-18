import requests
import json

base_url = "https://dqsljvtekg760.cloudfront.net/11194/7608154/v0-3-2-UhoAXcT1badJKJAL/{}.json"

for i in range(6):
    url = base_url.format(i)
    try:
        resp = requests.get(url)
        if resp.status_code == 200:
            data = resp.json()
            track_name = data.get("name")
            instrument = data.get("instrument")
            measures = data.get("measures", [])
            print(f"Track {i}: name='{track_name}', instrument='{instrument}', measures_count={len(measures)}")
            
            # Save a sample of the first measure if it is the drum track
            if "drum" in str(track_name).lower() or "drum" in str(instrument).lower() or "percussion" in str(track_name).lower():
                print(f"  [!] This is the DRUM track!")
                # Let's inspect the first 3 measures
                with open("scratch/songsterr_drum_track_sample.json", "w") as f:
                    json.dump(measures[:5], f, indent=2)
                print(f"  Saved drum measures sample to scratch/songsterr_drum_track_sample.json")
        else:
            print(f"Track {i} fetch failed with status:", resp.status_code)
    except Exception as e:
        print(f"Track {i} error:", e)
