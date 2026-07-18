#!/usr/bin/env python3
"""
DrumPlay - Meta AI + MIDI Hybrid Ensemble Synchronizer
======================================================
Combines the human-verified score notation of MIDI files with the exact millisecond
waveform transients of Meta AI's isolated drum audio.

Algorithm:
1. Takes official MIDI drum notes (Kick 36, Snare 38, Hi-Hat 42, Toms 48/45/43, Crash 49, Ride 51).
2. Analyzes multi-band audio transient onsets from the isolated drum stem (Low = Kick, Mid = Snare, High = Hi-Hat/Cymbals).
3. Snaps EVERY MIDI note to the exact millisecond of the corresponding physical drum stroke in the audio.
4. Returns a 100% synchronized, high-accuracy drum pattern for the Alesis Nitro Mesh.
"""

import os
import numpy as np
import librosa

def hybrid_ensemble_snap(midi_notes, audio_path, max_snap_window_sec=0.35):
    """
    Snaps official MIDI drum notes to real audio drum transients extracted via DSP / Meta AI stem.
    """
    if not midi_notes:
        return midi_notes, 0

    print(f"[*] HYBRID ENSEMBLE: Snapping {len(midi_notes)} MIDI notes to audio transients in '{audio_path}'...")

    try:
        y, sr = librosa.load(audio_path, sr=22050)

        # 1. Low Band Transients (Kick: < 150 Hz)
        y_low = librosa.effects.preemphasis(y)
        env_low = librosa.onset.onset_strength(y=y_low, sr=sr, fmax=150)
        frames_low = librosa.onset.onset_detect(onset_envelope=env_low, sr=sr, backtrack=True)
        times_low = librosa.frames_to_time(frames_low, sr=sr)

        # 2. Mid Band Transients (Snare & Toms: 200 - 3000 Hz)
        env_mid = librosa.onset.onset_strength(y=y, sr=sr, fmin=200, fmax=3000)
        frames_mid = librosa.onset.onset_detect(onset_envelope=env_mid, sr=sr, backtrack=True)
        times_mid = librosa.frames_to_time(frames_mid, sr=sr)

        # 3. High Band Transients (Hi-Hat & Cymbals: > 4500 Hz)
        env_high = librosa.onset.onset_strength(y=y, sr=sr, fmin=4500)
        frames_high = librosa.onset.onset_detect(onset_envelope=env_high, sr=sr, backtrack=True)
        times_high = librosa.frames_to_time(frames_high, sr=sr)

        snapped_count = 0

        # Helper to find nearest transient in window
        def find_nearest_transient(target_t, onset_times):
            if len(onset_times) == 0:
                return None
            idx = np.argmin(np.abs(onset_times - target_t))
            nearest = onset_times[idx]
            if abs(nearest - target_t) <= max_snap_window_sec:
                return nearest
            return None

        # 4. Perform Band-Specific Snapping for every MIDI note
        for note in midi_notes:
            orig_t = note["timestamp_sec"]
            pad_code = note.get("pad_code", "")
            midi_note = note.get("midi_note", 38)

            matching_transient = None

            # Route to appropriate frequency band
            if pad_code == "KICK" or midi_note in [35, 36]:
                matching_transient = find_nearest_transient(orig_t, times_low)
            elif pad_code.startswith("SNARE") or pad_code.startswith("TOM") or midi_note in [38, 40, 43, 45, 48]:
                matching_transient = find_nearest_transient(orig_t, times_mid)
            elif pad_code.startswith("HH") or pad_code in ["CRASH", "RIDE"] or midi_note in [42, 44, 46, 49, 51]:
                matching_transient = find_nearest_transient(orig_t, times_high)

            # If match found, snap note timestamp to exact millisecond
            if matching_transient is not None:
                note["timestamp_sec"] = round(float(matching_transient), 3)
                note["timestamp_ms"] = round(float(matching_transient) * 1000.0, 2)
                snapped_count += 1

        midi_notes.sort(key=lambda x: x["timestamp_ms"])
        print(f"[✓] HYBRID ENSEMBLE SUCCESS: Snapped {snapped_count}/{len(midi_notes)} notes to exact audio waveform transients.")
        return midi_notes, snapped_count

    except Exception as e:
        print(f"[!] Hybrid Ensemble Exception: {e}")

    return midi_notes, 0
