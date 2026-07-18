import json

with open("scratch/songsterr_drum_track_sample.json") as f:
    measures = json.load(f)
    
fret_vals = set()
for measure in measures:
    for voice in measure.get("voices", []):
        for beat in voice.get("beats", []):
            for note in beat.get("notes", []):
                fret_vals.add(note.get("fret"))
                
print("Found fret values in drum track sample:")
print(sorted(list(fret_vals)))
