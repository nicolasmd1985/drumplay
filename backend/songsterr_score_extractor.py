#!/usr/bin/env python3
"""
DrumPlay - Songsterr Verified Drum Score & Open Archive Matcher
==============================================================
Queries Songsterr's public API and utilizes PyGuitarPro to parse
human-verified drum transcriptions from Guitar Pro (.gp/.gpx/.gp5) files.
"""

import os
import json
import urllib.parse
import subprocess
import requests
try:
    import guitarpro
except ImportError:
    guitarpro = None

from process_song import ALESIS_NITRO_MAP

def parse_guitarpro_file(gp_path):
    """
    Parses a Guitar Pro file using pyguitarpro and extracts the drum track.
    Returns: (notes_list, bpm)
    """
    try:
        song = guitarpro.parse(gp_path)
    except Exception as e:
        print(f"[!] PyGuitarPro failed to parse {gp_path}: {e}")
        return None, 120.0

    bpm = float(song.tempo)
    print(f"[*] Parsing GP tab. Artist: '{song.artist}', Title: '{song.title}', BPM: {bpm}")

    # Find the percussion/drum track
    drum_track = None
    for track in song.tracks:
        if track.isPercussionTrack:
            drum_track = track
            break
            
    if not drum_track:
        # Fallback to track names
        for track in song.tracks:
            name = track.name.lower()
            if any(kw in name for kw in ["drum", "bateria", "percu"]):
                drum_track = track
                break

    if not drum_track:
        print("[!] No drum track found in the GP file.")
        return None, bpm

    print(f"[✓] Found drum track: '{drum_track.name}'")

    notes = []
    seen_notes = set()
    
    measures = drum_track.measures
    n_measures = len(measures)

    # 1. Resolve measure tempos dynamically by checking measure properties & MixTableChange beats in all tracks
    measure_tempos = {}
    current_tempo = bpm
    for m_idx in range(n_measures):
        measure = measures[m_idx]
        
        # Check if measure or measure.header has a tempo attribute
        if hasattr(measure, 'tempo') and getattr(measure, 'tempo', None):
            t_obj = getattr(measure, 'tempo')
            current_tempo = float(t_obj.value if hasattr(t_obj, 'value') else t_obj)
        elif hasattr(measure.header, 'tempo') and getattr(measure.header, 'tempo', None):
            t_obj = getattr(measure.header, 'tempo')
            current_tempo = float(t_obj.value if hasattr(t_obj, 'value') else t_obj)
        else:
            # Check beats at the same measure index across ALL tracks in the song for mixTableChange tempo
            found_tempo = False
            for track in song.tracks:
                if m_idx < len(track.measures):
                    m = track.measures[m_idx]
                    for voice in m.voices:
                        for beat in voice.beats:
                            if beat.effect and beat.effect.mixTableChange and beat.effect.mixTableChange.tempo:
                                current_tempo = float(beat.effect.mixTableChange.tempo.value)
                                found_tempo = True
                                break
                        if found_tempo:
                            break
                if found_tempo:
                    break
        measure_tempos[measure.number] = current_tempo

    # 2. Expand measures to playback order (resolving repeat opens/closes)
    playback_measures = []
    repeat_start = 0
    repeat_counts = {}
    i = 0
    safety = 0
    max_safety = 10000

    while i < n_measures and safety < max_safety:
        safety += 1
        measure = measures[i]
        h = measure.header
        
        if h.isRepeatOpen:
            repeat_start = i
            
        playback_measures.append(measure)
        
        if h.repeatClose > 0:
            target_repeats = h.repeatClose
            played = repeat_counts.get(i, 1)
            
            if played < target_repeats:
                repeat_counts[i] = played + 1
                i = repeat_start
                continue
            else:
                repeat_counts[i] = 1
        i += 1

    # 3. Calculate measure start times in seconds by accumulating durations in expanded playback order
    playback_measure_start_times = {}
    accumulated_time_sec = 0.0
    
    for p_idx, measure in enumerate(playback_measures):
        m_tempo = measure_tempos[measure.number]
        playback_measure_start_times[p_idx] = accumulated_time_sec
        
        # Calculate duration of the measure in seconds using time signature & active tempo
        num = measure.timeSignature.numerator
        den = measure.timeSignature.denominator.value
        measure_duration_sec = (num * 240.0) / (den * m_tempo)
        accumulated_time_sec += measure_duration_sec

    # 4. Extract notes from expanded playback measures
    for p_idx, measure in enumerate(playback_measures):
        m_tempo = measure_tempos[measure.number]
        measure_start_sec = playback_measure_start_times[p_idx]
        
        for voice in measure.voices:
            for beat in voice.beats:
                for note in beat.notes:
                    if note.type and note.type.name == 'rest':
                        continue
                        
                    midi_note = note.value
                    if midi_note <= 0:
                        continue
                        
                    # Map to Alesis Nitro standard
                    pad_info = ALESIS_NITRO_MAP.get(midi_note, None)
                    if not pad_info:
                        if midi_note in [35, 36]: pad_info = ALESIS_NITRO_MAP[36]
                        elif midi_note in [37, 38, 40]: pad_info = ALESIS_NITRO_MAP[38]
                        elif midi_note in [42, 44, 46]: pad_info = ALESIS_NITRO_MAP[42]
                        elif midi_note in [47, 48]: pad_info = ALESIS_NITRO_MAP[48]
                        elif midi_note in [45]: pad_info = ALESIS_NITRO_MAP[45]
                        elif midi_note in [41, 43]: pad_info = ALESIS_NITRO_MAP[43]
                        elif midi_note in [49, 52, 55, 57]: pad_info = ALESIS_NITRO_MAP[49]
                        elif midi_note in [51, 53, 59]: pad_info = ALESIS_NITRO_MAP[51]
                        
                    if pad_info:
                        start_tick = beat.start
                        # To allow notes in repeated measures to have unique identities,
                        # key seen_notes by (p_idx, start_tick, midi_note)
                        note_key = (p_idx, start_tick, midi_note)
                        if note_key in seen_notes:
                            continue
                        seen_notes.add(note_key)
                        
                        # Calculate time dynamically: measure start + offset in this measure
                        beat_offset_ticks = start_tick - measure.start
                        # 960 ticks = 1 quarter note. Beat duration = 60 / tempo
                        beat_offset_sec = (beat_offset_ticks / 960.0) * (60.0 / m_tempo)
                        timestamp_sec = measure_start_sec + beat_offset_sec
                        
                        notes.append({
                            "id": len(notes) + 1,
                            "timestamp_sec": round(timestamp_sec, 3),
                            "timestamp_ms": round(timestamp_sec * 1000.0, 2),
                            "midi_note": midi_note,
                            "pad_code": pad_info["code"],
                            "pad_name": pad_info["name"],
                            "velocity": int(note.velocity) if hasattr(note, 'velocity') else 95,
                            "stave_line": pad_info["line"],
                            "color": pad_info["color"]
                        })

    # Sort notes by timestamp
    notes.sort(key=lambda x: x["timestamp_sec"])
    for i, n in enumerate(notes):
        n["id"] = i + 1
        
    print(f"[✓] Extracted {len(notes)} drum notes from GP file using dynamic tempo map.")
    return notes, bpm

# Scrapers and fallbacks removed as requested. PyGuitarPro is used exclusively to parse local downloaded files.

