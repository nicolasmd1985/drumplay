#!/usr/bin/env python3
"""
DrumPlay - AI Audio Stem Separation, Drum Transcription & Alesis Nitro Mesh Parser Pipeline
========================================================================================
Processes audio files (.mp3, .wav) through:
1. Meta AI Demucs for stem separation
2. Alesis Nitro Mesh Standard General MIDI Note Mapping (Includes GM Note 59 Ride Edge & 53 Ride Bell)
"""

import os
import sys
import json
import argparse
import subprocess

# Alesis Nitro Mesh Standard General MIDI Note Mapping
ALESIS_NITRO_MAP = {
    36: {"name": "Kick", "line": 5, "color": "#10B981", "code": "KICK"},           # Emerald Green
    38: {"name": "Snare Head", "line": 3, "color": "#EF4444", "code": "SNARE"},      # Bright Red
    40: {"name": "Snare Rim", "line": 3, "color": "#F87171", "code": "SNARE_RIM"},  # Light Red
    42: {"name": "Hi-Hat Closed", "line": 0, "color": "#3B82F6", "code": "HH_CLOSED"},# Azure Blue
    46: {"name": "Hi-Hat Open", "line": 0, "color": "#60A5FA", "code": "HH_OPEN"},  # Light Blue
    44: {"name": "Hi-Hat Pedal", "line": 0, "color": "#2563EB", "code": "HH_PEDAL"}, # Darker Blue
    48: {"name": "Tom 1 (High)", "line": 1, "color": "#F59E0B", "code": "TOM1"},    # Amber Orange
    45: {"name": "Tom 2 (Mid)", "line": 2, "color": "#EAB308", "code": "TOM2"},     # Yellow
    43: {"name": "Tom 3 (Low/Floor)", "line": 4, "color": "#A855F7", "code": "TOM3"},# Bright Neon Purple
    49: {"name": "Crash Cymbal", "line": 0, "color": "#06B6D4", "code": "CRASH"},  # Cyan
    51: {"name": "Ride Cymbal", "line": 0, "color": "#EC4899", "code": "RIDE"},   # Pink / Magenta
    53: {"name": "Ride Bell", "line": 0, "color": "#EC4899", "code": "RIDE"},     # Pink / Magenta
    59: {"name": "Ride Cymbal Edge", "line": 0, "color": "#EC4899", "code": "RIDE"},# Pink / Magenta

}

def parse_midi_file(midi_path, bpm_default=120):
    notes = []
    bpm = bpm_default
    
    try:
        import mido
        mid = mido.MidiFile(midi_path)
        current_time_sec = 0.0
        
        for track in mid.tracks:
            track_time_sec = 0.0
            for msg in track:
                track_time_sec += mido.tick2second(msg.time, mid.ticks_per_beat, mido.bpm2tempo(bpm))
                
                if msg.type == 'set_tempo':
                    bpm = mido.tempo2bpm(msg.tempo)
                elif msg.type == 'note_on' and msg.velocity > 0:
                    note_num = msg.note
                    pad_info = ALESIS_NITRO_MAP.get(note_num, None)
                    
                    if not pad_info:
                        if note_num in [35, 36]: pad_info = ALESIS_NITRO_MAP[36]
                        elif note_num in [37, 38, 40]: pad_info = ALESIS_NITRO_MAP[38]
                        elif note_num in [42, 44, 46]: pad_info = ALESIS_NITRO_MAP[42]
                        elif note_num in [47, 48]: pad_info = ALESIS_NITRO_MAP[48]
                        elif note_num in [45]: pad_info = ALESIS_NITRO_MAP[45]
                        elif note_num in [41, 43]: pad_info = ALESIS_NITRO_MAP[43]
                        elif note_num in [49, 52, 55, 57]: pad_info = ALESIS_NITRO_MAP[49]
                        elif note_num in [51, 53, 59]: pad_info = ALESIS_NITRO_MAP[51]
                    
                    if pad_info:
                        timestamp_ms = round(track_time_sec * 1000, 2)
                        notes.append({
                            "id": len(notes) + 1,
                            "timestamp_ms": timestamp_ms,
                            "timestamp_sec": round(track_time_sec, 3),
                            "midi_note": note_num,
                            "pad_code": pad_info["code"],
                            "pad_name": pad_info["name"],
                            "velocity": msg.velocity,
                            "stave_line": pad_info["line"],
                            "color": pad_info["color"]
                        })
    except Exception as e:
        print(f"[!] Warning: Could not parse with mido ({e}).")
    
    notes.sort(key=lambda x: x["timestamp_ms"])
    return notes, bpm

def separate_stems_demucs(input_audio, output_dir):
    print(f"[*] Running Meta AI Demucs stem separation on '{input_audio}'...")
    demucs_cmd = [sys.executable, "-m", "demucs.separate", "-n", "htdemucs", "--two-stems", "drums", "-o", output_dir, input_audio]
    
    try:
        subprocess.run(demucs_cmd, check=True)
        filename = os.path.splitext(os.path.basename(input_audio))[0]
        drums_path = os.path.join(output_dir, "htdemucs", filename, "drums.wav")
        no_drums_path = os.path.join(output_dir, "htdemucs", filename, "no_drums.wav")
        return drums_path, no_drums_path
    except Exception as e:
        print(f"[!] Error running Demucs: {e}")
        return None, None

def transcribe_drums_omnizart(drums_wav_path, output_dir):
    print(f"[*] Running Drum Transcription on '{drums_wav_path}'...")
    omnizart_cmd = ["omnizart", "drum", "transcribe", drums_wav_path, "-o", output_dir]
    
    try:
        subprocess.run(omnizart_cmd, check=True)
        filename = os.path.splitext(os.path.basename(drums_wav_path))[0]
        midi_path = os.path.join(output_dir, f"{filename}.mid")
        return midi_path
    except Exception as e:
        return None
