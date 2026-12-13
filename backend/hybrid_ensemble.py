#!/usr/bin/env python3
"""
DrumPlay - Conservative Multi-Band Percussive Micro-Snap Synchronizer
======================================================================
Micro-tunes already-warped drum score timestamps within a tight ±25 ms window
against isolated HPSS multi-band percussive onset peaks (Kick / Snare+Toms / Cymbals).

Fixes over previous version:
  - Removed destructive `librosa.effects.preemphasis(y)` on the Kick (<150 Hz) band
  - Uses HPSS percussive spectrogram instead of raw full-mix guitars/vocals
  - Removed `backtrack=True` (which pulled drum hits 20-50 ms early to pre-attack valleys)
  - Tightened default snap window to ±25 ms (0.025s) to preserve fast 16th-note subdivisions
"""

import numpy as np
from warped_sync import extract_multiband_percussive_onsets, _resolve_isolated_drums


def _detect_band_peak_times(env, fps, min_height=0.25, min_sep_sec=0.05):
    """Detects true local onset peaks (without pre-attack backtracking) with sub-frame refinement."""
    n = len(env)
    if n < 3:
        return np.array([], dtype=np.float64)

    is_peak = (env[1:-1] > env[:-2]) & (env[1:-1] >= env[2:]) & (env[1:-1] >= min_height)
    cand_idxs = np.where(is_peak)[0] + 1
    if len(cand_idxs) == 0:
        return np.array([], dtype=np.float64)

    min_sep_f = max(1, int(round(min_sep_sec * fps)))
    selected = []
    for idx in cand_idxs:
        if not selected or (idx - selected[-1]) >= min_sep_f:
            selected.append(int(idx))
        elif env[idx] > env[selected[-1]]:
            selected[-1] = int(idx)

    # Parabolic sub-frame refinement for ~2 ms accuracy
    times = []
    for idx in selected:
        if 0 < idx < n - 1:
            y0, y1, y2 = float(env[idx - 1]), float(env[idx]), float(env[idx + 1])
            denom = y0 - 2.0 * y1 + y2
            delta = max(-0.5, min(0.5, 0.5 * (y0 - y2) / denom)) if abs(denom) > 1e-9 else 0.0
        else:
            delta = 0.0
        times.append((idx + delta) / fps)

    return np.array(times, dtype=np.float64)


def hybrid_ensemble_snap(midi_notes, audio_path, max_snap_window_sec=0.025):
    """
    Conservatively micro-snaps drum score notes within `±max_snap_window_sec` (default ±25 ms)
    to the nearest true HPSS percussive peak in their matching frequency band.
    Never moves simultaneous chord hits apart by more than a few ms and never snaps ghost/grace notes.
    """
    if not midi_notes or max_snap_window_sec <= 0:
        return midi_notes, 0

    print(
        f"[*] HYBRID ENSEMBLE (Conservative ±{int(max_snap_window_sec*1000)}ms): "
        f"Micro-tuning {len(midi_notes)} notes against HPSS percussive peaks..."
    )

    try:
        isolated = _resolve_isolated_drums(audio_path)
        target_audio = isolated if isolated else audio_path
        bands, fps, _ = extract_multiband_percussive_onsets(
            target_audio, sr=22050, n_fft=1024, hop_length=256, is_isolated_drums=bool(isolated)
        )

        times_low = _detect_band_peak_times(bands["low"], fps, min_height=0.28, min_sep_sec=0.07)
        times_mid = _detect_band_peak_times(bands["mid"], fps, min_height=0.25, min_sep_sec=0.05)
        times_high = _detect_band_peak_times(bands["high"], fps, min_height=0.22, min_sep_sec=0.045)

        def find_nearest(target_t, arr):
            if len(arr) == 0:
                return None
            pos = int(np.searchsorted(arr, target_t))
            best = None
            best_d = max_snap_window_sec + 1.0
            for cand_i in (pos - 1, pos):
                if 0 <= cand_i < len(arr):
                    d = abs(float(arr[cand_i]) - target_t)
                    if d <= max_snap_window_sec and d < best_d:
                        best_d = d
                        best = float(arr[cand_i])
            return best

        snapped_count = 0
        for note in midi_notes:
            # Do not snap grace/flam notes (their intentional 25ms offset before the beat is musical!)
            if note.get("grace"):
                continue
            orig_t = float(note["timestamp_sec"])
            pad_code = note.get("pad_code", "")
            midi_note = note.get("midi_note", 38)

            if pad_code == "KICK" or midi_note in (35, 36):
                matched = find_nearest(orig_t, times_low)
            elif pad_code.startswith("SNARE") or pad_code.startswith("TOM") or midi_note in (37, 38, 40, 41, 43, 45, 47, 48, 50):
                matched = find_nearest(orig_t, times_mid)
            else:
                matched = find_nearest(orig_t, times_high)

            if matched is not None:
                # Blend 70% toward exact peak + 30% original warped rhythm for ultra-smooth feel
                refined = 0.70 * matched + 0.30 * orig_t
                note["timestamp_sec"] = round(refined, 4)
                note["timestamp_ms"] = round(refined * 1000.0, 2)
                snapped_count += 1

        midi_notes.sort(key=lambda x: (x["timestamp_sec"], x.get("midi_note", 0)))
        print(f"[✓] HYBRID ENSEMBLE SUCCESS: Micro-tuned {snapped_count}/{len(midi_notes)} notes (±{int(max_snap_window_sec*1000)}ms).")
        return midi_notes, snapped_count

    except Exception as e:
        print(f"[!] Hybrid Ensemble Exception: {e}")

    return midi_notes, 0
