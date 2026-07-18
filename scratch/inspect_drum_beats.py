import json

with open("scratch/songsterr_drums_full.json") as f:
    data = json.load(f)
    
measures = data.get("measures", [])
print("Inspecting measures with interesting notes:")

for m_idx, measure in enumerate(measures):
    has_interesting = False
    notes_list = []
    for voice in measure.get("voices", []):
        for beat in voice.get("beats", []):
            for note in beat.get("notes", []):
                fret = note.get("fret")
                string = note.get("string")
                notes_list.append((fret, string))
                if fret not in [None, 51, 53]:
                    has_interesting = True
                    
    if has_interesting:
        print(f"\nMeasure {m_idx + 1} (Marker: {measure.get('marker', {}).get('text') if measure.get('marker') else 'None'}):")
        # Print the beats structure
        for voice_idx, voice in enumerate(measure.get("voices", [])):
            print(f"  Voice {voice_idx}:")
            for beat_idx, beat in enumerate(voice.get("beats", [])):
                notes_in_beat = []
                for note in beat.get("notes", []):
                    notes_in_beat.append(f"fret={note.get('fret')}, string={note.get('string')}")
                print(f"    Beat {beat_idx}: type={beat.get('type')}, notes=[{', '.join(notes_in_beat)}], duration={beat.get('duration')}")
        break
