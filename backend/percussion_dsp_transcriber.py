#!/usr/bin/env python3
"""
DrumPlay - Direct Audio DSP Percussion Transcriber (HPSS Multi-Band Fallback)
==============================================================================
Fast CPU percussion transcriber used as an honest DSP fallback when a song is not found
on Songsterr or when the user enables the comparative Audio DSP lower stave.

Fixes over previous version:
  - Uses 22.05 kHz / hop=256 (11.6 ms resolution) instead of 11.025 kHz / hop=1024 (93 ms)
  - Removes destructive `preemphasis` on Kick (<145 Hz)
  - Uses HPSS percussive isolation so guitars/vocals do not swamp transient detection
"""

import time
import numpy as np
from process_song import ALESIS_NITRO_MAP
from warped_sync import extract_multiband_percussive_onsets
from hybrid_ensemble import _detect_band_peak_times


def _estimate_bpm_from_onsets(env_comb, fps):
    """Lightweight autocorrelation BPM estimator in [70, 195] BPM range (pure NumPy)."""
    if len(env_comb) < int(4 * fps):
        return 120.0
    # Use center 60 seconds for stable tempo estimation
    n = len(env_comb)
    mid_s = max(0, (n // 2) - int(30 * fps))
    mid_e = min(n, mid_s + int(60 * fps))
    seg = env_comb[mid_s:mid_e].astype(np.float64)
    seg = seg - np.mean(seg)
    if np.linalg.norm(seg) < 1e-6:
        return 120.0

    n_fft = 1 << int(np.ceil(np.log2(2 * len(seg))))
    spec = np.fft.rfft(seg, n=n_fft)
    ac = np.fft.irfft(spec * np.conj(spec), n=n_fft)[: len(seg)]

    # Search lag corresponding to 70..195 BPM
    min_lag = max(1, int(round((60.0 / 195.0) * fps)))
    max_lag = min(len(ac) - 1, int(round((60.0 / 70.0) * fps)))
    if max_lag <= min_lag:
        return 120.0
    best_lag = min_lag + int(np.argmax(ac[min_lag : max_lag + 1]))
    bpm = 60.0 * fps / float(best_lag)
    return round(float(bpm), 1)


def direct_audio_dsp_transcribe(audio_path):
    """
    Direct Audio DSP Percussion Transcriber using HPSS multi-band spectral flux.
    Returns: (notes, estimated_bpm, duration_sec)
    """
    t0 = time.time()
    print(f"[*] Direct Audio DSP Transcriber (HPSS Multi-Band) starting on '{audio_path}'...")

    notes = []
    audio_bpm = 120.0
    duration_sec = 180.0

    try:
        bands, fps, duration_sec = extract_multiband_percussive_onsets(
            audio_path, sr=22050, n_fft=1024, hop_length=256, is_isolated_drums=False
        )
        comb = 0.35 * bands["low"] + 0.40 * bands["mid"] + 0.25 * bands["high"]
        audio_bpm = _estimate_bpm_from_onsets(comb, fps)

        times_kick = _detect_band_peak_times(bands["low"], fps, min_height=0.35, min_sep_sec=0.11)
        times_snare = _detect_band_peak_times(bands["mid"], fps, min_height=0.38, min_sep_sec=0.12)
        times_cym = _detect_band_peak_times(bands["high"], fps, min_height=0.30, min_sep_sec=0.09)

        note_id = 1
        for t in times_kick:
            info = ALESIS_NITRO_MAP[36]
            notes.append({
                "id": note_id,
                "timestamp_sec": round(float(t), 4),
                "timestamp_ms": round(float(t) * 1000.0, 2),
                "midi_note": 36,
                "pad_code": "KICK",
                "pad_name": info["name"],
                "velocity": 105,
                "stave_line": info["line"],
                "color": info["color"],
            })
            note_id += 1

        for t in times_snare:
            info = ALESIS_NITRO_MAP[38]
            notes.append({
                "id": note_id,
                "timestamp_sec": round(float(t), 4),
                "timestamp_ms": round(float(t) * 1000.0, 2),
                "midi_note": 38,
                "pad_code": "SNARE",
                "pad_name": info["name"],
                "velocity": 100,
                "stave_line": info["line"],
                "color": info["color"],
            })
            note_id += 1

        cym_env = bands["high"]
        cym_p95 = float(np.percentile(cym_env, 98)) if len(cym_env) else 1.0
        for idx, t in enumerate(times_cym):
            f_idx = min(len(cym_env) - 1, max(0, int(round(t * fps))))
            is_crash = float(cym_env[f_idx]) >= max(0.95, cym_p95 * 1.15)
            midi_n = 49 if is_crash else 42
            info = ALESIS_NITRO_MAP[midi_n]
            notes.append({
                "id": note_id,
                "timestamp_sec": round(float(t), 4),
                "timestamp_ms": round(float(t) * 1000.0, 2),
                "midi_note": midi_n,
                "pad_code": info["code"],
                "pad_name": info["name"],
                "velocity": 95 if is_crash else 80,
                "stave_line": info["line"],
                "color": info["color"],
            })
            note_id += 1

        notes.sort(key=lambda x: (x["timestamp_sec"], x["midi_note"]))
        for i, n in enumerate(notes):
            n["id"] = i + 1

        print(
            f"[✓] Direct Audio DSP Transcriber SUCCESS: {len(notes)} notes "
            f"(~{audio_bpm} BPM) in {time.time()-t0:.2f}s"
        )
        return notes, audio_bpm, duration_sec

    except Exception as e:
        print(f"[!] Direct Audio DSP Transcriber Exception: {e}")

    return notes, audio_bpm, duration_sec
