import json
from collections import Counter

with open("scratch/songsterr_drums_full.json") as f:
    data = json.load(f)

pairs = []
for measure in data.get("measures", []):
    for voice in measure.get("voices", []):
        for beat in voice.get("beats", []):
            for note in beat.get("notes", []):
                pairs.append((note.get("fret"), note.get("string")))
                
print("Unique note pairs (fret, string) and counts:")
for pair, count in Counter(pairs).most_common():
    print(f"  fret={pair[0]}, string={pair[1]} : count={count}")
