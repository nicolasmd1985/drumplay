import json

def parse_songsterr_json():
    with open("scratch/songsterr_drums_full.json") as f:
        data = json.load(f)
        
    measures = data.get("measures", [])
    automations = data.get("automations", {}).get("tempo", [])
    
    # Sort tempo automations
    # Each automation has measure and position
    automations.sort(key=lambda x: (x["measure"], x["position"]))
    
    print(f"Loaded {len(measures)} measures and {len(automations)} tempo changes.")
    
    current_bpm = 120.0
    if len(automations) > 0 and automations[0]["measure"] == 0 and automations[0]["position"] == 0:
        current_bpm = float(automations[0]["bpm"])
        
    def get_tempo_at(m_idx, pos):
        # Find the active tempo at measure m_idx and position pos (in whole notes)
        active_bpm = current_bpm
        for auto in automations:
            if auto["measure"] < m_idx:
                active_bpm = float(auto["bpm"])
            elif auto["measure"] == m_idx and auto["position"] <= pos:
                active_bpm = float(auto["bpm"])
            else:
                break
        return active_bpm

    notes = []
    accumulated_time = 0.0
    current_sig = [4, 4]
    
    for m_idx, measure in enumerate(measures):
        # Update time signature if present
        if "signature" in measure:
            current_sig = measure["signature"]
            
        measure_len_whole = current_sig[0] / current_sig[1]
        
        # We need to trace the time through this measure.
        # Since beats can be in multiple voices, we compute the beat times for each voice.
        # The measure start time is accumulated_time.
        # But wait! Does the measure start time advance by the duration of the measure?
        # Yes! The next measure starts exactly accumulated_time + measure_duration_seconds!
        # How do we calculate the duration of the measure in seconds?
        # A measure of length measure_len_whole under a tempo map:
        # We can integrate the tempo across the measure duration [0, measure_len_whole].
        
        # Let's find any tempo changes that occur *inside* this measure:
        measure_autos = [a for a in automations if a["measure"] == m_idx and 0 < a["position"] < measure_len_whole]
        measure_autos.sort(key=lambda x: x["position"])
        
        # Calculate measure duration by segments
        measure_duration = 0.0
        curr_pos = 0.0
        curr_bpm = get_tempo_at(m_idx, 0.0)
        
        for auto in measure_autos:
            segment_len = auto["position"] - curr_pos
            measure_duration += segment_len * (240.0 / curr_bpm)
            curr_pos = auto["position"]
            curr_bpm = float(auto["bpm"])
            
        segment_len = measure_len_whole - curr_pos
        measure_duration += segment_len * (240.0 / curr_bpm)
        
        measure_start_time = accumulated_time
        
        # Now process each voice in the measure
        for voice_idx, voice in enumerate(measure.get("voices", [])):
            beat_pos_whole = 0.0
            
            for beat_idx, beat in enumerate(voice.get("beats", [])):
                beat_duration = beat["duration"][0] / beat["duration"][1]
                
                # Calculate beat start time in seconds relative to measure start
                # We integrate the tempo from 0.0 to beat_pos_whole
                beat_time_offset = 0.0
                curr_p = 0.0
                curr_b = get_tempo_at(m_idx, 0.0)
                
                for auto in measure_autos:
                    if auto["position"] < beat_pos_whole:
                        seg = auto["position"] - curr_p
                        beat_time_offset += seg * (240.0 / curr_b)
                        curr_p = auto["position"]
                        curr_b = float(auto["bpm"])
                    else:
                        break
                        
                seg = beat_pos_whole - curr_p
                beat_time_offset += seg * (240.0 / curr_b)
                
                absolute_beat_time = measure_start_time + beat_time_offset
                
                # Check notes
                for note in beat.get("notes", []):
                    fret = note.get("fret")
                    string = note.get("string")
                    if fret is not None:
                        # Map custom snare frets to standard MIDI
                        midi_note = fret
                        if fret in [91, 87]:
                            midi_note = 38 # Snare
                            
                        notes.append({
                            "measure": m_idx + 1,
                            "voice": voice_idx,
                            "beat": beat_idx,
                            "beat_pos": beat_pos_whole,
                            "timestamp_sec": round(absolute_beat_time, 3),
                            "fret": fret,
                            "string": string,
                            "midi_note": midi_note
                        })
                        
                beat_pos_whole += beat_duration
                
        # Advance accumulated time by measure duration
        accumulated_time += measure_duration
        
    print(f"\nExtracted {len(notes)} notes.")
    # Sort notes by timestamp
    notes.sort(key=lambda x: x["timestamp_sec"])
    print("First 10 notes:")
    for n in notes[:10]:
        print(f"  Measure {n['measure']:2d} | beat_pos {n['beat_pos']:.3f} | time: {n['timestamp_sec']:.3f}s | fret: {n['fret']} -> midi: {n['midi_note']}")

if __name__ == "__main__":
    parse_songsterr_json()
