#!/usr/bin/env python3
"""
DrumPlay - Non-Linear Drift-Free Multi-Band Audio-to-Score Sync Engine
=======================================================================
Eliminates BOTH initial offset errors and progressive multi-minute drift via a 3-tier waterfall:
  Tier 1: Exact Songsterr `video-points` measure map (when YouTube videoId matches directly)
  Tier 2: Studio `video-points` relative tempo curve prior + fine Viterbi alignment
  Tier 3: Fast Percussive HPSS + Multi-Band Log-Spectral Flux (Kick / Snare / Cymbals) +
          Wide Normalized Initial Anchor (±15s from first real drum hit) +
          Piecewise Viterbi Dynamic Programming Drift Tracker (8s overlapping windows)

Runs in ~1.5-3.5 seconds on a 1 vCPU / 958 MB RAM server without Demucs/PyTorch,
and operates cleanly with either librosa+scipy or pure ffmpeg+numpy.
"""

import os
import time
import subprocess
import numpy as np

try:
    from scipy.fft import rfft as _scipy_rfft
except ImportError:
    _scipy_rfft = None


ROOT_DIR = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))


def _resolve_isolated_drums(audio_path):
    """Checks for cached Demucs drums.wav using ROOT_DIR (fixes Docker /app/backend path bug)."""
    import re
    filename_no_ext = os.path.splitext(os.path.basename(audio_path))[0]
    output_dir = os.path.join(ROOT_DIR, "output", "htdemucs")

    candidates = [
        os.path.join(output_dir, filename_no_ext, "drums.wav"),
        os.path.join(output_dir, re.sub(r"^[a-f0-9]{8,32}_", "", filename_no_ext), "drums.wav"),
    ]
    for p in candidates:
        if os.path.exists(p):
            print(f"[✓] Using cached Demucs drums track: {p}")
            return p

    if os.environ.get("ENABLE_DEMUCS", "false").lower() == "true":
        try:
            from process_song import separate_stems_demucs
            drums_path, _ = separate_stems_demucs(audio_path, os.path.join(ROOT_DIR, "output"))
            if drums_path and os.path.exists(drums_path):
                return drums_path
        except Exception as e:
            print(f"[!] Optional Demucs separation failed: {e}")

    return None


def _load_mono_audio(audio_path, sr=22050):
    """Loads mono float32 waveform at target sample rate via ffmpeg (fast, low-RAM)."""
    try:
        cmd = [
            "ffmpeg", "-v", "quiet",
            "-i", audio_path,
            "-ac", "1",
            "-ar", str(sr),
            "-f", "f32le",
            "-",
        ]
        raw = subprocess.check_output(cmd, timeout=30)
        y = np.frombuffer(raw, dtype=np.float32).copy()
        del raw
        if len(y) > 0:
            return y, sr
    except Exception as e:
        raise RuntimeError(f"No se pudo decodificar el archivo de audio '{audio_path}' ({e}).") from e

    raise RuntimeError(f"El archivo de audio '{audio_path}' está vacío o corrupto.")


def _compute_stft_mag_chunk(frames_view, window):
    """Float32/complex64 STFT magnitude for a bounded chunk of frames (low-RAM for 958MB GCP VM)."""
    buf = frames_view * window
    if _scipy_rfft is not None:
        spec = _scipy_rfft(buf, axis=1, workers=1)
    else:
        spec = np.fft.rfft(buf, axis=1)
    del buf
    mag = np.abs(spec).T.astype(np.float32, copy=False)
    del spec
    return mag


def _normalize_band_envelope(env, fps):
    """
    Global robust normalization with gentle local-floor baseline subtraction (NO destructive local AGC!).
    Preserves the natural 10x loudness contrast between guitar-only intros and actual drum entrances.
    """
    n = len(env)
    if n == 0:
        return env
    # Gentle short-window baseline subtraction (~0.5s) to sharpen transients without flattening macro dynamics
    win = max(5, int(0.5 * fps))
    if win % 2 == 0:
        win += 1
    pad = win // 2
    padded = np.pad(env, (pad, pad), mode="edge")
    csum = np.cumsum(padded, dtype=np.float64)
    csum = np.pad(csum, (1, 0), mode="constant")
    local_mean = ((csum[win:] - csum[:-win]) / float(win)).astype(np.float32)
    out = np.maximum(0.0, env - 0.55 * local_mean)

    p99 = float(np.percentile(out, 99.5)) if n > 10 else float(np.max(out))
    if p99 > 1e-8:
        out = np.clip(out / p99, 0.0, 2.5)
    return out.astype(np.float32)


def extract_multiband_percussive_onsets(audio_path, sr=22050, n_fft=1024, hop_length=256, is_isolated_drums=False):
    """
    Extracts 3 clean percussive onset envelopes in bounded 2048-frame (~24s) float32 chunks:
      - env_low:  Kick band (30 - 145 Hz)
      - env_mid:  Snare & Toms band (180 - 2600 Hz)
      - env_high: Hi-Hat & Cymbals band (4200 - 10500 Hz)
    Produces identical envelopes to full-song STFT+HPSS while slashing peak RAM by ~3.5x
    (~150 MB vs ~536 MB), keeping a 1 vCPU / 958 MB GCP VM completely safe from OOM.
    Returns: (bands_dict, fps, duration_sec)
    """
    y, sr = _load_mono_audio(audio_path, sr=sr)
    duration_sec = float(len(y)) / float(sr)
    fps = float(sr) / float(hop_length)  # 86.1328 Hz (11.6 ms/frame)

    if len(y) < n_fft:
        y = np.pad(y, (0, n_fft - len(y)))
    n_frames = 1 + (len(y) - n_fft) // hop_length
    stride = y.strides[0]
    all_frames = np.lib.stride_tricks.as_strided(
        y,
        shape=(n_frames, n_fft),
        strides=(hop_length * stride, stride),
    )
    window = np.hanning(n_fft).astype(np.float32)
    freqs = np.fft.rfftfreq(n_fft, d=1.0 / sr)
    low_mask = (freqs >= 30.0) & (freqs <= 145.0)
    mid_mask = (freqs >= 180.0) & (freqs <= 2600.0)
    high_mask = (freqs >= 4200.0) & (freqs <= 10500.0)

    raw_low = np.zeros(n_frames, dtype=np.float32)
    raw_mid = np.zeros(n_frames, dtype=np.float32)
    raw_high = np.zeros(n_frames, dtype=np.float32)

    k = 15
    pad_h = k // 2  # 7 frames for harmonic-floor filter
    flux_lb = 2     # 2-frame lookback for spectral flux
    chunk_f = 2048  # ~24s per chunk (~20 MB peak working set regardless of song length!)

    for f0 in range(0, n_frames, chunk_f):
        f1 = min(n_frames, f0 + chunk_f)
        ext0 = max(0, f0 - (pad_h + flux_lb))
        ext1 = min(n_frames, f1 + pad_h)

        mag_ext = _compute_stft_mag_chunk(all_frames[ext0:ext1], window)

        if is_isolated_drums:
            mag_p = mag_ext
            valid_g0 = ext0
        else:
            # Pad global boundaries with mode='edge' to match full-song harmonic floor exactly
            pad_l = pad_h if ext0 == 0 else 0
            pad_r = pad_h if ext1 == n_frames else 0
            if pad_l or pad_r:
                mag_pad = np.pad(mag_ext, ((0, 0), (pad_l, pad_r)), mode="edge")
            else:
                mag_pad = mag_ext
            csum = np.cumsum(mag_pad, axis=1, dtype=np.float64)
            csum = np.pad(csum, ((0, 0), (1, 0)), mode="constant")
            local_h = ((csum[:, k:] - csum[:, :-k]) / float(k)).astype(np.float32)
            del csum
            if pad_l or pad_r:
                del mag_pad
            # Valid harmonic-floor output corresponds to global frames [ext0 + (pad_h - pad_l) .. ext1 - (pad_h - pad_r))
            off_l = pad_h - pad_l
            valid_g0 = ext0 + off_l
            mag_core = mag_ext[:, off_l:off_l + local_h.shape[1]]
            mag_p = np.maximum(0.0, mag_core - 0.85 * local_h)
            del local_h, mag_ext

        log_s = np.log1p(1.5 * mag_p)
        del mag_p
        ref = np.zeros_like(log_s)
        if log_s.shape[1] > 1:
            ref[:, 1:] = log_s[:, :-1]
        if log_s.shape[1] > 2:
            ref[:, 2:] = np.maximum(ref[:, 2:], log_s[:, :-2])
        flux = np.maximum(0.0, log_s - ref)
        del log_s, ref

        keep0 = f0 - valid_g0
        keep1 = keep0 + (f1 - f0)
        flux_slice = flux[:, keep0:keep1]
        raw_low[f0:f1] = np.mean(flux_slice[low_mask], axis=0)
        raw_mid[f0:f1] = np.mean(flux_slice[mid_mask], axis=0)
        raw_high[f0:f1] = np.mean(flux_slice[high_mask], axis=0)
        del flux, flux_slice

    del all_frames, y
    env_low = _normalize_band_envelope(raw_low, fps)
    env_mid = _normalize_band_envelope(raw_mid, fps)
    env_high = _normalize_band_envelope(raw_high, fps)

    return {"low": env_low, "mid": env_mid, "high": env_high}, fps, duration_sec


def _build_multiband_score_signals(notes, n_frames, fps):
    """Builds 3 frequency-aligned percussive density tracks from official drum score notes."""
    g_low = np.zeros(n_frames, dtype=np.float32)
    g_mid = np.zeros(n_frames, dtype=np.float32)
    g_high = np.zeros(n_frames, dtype=np.float32)

    # Narrow Gaussian smoothing kernel (sigma=1.2 frames ~ 14 ms)
    k_rad = 3
    kx = np.arange(-k_rad, k_rad + 1, dtype=np.float32)
    kernel = np.exp(-0.5 * (kx / 1.2) ** 2).astype(np.float32)

    for note in notes:
        t_sec = note["timestamp_sec"]
        f_idx = int(round(t_sec * fps))
        if f_idx < 0 or f_idx >= n_frames:
            continue

        pad = note.get("pad_code", "")
        vel_scale = 0.45 if (note.get("ghost") or note.get("grace")) else (1.25 if note.get("accent") else 1.0)

        w_l = w_m = w_h = 0.0
        if pad == "KICK":
            w_l, w_m = 2.0, 0.35
        elif pad.startswith("SNARE"):
            w_m, w_h = 3.2, 0.9
        elif pad.startswith("TOM"):
            w_m = 2.0
            if pad == "TOM3":
                w_l = 0.7
        elif pad == "CRASH":
            w_h, w_m = 2.6, 0.9
        elif pad.startswith("HH") or pad == "RIDE":
            w_h = 1.3
        else:
            w_m = 1.0

        w_l *= vel_scale
        w_m *= vel_scale
        w_h *= vel_scale

        i0 = max(0, f_idx - k_rad)
        i1 = min(n_frames, f_idx + k_rad + 1)
        ki0 = i0 - (f_idx - k_rad)
        ki1 = ki0 + (i1 - i0)
        kv = kernel[ki0:ki1]

        if w_l:
            g_low[i0:i1] += w_l * kv
        if w_m:
            g_mid[i0:i1] += w_m * kv
        if w_h:
            g_high[i0:i1] += w_h * kv

    for arr in (g_low, g_mid, g_high):
        mx = float(np.max(arr))
        if mx > 1e-8:
            arr /= mx

    return {"low": g_low, "mid": g_mid, "high": g_high}


def _fft_xcorr_window(audio_seg, score_seg, max_lag_frames):
    """
    Fast FFT normalized cross-correlation between audio_seg (length M) and score_seg (length N)
    evaluating lag in [-max_lag_frames, +max_lag_frames] where:
      positive lag means audio is LATER than score (score_t + lag_sec = audio_t).
    Assumes audio_seg is padded by `max_lag_frames` on both sides relative to score_seg if aligned,
    OR computes standard full correlation and slices [-max_lag, +max_lag].
    """
    na = len(audio_seg)
    ns = len(score_seg)
    if na == 0 or ns == 0:
        return np.zeros(2 * max_lag_frames + 1, dtype=np.float32)

    s_norm = float(np.linalg.norm(score_seg))
    if s_norm < 1e-6:
        return np.zeros(2 * max_lag_frames + 1, dtype=np.float32)

    # Standard cross-correlation: corr[k] = sum_t audio[t + lag] * score[t]
    n_fft = 1 << int(np.ceil(np.log2(na + ns)))
    fa = np.fft.rfft(audio_seg, n=n_fft)
    fs = np.fft.rfft(score_seg, n=n_fft)
    full = np.fft.irfft(fa * np.conj(fs), n=n_fft)

    # In circular correlation: lag >= 0 is at index `lag`, lag < 0 is at index `n_fft + lag`
    lags = np.arange(-max_lag_frames, max_lag_frames + 1)
    idxs = lags % n_fft
    vals = full[idxs].astype(np.float32)

    # Normalize by overlapping audio energy + score energy
    a_norm = float(np.linalg.norm(audio_seg)) + 1e-6
    return vals / (s_norm * (a_norm * np.sqrt(ns / max(1.0, float(na)))) + 1e-6)


def _multiband_corr_slice(audio_bands, score_bands, w0, w1, center_lag_f, half_search_f, pearson=False):
    """
    Computes multi-band normalized correlation for score window [w0, w1) against
    audio slice centered at [w0 + center_lag_f - half_search_f, w1 + center_lag_f + half_search_f).
    When `pearson=True`, uses zero-mean Pearson correlation so silence-vs-drums mismatches
    (e.g. intro guitar before drum entry, or shifting past bar 1) are strongly penalized!
    Returns: (lags_in_frames, combined_corr_array)
    """
    n_a = len(audio_bands["mid"])
    n_s = len(score_bands["mid"])
    w0 = max(0, min(w0, n_s - 1))
    w1 = max(w0 + 1, min(w1, n_s))
    win_len = w1 - w0

    a_start = w0 + center_lag_f - half_search_f
    a_end = w1 + center_lag_f + half_search_f

    pad_left = max(0, -a_start)
    pad_right = max(0, a_end - n_a)
    a_lo = max(0, a_start)
    a_hi = min(n_a, a_end)

    weights = {"low": 0.34, "mid": 0.33, "high": 0.33}
    total_corr = np.zeros(2 * half_search_f + 1, dtype=np.float32)
    weight_sum = 0.0

    for band, w in weights.items():
        s_seg = score_bands[band][w0:w1].astype(np.float64)
        if float(np.sum(s_seg)) < 0.5:
            continue
        a_raw = audio_bands[band][a_lo:a_hi].astype(np.float64)
        if pad_left or pad_right:
            # Fill out-of-bounds with the segment mean (NOT zero!) so negative lags cannot
            # cheat Pearson correlation by hiding intro silence inside artificial zero-padding.
            fill_val = float(np.mean(a_raw)) if len(a_raw) > 0 else 0.0
            a_seg = np.pad(a_raw, (pad_left, pad_right), mode="constant", constant_values=fill_val)
        else:
            a_seg = a_raw

        if pearson:
            s_mean = float(np.mean(s_seg))
            s_zero = s_seg - s_mean
            s_energy = float(np.linalg.norm(s_zero))
            if s_energy < 1e-6:
                continue

            n_fft = 1 << int(np.ceil(np.log2(len(a_seg) + win_len)))
            fa = np.fft.rfft(a_seg, n=n_fft)
            fs = np.fft.rfft(s_zero, n=n_fft)
            # Since sum(s_zero) == 0, sum_i (a[i+d] - mean_a_d) * s_zero[i] == sum_i a[i+d] * s_zero[i]!
            c = np.fft.irfft(fa * np.conj(fs), n=n_fft)[: 2 * half_search_f + 1]

            # Exact sliding variance of a_seg over window length `win_len`
            cs1 = np.concatenate(([0.0], np.cumsum(a_seg)))
            cs2 = np.concatenate(([0.0], np.cumsum(a_seg * a_seg)))
            win_sum = cs1[win_len : win_len + 2 * half_search_f + 1] - cs1[: 2 * half_search_f + 1]
            win_sq = cs2[win_len : win_len + 2 * half_search_f + 1] - cs2[: 2 * half_search_f + 1]
            win_var = np.maximum(1e-8, win_sq - (win_sum * win_sum) / float(win_len))
            a_std_norm = np.sqrt(win_var)
            c_norm = (c / (a_std_norm * s_energy + 1e-8)).astype(np.float32)
        else:
            s_energy = float(np.linalg.norm(s_seg)) + 1e-8
            n_fft = 1 << int(np.ceil(np.log2(len(a_seg) + win_len)))
            fa = np.fft.rfft(a_seg, n=n_fft)
            fs = np.fft.rfft(s_seg, n=n_fft)
            c = np.fft.irfft(fa * np.conj(fs), n=n_fft)[: 2 * half_search_f + 1]

            cs2 = np.concatenate(([0.0], np.cumsum(a_seg * a_seg)))
            a_win_energy = np.sqrt(
                np.maximum(1e-8, cs2[win_len : win_len + 2 * half_search_f + 1] - cs2[: 2 * half_search_f + 1])
            )
            c_norm = (c / (a_win_energy * s_energy)).astype(np.float32)

        total_corr += w * c_norm
        weight_sum += w

    if weight_sum > 0:
        total_corr /= weight_sum

    lags = np.arange(center_lag_f - half_search_f, center_lag_f + half_search_f + 1, dtype=np.int32)
    return lags, total_corr


def _find_top_peaks(corr, min_sep_frames, top_k=6):
    """Returns indices of top-K local maxima separated by at least min_sep_frames."""
    n = len(corr)
    if n == 0:
        return []
    order = np.argsort(corr)[::-1]
    peaks = []
    for idx in order:
        if all(abs(int(idx) - p) >= min_sep_frames for p in peaks):
            peaks.append(int(idx))
            if len(peaks) >= top_k:
                break
    return peaks


def _apply_video_points_to_measures(notes, measures, video_points):
    """
    Warps measures[] and notes[] using Songsterr's human-verified measure start timestamps `video_points`.
    """
    n_m = len(measures)
    if n_m == 0 or not video_points or len(video_points) < 2:
        return notes, measures

    # Map each measure index m -> start_sec, end_sec
    vp = list(video_points)
    new_measures = []
    for m_idx, m in enumerate(measures):
        nm = dict(m)
        old_dur = max(0.05, m["end_sec"] - m["start_sec"])
        if m_idx < len(vp):
            s_t = float(vp[m_idx])
        else:
            s_t = new_measures[-1]["end_sec"]

        if m_idx + 1 < len(vp):
            e_t = max(s_t + 0.05, float(vp[m_idx + 1]))
        else:
            e_t = s_t + old_dur

        nm["start_sec"] = round(s_t, 4)
        nm["end_sec"] = round(e_t, 4)
        nm["bpm"] = round(m["bpm"] * (old_dur / max(0.05, e_t - s_t)), 2)
        new_measures.append(nm)

    new_notes = _reposition_notes_from_measures(notes, new_measures)
    return new_notes, new_measures


def _reposition_notes_from_measures(notes, measures):
    """Repositions every note cleanly using its (measure_index, measure_frac) inside warped measures."""
    n_m = len(measures)
    repositioned = []
    for n in notes:
        nn = dict(n)
        m_idx = nn.get("measure_index")
        m_frac = nn.get("measure_frac")
        if m_idx is not None and m_frac is not None and 0 <= m_idx < n_m:
            m = measures[m_idx]
            t = m["start_sec"] + float(m_frac) * (m["end_sec"] - m["start_sec"])
            nn["timestamp_sec"] = round(max(0.0, t), 4)
            nn["timestamp_ms"] = round(nn["timestamp_sec"] * 1000.0, 2)
        repositioned.append(nn)
    repositioned.sort(key=lambda x: (x["timestamp_sec"], x.get("midi_note", 0)))
    return repositioned


def _compute_honest_match_score(notes, audio_bands, fps, tolerance_sec=0.045):
    """
    Computes the TRUE onset match percentage (NO artificial 60% floor!) by checking
    whether each synced drum hit lands within ±45ms of a real local percussive peak in its band.
    """
    if not notes:
        return 0.0

    tol_f = max(1, int(round(tolerance_sec * fps)))
    # Detect peaks in each normalized band above modest threshold (0.28)
    band_peaks = {}
    for b, env in audio_bands.items():
        n = len(env)
        if n < 3:
            band_peaks[b] = np.array([], dtype=np.int32)
            continue
        is_peak = (env[1:-1] > env[:-2]) & (env[1:-1] >= env[2:]) & (env[1:-1] >= 0.25)
        band_peaks[b] = np.where(is_peak)[0] + 1

    all_peaks = np.unique(np.concatenate([band_peaks["low"], band_peaks["mid"], band_peaks["high"]]))
    if len(all_peaks) == 0:
        return 0.0

    matches = 0
    for note in notes:
        f_idx = int(round(note["timestamp_sec"] * fps))
        pad = note.get("pad_code", "")
        if pad == "KICK":
            peaks = band_peaks["low"] if len(band_peaks["low"]) else all_peaks
        elif pad.startswith("SNARE") or pad.startswith("TOM"):
            peaks = band_peaks["mid"] if len(band_peaks["mid"]) else all_peaks
        else:
            peaks = band_peaks["high"] if len(band_peaks["high"]) else all_peaks

        if len(peaks) == 0:
            continue
        pos = int(np.searchsorted(peaks, f_idx))
        min_d = 999999
        if pos < len(peaks):
            min_d = min(min_d, abs(int(peaks[pos]) - f_idx))
        if pos > 0:
            min_d = min(min_d, abs(int(peaks[pos - 1]) - f_idx))
        if min_d <= tol_f:
            matches += 1

    return round((matches / float(len(notes))) * 100.0, 1)


def _compute_post_warp_pearson_score(notes, audio_bands, fps, audio_dur):
    """
    Computes the TRUE post-warp multi-band Pearson correlation at lag=0 across active
    15-second windows of the song. Distinguishes genuinely faithful, beat-locked drum
    charts (+0.15..+0.40) from wrong-BPM/wrong-section tabs (+0.00..+0.05).
    """
    if not notes or audio_dur < 5.0:
        return 0.0
    n_f = int(np.ceil((max(audio_dur, notes[-1]["timestamp_sec"]) + 4.0) * fps))
    sb = _build_multiband_score_signals(notes, n_f, fps)
    c0s = []
    step = 15
    win = 15
    for t0 in range(0, max(1, int(audio_dur) - 8), step):
        w0 = int(t0 * fps)
        w1 = min(n_f, int((t0 + win) * fps))
        if w1 <= w0 + 10:
            continue
        en = (
            float(np.sum(sb["low"][w0:w1]))
            + float(np.sum(sb["mid"][w0:w1]))
            + float(np.sum(sb["high"][w0:w1]))
        )
        if en < 2.0:
            continue
        _, cf = _multiband_corr_slice(audio_bands, sb, w0, w1, 0, 1, pearson=True)
        if len(cf) >= 3:
            c0s.append(float(cf[1]))
    if not c0s:
        return 0.0
    return round(float(np.mean(c0s)), 4)


def _refine_peak_subframe(corr, idx):
    """Parabolic interpolation around peak index for ~2 ms sub-frame precision."""
    if idx <= 0 or idx >= len(corr) - 1:
        return float(idx)
    y0, y1, y2 = float(corr[idx - 1]), float(corr[idx]), float(corr[idx + 1])
    denom = y0 - 2.0 * y1 + y2
    if abs(denom) < 1e-9:
        return float(idx)
    delta = 0.5 * (y0 - y2) / denom
    return float(idx) + max(-0.5, min(0.5, delta))


def _detect_tempo_regimes(measures, notes, min_jump_ratio=0.12, min_regime_sec=14.0):
    """
    Partitions `measures[]` into major contiguous tempo regimes whenever the written
    score has intentional tempo changes >= 12% (e.g., Iron Maiden - Run to the Hills:
    120 BPM intro -> 170/180 BPM fast gallop -> 120 BPM outro).
    Short transition fragments (< min_regime_sec) or drum-less bridges are merged into
    the neighbor with the closest BPM so single-tempo songs always yield exactly 1 regime.
    """
    if not measures or len(measures) < 8:
        return []

    # Build raw segments split at >= min_jump_ratio BPM jumps
    segs = []
    for i, m in enumerate(measures):
        mbpm = float(m.get("bpm") or 120.0)
        if not segs or abs(mbpm - segs[-1]["bpm"]) / max(1.0, segs[-1]["bpm"]) >= min_jump_ratio:
            segs.append({
                "m_start": i,
                "m_end": i,
                "bpm": mbpm,
                "start_sec": float(m["start_sec"]),
                "end_sec": float(m["end_sec"]),
            })
        else:
            segs[-1]["m_end"] = i
            segs[-1]["end_sec"] = float(m["end_sec"])

    if len(segs) <= 1:
        return segs

    def _note_count_in(seg):
        s0, s1 = seg["start_sec"], seg["end_sec"]
        return sum(1 for n in notes if s0 - 0.05 <= n["timestamp_sec"] <= s1 + 0.05)

    def _merge_two(a, b):
        dur_a = max(0.05, a["end_sec"] - a["start_sec"])
        dur_b = max(0.05, b["end_sec"] - b["start_sec"])
        dom_bpm = a["bpm"] if dur_a >= dur_b else b["bpm"]
        return {
            "m_start": a["m_start"],
            "m_end": b["m_end"],
            "bpm": dom_bpm,
            "start_sec": a["start_sec"],
            "end_sec": b["end_sec"],
        }

    # Iteratively merge short fragments or sparse/drum-less segments into BPM-closest neighbor
    changed = True
    while changed and len(segs) > 1:
        changed = False
        for idx, seg in enumerate(segs):
            dur = seg["end_sec"] - seg["start_sec"]
            if dur < min_regime_sec or _note_count_in(seg) < 12:
                if idx == 0:
                    segs[0:2] = [_merge_two(segs[0], segs[1])]
                elif idx == len(segs) - 1:
                    segs[-2:] = [_merge_two(segs[-2], segs[-1])]
                else:
                    d_left = abs(seg["bpm"] - segs[idx - 1]["bpm"])
                    d_right = abs(seg["bpm"] - segs[idx + 1]["bpm"])
                    if d_left <= d_right:
                        segs[idx - 1 : idx + 1] = [_merge_two(segs[idx - 1], seg)]
                    else:
                        segs[idx : idx + 2] = [_merge_two(seg, segs[idx + 1])]
                changed = True
                break

    # Final pass: merge adjacent segments whose dominant BPM ended up within min_jump_ratio
    merged = [segs[0]]
    for seg in segs[1:]:
        if abs(seg["bpm"] - merged[-1]["bpm"]) / max(1.0, merged[-1]["bpm"]) < min_jump_ratio:
            merged[-1] = _merge_two(merged[-1], seg)
        else:
            merged.append(seg)
    return merged


def _macro_downsample_bands(bands, fps, smooth_sec=0.40, ds=8):
    """Box-smooths by `smooth_sec` and downsamples by `ds` (~10.8 Hz) for bar-level structural matching."""
    k = max(3, int(round(smooth_sec * fps)))
    pad_l = k // 2
    pad_r = k - 1 - pad_l
    out = {}
    for b in ("low", "mid", "high"):
        x = bands[b]
        if len(x) == 0:
            out[b] = np.zeros(1, dtype=np.float32)
            continue
        xp = np.pad(x.astype(np.float64), (pad_l, pad_r), mode="edge")
        cs = np.concatenate(([0.0], np.cumsum(xp)))
        sm = (cs[k:] - cs[:-k]) / float(k)
        out[b] = sm[::ds].astype(np.float32)
    return out


def _macro_corr_for_lags(audio_mac, score_mac, base_off_f, lag0_grid_f, ds=8):
    """
    Fast FFT whole-regime macro structural correlation (~0.4ms) over `lag0_grid_f`.
    Resolves ±1/±2-bar periodic groove ambiguities using section drops, tom fills,
    silent breaks, and chorus crashes across the full regime!
    """
    n_lags = len(lag0_grid_f)
    if n_lags == 0:
        return np.zeros(0, dtype=np.float32)
    ns = len(score_mac["mid"])
    na = len(audio_mac["mid"])
    if ns < 12 or na < 12:
        return np.zeros(n_lags, dtype=np.float32)

    lag_m = np.round((base_off_f + lag0_grid_f) / float(ds)).astype(np.int32)
    min_lm = int(np.min(lag_m))
    max_lm = int(np.max(lag_m))
    c_lm = (min_lm + max_lm) // 2
    h_lm = max(2, (max_lm - min_lm) // 2 + 2)
    base_lm = c_lm - h_lm

    _, corr_m = _multiband_corr_slice(audio_mac, score_mac, 0, ns, c_lm, h_lm, pearson=True)
    idxs = np.clip(lag_m - base_lm, 0, len(corr_m) - 1)
    return corr_m[idxs].astype(np.float32)


def _stretch_score_segment(score_bands, scale, src0, src1):
    """Linearly resamples [src0:src1] of the 3 drum score bands by `scale` for zero-smear scale search."""
    src_len = max(2, src1 - src0)
    dst_len = max(2, int(round(src_len * scale)))
    idx = np.linspace(src0, src1 - 1, dst_len)
    base_x = np.arange(len(score_bands["mid"]))
    return {
        "low": np.interp(idx, base_x, score_bands["low"]).astype(np.float32),
        "mid": np.interp(idx, base_x, score_bands["mid"]).astype(np.float32),
        "high": np.interp(idx, base_x, score_bands["high"]).astype(np.float32),
    }


def _fit_hough_segment(
    audio_bands,
    score_bands,
    fps,
    audio_dur,
    seg_start_sec,
    seg_end_sec,
    first_drum_sec,
    last_drum_sec,
    lag0_min_sec,
    lag0_max_sec,
    expected_lag_sec=None,
    is_opening_regime=True,
    max_probes=14,
):
    """
    Zero-Smear Scale-Stretched 2D (lag_0, tempo_slope) Pre-Fit over a contiguous tempo regime
    [seg_start_sec, seg_end_sec]. Resampling the score envelope at each candidate tempo scale
    (0.5% grid in ±7.5%) completely eliminates intra-window BPM smear even on ±3-6% off-BPM
    tabs (e.g. Iron Maiden 120->170/180 BPM, Slipknot 145 vs 140.7 BPM).
    Returns: (best_lag0_sec, best_slope, ref_t_sec)
    """
    n_score_frames = len(score_bands["mid"])
    n_a = len(audio_bands["mid"])
    ref_t = first_drum_sec if is_opening_regime else seg_start_sec
    src0 = max(0, int(round(seg_start_sec * fps)))
    src1 = min(n_score_frames, max(src0 + 4, int(round(seg_end_sec * fps))))
    active_span = max(1.0, last_drum_sec - first_drum_sec)

    lag0_grid_f = np.arange(
        int(round(lag0_min_sec * fps)),
        int(round(lag0_max_sec * fps)) + 1,
        2,
        dtype=np.int32,
    )
    if len(lag0_grid_f) == 0:
        lag0_grid_f = np.array([int(round((expected_lag_sec or 0.0) * fps))], dtype=np.int32)

    center_f = int(round(0.5 * (lag0_min_sec + lag0_max_sec) * fps))
    half_f = max(int(2.0 * fps), int(round(0.5 * (lag0_max_sec - lag0_min_sec) * fps)) + 10)
    base_lag_f = center_f - half_f
    n_lag_bins = 2 * half_f + 1

    # Precompute macro 0.40s-smoothed audio envelope once (~10.8 Hz) for whole-regime structural tie-breaking
    macro_ds = 8
    audio_mac = _macro_downsample_bands(audio_bands, fps, smooth_sec=0.40, ds=macro_ds)
    mac_tot = audio_mac["low"] + audio_mac["mid"] + audio_mac["high"]
    active_mac = mac_tot[mac_tot > 0.06]
    reg_med_en = float(np.median(active_mac)) if len(active_mac) > 12 else 0.28
    active_mac_idx = np.where(mac_tot > max(0.06, 0.25 * reg_med_en))[0]
    audio_active_end_sec = (
        float((active_mac_idx[-1] + 1) * macro_ds) / fps if len(active_mac_idx) > 0 else audio_dur
    )

    # For non-opening regimes (after an explicit tempo change >= 12%), check whether the score
    # itself has a silent break / drop immediately before `seg_start_sec` (e.g. Run to the Hills M24->M25).
    score_has_break = False
    if not is_opening_regime and seg_start_sec >= 1.2:
        sb_b0 = max(0, int(round((seg_start_sec - 1.15) * fps)))
        sb_b1 = max(sb_b0 + 1, int(round((seg_start_sec - 0.12) * fps)))
        sb_a0 = min(n_score_frames - 1, int(round(seg_start_sec * fps)))
        sb_a1 = min(n_score_frames, int(round((seg_start_sec + 1.50) * fps)))
        if sb_b1 > sb_b0 and sb_a1 > sb_a0:
            s_bef = float(
                np.mean(score_bands["low"][sb_b0:sb_b1])
                + np.mean(score_bands["mid"][sb_b0:sb_b1])
                + np.mean(score_bands["high"][sb_b0:sb_b1])
            )
            s_aft = float(
                np.mean(score_bands["low"][sb_a0:sb_a1])
                + np.mean(score_bands["mid"][sb_a0:sb_a1])
                + np.mean(score_bands["high"][sb_a0:sb_a1])
            )
            score_has_break = (s_aft > 1e-4) and (s_bef < 0.55 * s_aft)

    # Causal first-drum entry prior + tempo-boundary break-to-entry structural contrast:
    #  - Penalize starting before audio t=0 or inside dead silence (e.g. Korn 0..6.4s video intro)
    #  - Penalize skipping real Kick+Snare drums that were ALREADY playing before entry_t
    #    (including short <1.2s pre-entry windows so +1-beat skips are caught cleanly!)
    #  - On tempo-jump boundaries preceded by a rest/break, require `a_bef` to actually drop
    #    below the song's median playing energy (`reg_med_en`) before `a_aft` re-enters loudly
    #    (prevents confusing a loud chorus/vocal rise with a genuine silent break!)
    # O(1) prefix-sum counters for percentile-95 > 0.25 check (replaces 1,100+ slow np.percentile calls!)
    l_gt25 = np.concatenate(([0], np.cumsum(audio_bands["low"] > 0.25, dtype=np.int32))) if n_a > 0 else None
    m_gt25 = np.concatenate(([0], np.cumsum(audio_bands["mid"] > 0.25, dtype=np.int32))) if n_a > 0 else None

    lag0_bonus = np.zeros(len(lag0_grid_f), dtype=np.float32)
    for li, lf in enumerate(lag0_grid_f):
        l_sec = lf / fps
        if is_opening_regime:
            entry_t = first_drum_sec + l_sec
            ef = int(round(entry_t * fps))
            prior = -0.004 * abs(l_sec)
            if entry_t < -0.15:
                prior -= 0.30
            ef_chk = max(0, min(n_a - 1, ef)) if n_a > 0 else 0
            if n_a > 0:
                e0 = max(0, ef_chk - int(0.15 * fps))
                e1 = min(n_a, ef_chk + int(1.8 * fps))
                if e1 > e0:
                    e_en = float(
                        np.max(audio_bands["low"][e0:e1]) * 0.35
                        + np.max(audio_bands["mid"][e0:e1]) * 0.35
                        + np.max(audio_bands["high"][e0:e1]) * 0.30
                    )
                    prior += 0.05 * min(1.0, e_en)
                    if e_en < 0.16:
                        prior -= 0.28
                if entry_t >= 0.50:
                    pe1 = max(0, ef_chk - int(0.22 * fps))
                    pe0 = max(0, ef_chk - int(3.50 * fps))
                    wlen = pe1 - pe0
                    if wlen > int(0.15 * fps):
                        p95_thresh = max(1, int(0.05 * wlen))
                        l_hi = int(l_gt25[pe1] - l_gt25[pe0]) >= p95_thresh
                        m_hi = int(m_gt25[pe1] - m_gt25[pe0]) >= p95_thresh
                        short_win = wlen < int(1.2 * fps)
                        if (l_hi and m_hi) or (
                            short_win
                            and float(np.max(audio_bands["low"][pe0:pe1])) > 0.55
                            and float(np.max(audio_bands["mid"][pe0:pe1])) > 0.55
                        ):
                            prior -= 0.28
            lag0_bonus[li] = prior
        else:
            dl = l_sec - float(expected_lag_sec or 0.0)
            cont_w = 0.0025 if score_has_break else 0.008
            prior = -cont_w * (dl * dl)
            if score_has_break and n_a > 0:
                cand_t = seg_start_sec + l_sec
                b0 = max(0, int(round((cand_t - 1.15) * fps)))
                b1 = max(b0 + 1, min(n_a, int(round((cand_t - 0.12) * fps))))
                a0 = max(0, min(n_a - 1, int(round(cand_t * fps))))
                a1 = min(n_a, max(a0 + 1, int(round((cand_t + 1.50) * fps))))
                if b1 > b0 and a1 > a0:
                    a_bef = float(
                        np.mean(audio_bands["low"][b0:b1])
                        + np.mean(audio_bands["mid"][b0:b1])
                        + np.mean(audio_bands["high"][b0:b1])
                    )
                    a_aft = float(
                        np.mean(audio_bands["low"][a0:a1])
                        + np.mean(audio_bands["mid"][a0:a1])
                        + np.mean(audio_bands["high"][a0:a1])
                    )
                    quiet_drop = (reg_med_en - a_bef) / max(0.10, reg_med_en)
                    entry_rise = (a_aft - a_bef) / max(0.15, a_aft)
                    if quiet_drop > 0.12 and entry_rise > 0.05:
                        brk_score = min(quiet_drop, entry_rise)
                    elif quiet_drop <= 0.08:
                        # Loud drums are already roaring right before cand_t -> NOT a silent break!
                        brk_score = -0.15
                    else:
                        brk_score = 0.0
                    prior += 0.32 * float(np.clip(brk_score, -0.35, 1.0))
            lag0_bonus[li] = prior

    n_sub = min(max_probes, max(5, int(active_span / 12.0)))
    sub_fracs = np.linspace(0.0, 1.0, n_sub)
    dil_r = 8  # ±8 frames (±93ms): tolerates human rubato bow without merging adjacent beats

    def _build_sub_wins(st_sb, scale):
        st_len = len(st_sb["mid"])
        st_f = int(round((first_drum_sec - seg_start_sec) * scale * fps))
        st_l = min(st_len, int(round((last_drum_sec - seg_start_sec) * scale * fps)))
        win_f = min(max(10, st_l - st_f), int(round(6.5 * fps)))
        wins = []
        if is_opening_regime and first_drum_sec >= 1.5:
            ew0 = max(0, int(round((first_drum_sec - min(4.0, first_drum_sec) - seg_start_sec) * scale * fps)))
            ew1 = min(st_len, int(round((first_drum_sec + 6.0 - seg_start_sec) * scale * fps)))
            if ew1 > ew0 + 20:
                wins.append((ew0, ew1, 1.8))
        elif is_opening_regime:
            ew0 = max(0, st_f)
            ew1 = min(st_len, st_f + int(round(5.0 * fps)))
            if ew1 > ew0 + 20:
                wins.append((ew0, ew1, 1.3))
        if win_f >= int(1.5 * fps):
            for fr in sub_fracs:
                w0 = int(round(st_f + fr * max(0, (st_l - st_f) - win_f)))
                w1 = min(st_len, w0 + win_f)
                en_l = float(np.sum(st_sb["low"][w0:w1]))
                en_m = float(np.sum(st_sb["mid"][w0:w1]))
                en_h = float(np.sum(st_sb["high"][w0:w1]))
                if (en_l + en_m + en_h) < 1.5:
                    continue
                wt = 1.0 if (en_l > 0.5 and en_m > 0.5) else 0.55
                wins.append((w0, w1, wt))
        return wins

    slope_grid = np.linspace(-0.075, 0.075, 31) if active_span >= 12.0 else np.array([0.0])
    max_end_f = int(round((audio_dur + 5.0) * fps))
    idxs = np.clip(lag0_grid_f - base_lag_f, 0, n_lag_bins - 1)

    coarse_candidates = []  # (score, lag0_f, slope)
    for slope in slope_grid:
        sl = float(slope)
        scale = 1.0 + sl
        mapped_last_f = int(round((ref_t + (last_drum_sec - ref_t) * scale) * fps))
        valid_mask = (lag0_grid_f + mapped_last_f) <= max_end_f
        if not np.any(valid_mask):
            continue

        st_sb = _stretch_score_segment(score_bands, scale, src0, src1)
        wins = _build_sub_wins(st_sb, scale)
        if not wins:
            continue

        base_off_f = int(round((ref_t + (seg_start_sec - ref_t) * scale) * fps))
        acc = np.zeros(len(lag0_grid_f), dtype=np.float32)
        w_tot = 0.0
        for (w0, w1, wt) in wins:
            _, c = _multiband_corr_slice(audio_bands, st_sb, w0, w1, base_off_f + center_f, half_f, pearson=True)
            cs = np.tanh(c / 0.35).astype(np.float32)
            cd = cs.copy()
            for sh in range(1, dil_r + 1):
                cd[sh:] = np.maximum(cd[sh:], cs[:-sh])
                cd[:-sh] = np.maximum(cd[:-sh], cs[sh:])
            acc += wt * cd[idxs]
            w_tot += wt

        # Whole-regime macro structural correlation (~0.4ms) breaks ±1/±2-bar periodic groove ties!
        st_mac = _macro_downsample_bands(st_sb, fps, smooth_sec=0.40, ds=macro_ds)
        mac_c = _macro_corr_for_lags(audio_mac, st_mac, base_off_f, lag0_grid_f, ds=macro_ds)

        # Gentle trailing-silence guard: penalize shifting score drum notes past the active audio ending
        mapped_last_t = (lag0_grid_f.astype(np.float64) + mapped_last_f) / fps
        tail_pen = np.minimum(0.25, 0.07 * np.maximum(0.0, mapped_last_t - (audio_active_end_sec + 1.0))).astype(np.float32)

        fine_norm = acc / max(1e-6, w_tot)
        total = 0.80 * fine_norm + 0.20 * mac_c + lag0_bonus - tail_pen - 0.35 * (sl * sl)
        total = np.where(valid_mask, total, -1e9)
        bi = int(np.argmax(total))
        coarse_candidates.append((float(total[bi]), int(lag0_grid_f[bi]), sl))

    if not coarse_candidates:
        return float(expected_lag_sec or 0.0), 0.0, float(ref_t)

    # Select up to 3 distinct coarse slope peaks (plus sl=0.0 anchor around best lag0)
    # and re-evaluate on UNDILATED stretched correlation so coarse dilation never blurs a steady-BPM song!
    coarse_candidates.sort(key=lambda x: -x[0])
    seed_pairs = []
    for sc_c, l_c, sl_c in coarse_candidates:
        if all(abs(sl_c - s[1]) >= 0.012 or abs(l_c - s[0]) >= int(0.4 * fps) for s in seed_pairs):
            seed_pairs.append((l_c, sl_c))
            if len(seed_pairs) >= 3:
                break
    best_lag0_f, best_slope = seed_pairs[0]
    if active_span >= 12.0 and all(abs(s[1]) > 0.008 for s in seed_pairs):
        seed_pairs.append((best_lag0_f, 0.0))

    best_fine = -1e9
    for seed_l, seed_sl in seed_pairs:
        f_lags = np.arange(seed_l - 8, seed_l + 9, 1, dtype=np.int32)
        f_center, f_half = seed_l, 10
        f_base = f_center - f_half
        f_slopes = (
            np.linspace(seed_sl - 0.005, seed_sl + 0.005, 7)
            if active_span >= 12.0
            else np.array([0.0])
        )
        # Interpolate causal bonus per fine lag so sub-window shifts cannot sneak past entry_t bounds
        f_bonus = (
            np.interp(f_lags.astype(np.float64), lag0_grid_f.astype(np.float64), lag0_bonus).astype(np.float32)
            if len(lag0_bonus)
            else np.zeros(len(f_lags), dtype=np.float32)
        )
        if is_opening_regime:
            f_entry_t = first_drum_sec + f_lags.astype(np.float64) / fps
            f_bonus = f_bonus - np.where(f_entry_t < -0.12, 0.35, 0.0).astype(np.float32)

        for slope in f_slopes:
            sl = float(slope)
            scale = 1.0 + sl
            st_sb = _stretch_score_segment(score_bands, scale, src0, src1)
            wins = _build_sub_wins(st_sb, scale)
            if not wins:
                continue
            base_off_f = int(round((ref_t + (seg_start_sec - ref_t) * scale) * fps))
            acc = np.zeros(len(f_lags), dtype=np.float32)
            w_tot = 0.0
            for (w0, w1, wt) in wins:
                _, c = _multiband_corr_slice(audio_bands, st_sb, w0, w1, base_off_f + f_center, f_half, pearson=True)
                acc += wt * np.tanh(c / 0.35)[f_lags - f_base]
                w_tot += wt
            # Evaluate macro structural score once at seed_l (scalar) so it disambiguates
            # competing bar-shifted seeds without introducing ds=8 quantization jitter on f_lags
            st_mac = _macro_downsample_bands(st_sb, fps, smooth_sec=0.40, ds=macro_ds)
            seed_mac = float(
                _macro_corr_for_lags(audio_mac, st_mac, base_off_f, np.array([seed_l], dtype=np.int32), ds=macro_ds)[0]
            )
            mapped_last_f = int(round((ref_t + (last_drum_sec - ref_t) * scale) * fps))
            f_last_t = (f_lags.astype(np.float64) + mapped_last_f) / fps
            f_tail_pen = np.minimum(0.25, 0.07 * np.maximum(0.0, f_last_t - (audio_active_end_sec + 1.0))).astype(np.float32)
            bonus_w = 1.0 if score_has_break else 0.55
            sc = 0.80 * (acc / max(1e-6, w_tot)) + 0.20 * seed_mac + bonus_w * f_bonus - f_tail_pen - 0.35 * (sl * sl)
            bi = int(np.argmax(sc))
            if float(sc[bi]) > best_fine:
                best_fine = float(sc[bi])
                best_lag0_f = int(f_lags[bi])
                best_slope = sl

    return float(best_lag0_f / fps), float(best_slope), float(ref_t)


def _stitch_regime_boundary(measures, prev_m_start, prev_m_end, next_start_sec):
    """
    Smoothly reconciles a ±1-2 bar community-tab discrepancy right at an explicit tempo-change
    boundary (`prev_m_end -> prev_m_end + 1`) by adjusting ONLY the final 1-2 boundary bars of
    the preceding regime so neither the verse before nor the section after gets distorted!
    """
    if prev_m_end < prev_m_start or prev_m_end >= len(measures):
        return
    prev_end_sec = float(measures[prev_m_end]["end_sec"])
    gap = next_start_sec - prev_end_sec
    if abs(gap) < 0.01:
        return

    if gap < 0.0:
        # Preceding regime overshot next_start_sec (e.g. tab wrote 24 bars instead of 23 studio bars).
        # Compress ONLY the final 1-2 bars right before the boundary to fit cleanly up to next_start_sec,
        # spreading across 2 bars whenever 1 bar alone would be squeezed below 55% of its duration!
        k_cut = prev_m_end
        min_k = max(prev_m_start, prev_m_end - 2)
        while k_cut > min_k:
            anchor_try = float(measures[k_cut]["start_sec"])
            span_try = max(0.05, prev_end_sec - anchor_try)
            avail_try = next_start_sec - anchor_try
            if anchor_try >= next_start_sec - 0.25 or (avail_try / span_try) < 0.55:
                k_cut -= 1
            else:
                break
        anchor_t = float(measures[k_cut]["start_sec"])
        avail = max(0.08 * (prev_m_end - k_cut + 1), next_start_sec - anchor_t)
        old_span = max(0.05, prev_end_sec - anchor_t)
        scale = avail / old_span
        cur_t = anchor_t
        for mi in range(k_cut, prev_m_end + 1):
            m = measures[mi]
            old_d = max(0.05, float(m["end_sec"]) - float(m["start_sec"]))
            new_d = max(0.05, old_d * scale)
            new_s = cur_t
            new_e = next_start_sec if mi == prev_m_end else (new_s + new_d)
            if new_e <= new_s + 0.04:
                new_e = new_s + 0.05
            m["start_sec"] = round(new_s, 4)
            m["end_sec"] = round(new_e, 4)
            m["bpm"] = round(float(m["bpm"]) * (old_d / max(0.05, new_e - new_s)), 2)
            cur_t = new_e
    else:
        # Preceding regime ended slightly early (e.g. missing rest/pause bar before tempo jump).
        # Extend ONLY the final boundary bar cleanly up to next_start_sec.
        m = measures[prev_m_end]
        old_d = max(0.05, float(m["end_sec"]) - float(m["start_sec"]))
        new_e = max(float(m["start_sec"]) + 0.05, next_start_sec)
        m["end_sec"] = round(new_e, 4)
        m["bpm"] = round(float(m["bpm"]) * (old_d / max(0.05, new_e - float(m["start_sec"]))), 2)


def _run_viterbi_refinement_pass(
    notes,
    measures,
    audio_bands,
    fps,
    audio_dur,
    regime_bounds=None,
    win_sec=8.0,
    step_sec=4.0,
    half_drift_sec=1.6,
    max_rubato=0.065,
    stiffness=26.0,
    reg_weight=0.020,
    add_opening_win=True,
):
    """
    Tempo-boundary-aware, anti-alias high-stiffness non-linear Viterbi DP rubato tracker.
    - Inside continuous steady-tempo sections: uses high quadratic stiffness (`22..30`) so
      genuine analog human rubato (±2-3%) tracks smoothly while 1-beat alias hops (±8-10%
      in 4s) are blocked!
    - Across explicit tempo-change boundaries or silent breaks: builds per-regime windows
      (never mixing two different BPMs in one correlation slice!), relaxes transition cost
      across the boundary, and never smooths residuals across a regime boundary.
    Returns: (new_notes, new_measures, match_pct, pearson_c0, anchor_centers, res_path_sec)
    """
    wm = [dict(m) for m in (measures or [])]
    wn = [dict(n) for n in notes]
    if not wn:
        return wn, wm, 0.0, 0.0, np.array([]), np.array([])

    pre_end = max(wn[-1]["timestamp_sec"], wm[-1]["end_sec"] if wm else 0.0)
    n_pre = int(np.ceil((pre_end + 4.0) * fps))
    pre_sb = _build_multiband_score_signals(wn, n_pre, fps)
    pf = wn[0]["timestamp_sec"]
    pl = wn[-1]["timestamp_sec"]
    win_f = int(round(win_sec * fps))

    # Build per-regime spans [(m_start, m_end, t_start, t_end)]
    if wm and regime_bounds and len(regime_bounds) >= 2:
        reg_spans = [
            (rb[0], rb[1], float(wm[rb[0]]["start_sec"]), float(wm[rb[1]]["end_sec"]))
            for rb in regime_bounds
        ]
    else:
        reg_spans = [(0, max(0, len(wm) - 1), pf, pl)]

    anchor_windows = []  # (w0, w1, reg_idx)
    for r_idx, (_, _, r_s, r_e) in enumerate(reg_spans):
        # Clamp to actual drum span inside this regime
        r_notes_t = [n["timestamp_sec"] for n in wn if r_s - 0.05 <= n["timestamp_sec"] <= r_e + 0.05]
        if not r_notes_t:
            continue
        rf = max(r_s, r_notes_t[0])
        rl = min(r_e, r_notes_t[-1])
        r_min_f = max(0, int(round(r_s * fps)))
        r_max_f = min(n_pre, int(round((r_e + 0.25) * fps)))

        if add_opening_win and (rl - rf) > win_sec + 1.5:
            ow0 = max(r_min_f, int(round((rf - min(0.8, rf - r_s if r_idx > 0 else rf)) * fps)))
            ow1 = min(r_max_f, int(round((rf + 4.5) * fps)))
            if ow1 > ow0 + 10:
                anchor_windows.append((ow0, ow1, r_idx))

        if (rl - rf) <= win_sec:
            w0 = max(r_min_f, int(round(rf * fps)))
            w1 = min(r_max_f, max(w0 + 20, int(round((rl + 0.5) * fps))))
            anchor_windows.append((w0, w1, r_idx))
        else:
            t_cur = rf
            r_wins = []
            while t_cur + win_sec * 0.60 < rl:
                w0 = max(r_min_f, int(round(t_cur * fps)))
                w1 = min(r_max_f, w0 + win_f)
                if w1 > w0 + int(2.0 * fps):
                    r_wins.append((w0, w1, r_idx))
                t_cur += step_sec
            end_w1 = min(r_max_f, int(round((rl + 0.4) * fps)))
            end_w0 = max(r_min_f, end_w1 - win_f)
            if end_w1 > end_w0 + int(2.0 * fps):
                if not r_wins or (end_w0 - r_wins[-1][0]) > int(2.0 * fps):
                    r_wins.append((end_w0, end_w1, r_idx))
            anchor_windows.extend(r_wins)

    if not anchor_windows:
        return wn, wm, 0.0, 0.0, np.array([]), np.array([])

    half_f = max(4, int(round(half_drift_sec * fps)))
    n_states = 2 * half_f + 1
    state_lags_f = np.arange(-half_f, half_f + 1, dtype=np.int32)
    n_win = len(anchor_windows)

    emissions = np.zeros((n_win, n_states), dtype=np.float32)
    win_centers = []
    win_regimes = []
    win_has_drums = []
    for k, (w0, w1, r_idx) in enumerate(anchor_windows):
        win_centers.append(0.5 * (w0 + w1) / fps)
        win_regimes.append(r_idx)
        en = (
            float(np.sum(pre_sb["low"][w0:w1]))
            + float(np.sum(pre_sb["mid"][w0:w1]))
            + float(np.sum(pre_sb["high"][w0:w1]))
        )
        if en < 2.0:
            win_has_drums.append(False)
        else:
            win_has_drums.append(True)
            _, ck = _multiband_corr_slice(audio_bands, pre_sb, w0, w1, 0, half_f, pearson=True)
            emissions[k] = ck

    # Normal in-regime stiff transitions vs relaxed across explicit tempo boundaries / silent breaks
    max_step_norm = max(5, int(round(max_rubato * step_sec * fps)))
    deltas_norm = np.arange(-max_step_norm, max_step_norm + 1, dtype=np.int32)
    ratios_norm = (deltas_norm.astype(np.float32) / fps) / max(1.0, step_sec)
    pen_norm = stiffness * (ratios_norm ** 2)

    max_step_brk = min(half_f, max(max_step_norm, int(round(1.10 * fps))))
    deltas_brk = np.arange(-max_step_brk, max_step_brk + 1, dtype=np.int32)
    ratios_brk = (deltas_brk.astype(np.float32) / fps) / max(1.0, step_sec)
    pen_brk = 1.2 * (ratios_brk ** 2)

    dp = np.full((n_win, n_states), -1e9, dtype=np.float32)
    backptr = np.zeros((n_win, n_states), dtype=np.int32)
    res_grid = state_lags_f.astype(np.float32) / fps
    dp[0] = emissions[0] - 0.30 * (res_grid ** 2)

    for k in range(1, n_win):
        prev = dp[k - 1]
        is_break = (win_regimes[k] != win_regimes[k - 1]) or (not win_has_drums[k - 1])
        use_deltas = deltas_brk if is_break else deltas_norm
        use_pen = pen_brk if is_break else pen_norm

        best_prev = np.full(n_states, -1e9, dtype=np.float32)
        best_arg = np.zeros(n_states, dtype=np.int32)
        for d_idx, d in enumerate(use_deltas):
            pen = use_pen[d_idx]
            if d >= 0:
                cand = prev[: n_states - d] - pen
                mask = cand > best_prev[d:]
                best_prev[d:] = np.where(mask, cand, best_prev[d:])
                best_arg[d:] = np.where(mask, np.arange(0, n_states - d, dtype=np.int32), best_arg[d:])
            else:
                ad = -d
                cand = prev[ad:] - pen
                mask = cand > best_prev[: n_states - ad]
                best_prev[: n_states - ad] = np.where(mask, cand, best_prev[: n_states - ad])
                best_arg[: n_states - ad] = np.where(mask, np.arange(ad, n_states, dtype=np.int32), best_arg[: n_states - ad])

        # Centering prior stronger at regime start (after regime Hough pre-fit) and gentle inside
        cur_reg_w = 0.25 if (win_regimes[k] != win_regimes[k - 1]) else reg_weight
        dp[k] = emissions[k] + best_prev - cur_reg_w * (res_grid ** 2)
        backptr[k] = best_arg

    path_idx = np.zeros(n_win, dtype=np.int32)
    path_idx[-1] = int(np.argmax(dp[-1]))
    for k in range(n_win - 2, -1, -1):
        path_idx[k] = backptr[k + 1, path_idx[k + 1]]

    res_path_sec = np.zeros(n_win, dtype=np.float64)
    for k in range(n_win):
        st = int(path_idx[k])
        ref_st = _refine_peak_subframe(emissions[k], st) if win_has_drums[k] else float(st)
        res_path_sec[k] = float((state_lags_f[0] + ref_st) / fps)

    # Light [0.15, 0.70, 0.15] smoothing strictly WITHIN each regime (NEVER across a regime boundary!)
    if n_win >= 3:
        sm = res_path_sec.copy()
        for k in range(1, n_win - 1):
            if win_regimes[k - 1] == win_regimes[k] == win_regimes[k + 1]:
                sm[k] = 0.15 * res_path_sec[k - 1] + 0.70 * res_path_sec[k] + 0.15 * res_path_sec[k + 1]
        res_path_sec = sm

    ac = np.array(win_centers, dtype=np.float64)
    if wm:
        # Build per-regime residual interpolators so boundaries stay razor-sharp
        reg_interps = {}
        for r_idx in range(len(reg_spans)):
            r_ks = [k for k in range(n_win) if win_regimes[k] == r_idx]
            if r_ks:
                reg_interps[r_idx] = (
                    np.array([win_centers[k] for k in r_ks], dtype=np.float64),
                    np.array([res_path_sec[k] for k in r_ks], dtype=np.float64),
                )

        for r_idx, (m_s, m_e, _, _) in enumerate(reg_spans):
            if r_idx in reg_interps:
                rx, ry = reg_interps[r_idx]
            else:
                rx, ry = ac, res_path_sec

            prev_end = 0.0 if r_idx == 0 else None
            for mi in range(m_s, min(len(wm), m_e + 1)):
                m = wm[mi]
                old_s = float(m["start_sec"])
                old_e = float(m["end_sec"])
                old_dur = max(0.05, old_e - old_s)
                raw_s = max(0.0, old_s + float(np.interp(old_s, rx, ry)))
                new_s = max(prev_end, raw_s) if prev_end is not None else raw_s
                new_e = max(new_s + 0.05, old_e + float(np.interp(old_e, rx, ry)))
                m["start_sec"] = round(new_s, 4)
                m["end_sec"] = round(new_e, 4)
                m["bpm"] = round(float(m["bpm"]) * (old_dur / max(0.05, new_e - new_s)), 2)
                prev_end = new_e

            # Cleanly stitch boundary with previous regime without distorting verse bars!
            if r_idx > 0 and m_s < len(wm):
                prev_ms, prev_me, _, _ = reg_spans[r_idx - 1]
                _stitch_regime_boundary(wm, prev_ms, prev_me, float(wm[m_s]["start_sec"]))

        new_notes = _reposition_notes_from_measures(wn, wm)
    else:
        new_notes = []
        for n in wn:
            nn = dict(n)
            tf = max(0.0, nn["timestamp_sec"] + float(np.interp(nn["timestamp_sec"], ac, res_path_sec)))
            nn["timestamp_sec"] = round(tf, 4)
            nn["timestamp_ms"] = round(tf * 1000.0, 2)
            new_notes.append(nn)
        new_notes.sort(key=lambda x: (x["timestamp_sec"], x.get("midi_note", 0)))

    match_pct = _compute_honest_match_score(new_notes, audio_bands, fps, tolerance_sec=0.045)
    pearson_c0 = _compute_post_warp_pearson_score(new_notes, audio_bands, fps, audio_dur)
    return new_notes, wm, match_pct, pearson_c0, ac, res_path_sec


def warped_multiband_sync(
    notes,
    audio_path,
    bpm=120.0,
    measures=None,
    video_points=None,
    video_points_match_type=None,
    precomputed_audio=None,
):
    """
    Master 3-tier drift-free synchronization engine (v5_regime_hough):
      Tier 1: Exact Songsterr `video-points` measure map (when matching YouTube videoId)
      Tier 2: Studio `video-points` curve prior + Viterbi refinement
      Tier 3: Tempo-Regime-Aware Piecewise 2D Global (lag_0, tempo_scale) Hough Pre-Fit +
              High-Stiffness Anti-Alias Tempo-Boundary-Aware Multi-Pass Viterbi Tracker
    """
    t0 = time.time()
    measures = [dict(m) for m in (measures or [])]

    if not notes:
        return {
            "notes": [],
            "measures": measures,
            "match_score_pct": 0.0,
            "mean_pearson_corr": 0.0,
            "tempo_scale_pct": 0.0,
            "applied_lag_ms": 0.0,
            "drift_compensated_ms": 0.0,
            "sync_method": "none",
            "anchor_points": [],
            "bpm": bpm,
            "audio_duration_sec": 0.0,
        }

    # 1. Reuse precomputed audio envelopes if provided, otherwise extract once
    if precomputed_audio is not None:
        audio_bands, fps, audio_dur = precomputed_audio
    else:
        isolated_drums = _resolve_isolated_drums(audio_path)
        target_audio = isolated_drums if isolated_drums else audio_path
        is_isolated = bool(isolated_drums)
        audio_bands, fps, audio_dur = extract_multiband_percussive_onsets(
            target_audio, sr=22050, n_fft=1024, hop_length=256, is_isolated_drums=is_isolated
        )

    working_notes = [dict(n) for n in notes]
    working_measures = [dict(m) for m in measures]
    sync_method = "multiband_hpss_viterbi"

    # 2. TIER 1 & TIER 2: Apply Songsterr `video-points` if available!
    if video_points and working_measures:
        if video_points_match_type == "exact_video":
            working_notes, working_measures = _apply_video_points_to_measures(
                working_notes, working_measures, video_points
            )
            n_s = max(len(audio_bands["mid"]), int((working_notes[-1]["timestamp_sec"] + 5.0) * fps))
            score_bands = _build_multiband_score_signals(working_notes, n_s, fps)
            first_t = working_notes[0]["timestamp_sec"]
            w0 = int(first_t * fps)
            w1 = min(n_s, int((first_t + 60.0) * fps))
            lags, corr = _multiband_corr_slice(audio_bands, score_bands, w0, w1, 0, int(0.25 * fps))
            best_i = int(np.argmax(corr))
            micro_lag_sec = float((lags[0] + _refine_peak_subframe(corr, best_i)) / fps)
            if abs(micro_lag_sec) <= 0.20 and float(corr[best_i]) > 0.15:
                for m in working_measures:
                    m["start_sec"] = round(max(0.0, m["start_sec"] + micro_lag_sec), 4)
                    m["end_sec"] = round(max(m["start_sec"] + 0.05, m["end_sec"] + micro_lag_sec), 4)
                working_notes = _reposition_notes_from_measures(working_notes, working_measures)
            else:
                micro_lag_sec = 0.0

            match_pct = _compute_honest_match_score(working_notes, audio_bands, fps)
            pearson_c0 = _compute_post_warp_pearson_score(working_notes, audio_bands, fps, audio_dur)
            print(
                f"[✓] TIER-1 Exact Songsterr video-points sync in {time.time()-t0:.2f}s | "
                f"fine_shift={micro_lag_sec*1000:+.1f}ms | honest_match={match_pct}% | pearson_c0={pearson_c0:+.3f}"
            )
            return {
                "notes": working_notes,
                "measures": working_measures,
                "match_score_pct": match_pct,
                "mean_pearson_corr": pearson_c0,
                "tempo_scale_pct": 0.0,
                "applied_lag_ms": round(micro_lag_sec * 1000.0, 1),
                "drift_compensated_ms": 0.0,
                "sync_method": "songsterr_video_points",
                "anchor_points": [{"score_sec": 0.0, "lag_ms": round(micro_lag_sec * 1000.0, 1)}],
                "bpm": bpm,
                "audio_duration_sec": audio_dur,
            }
        else:
            vp_shift = float(video_points[0]) - working_measures[0]["start_sec"]
            rel_vp = [max(0.0, float(p) - vp_shift) for p in video_points]
            working_notes, working_measures = _apply_video_points_to_measures(
                working_notes, working_measures, rel_vp
            )
            sync_method = "video_points_plus_viterbi"

    # 3. TIER 3: Stage A — Piecewise Tempo-Regime 2D Global (lag_0, tempo_scale) Hough Pre-Fit
    score_end_sec = max(
        working_notes[-1]["timestamp_sec"],
        working_measures[-1]["end_sec"] if working_measures else 0.0,
    )
    n_score_frames = int(np.ceil((score_end_sec + 4.0) * fps))
    score_bands = _build_multiband_score_signals(working_notes, n_score_frames, fps)

    first_drum_sec = working_notes[0]["timestamp_sec"]
    last_drum_sec = working_notes[-1]["timestamp_sec"]
    active_span = max(1.0, last_drum_sec - first_drum_sec)

    regimes = _detect_tempo_regimes(working_measures, working_notes, min_jump_ratio=0.12, min_regime_sec=14.0)
    regime_bounds = []  # [(m_start, m_end), ...]

    if len(regimes) >= 2 and working_measures:
        regime_bounds = [(r["m_start"], r["m_end"]) for r in regimes]
        regime_slopes = []
        regime_weights = []
        prev_end_audio = None

        for r_idx, reg in enumerate(regimes):
            r_s = reg["start_sec"]
            r_e = reg["end_sec"]
            r_notes_t = [n["timestamp_sec"] for n in working_notes if r_s - 0.05 <= n["timestamp_sec"] <= r_e + 0.05]
            r_first = r_notes_t[0] if r_notes_t else r_s
            r_last = r_notes_t[-1] if r_notes_t else r_e

            if r_idx == 0:
                lag_min = max(-22.0, -r_first - 0.6, -16.0)
                lag_max = min(18.0, max(4.0, (audio_dur - last_drum_sec) + 12.0))
                lag_r, slope_r, ref_r = _fit_hough_segment(
                    audio_bands, score_bands, fps, audio_dur,
                    r_s, r_e, r_first, r_last,
                    lag0_min_sec=lag_min, lag0_max_sec=lag_max,
                    expected_lag_sec=None, is_opening_regime=True, max_probes=14,
                )
            else:
                exp_lag = float(prev_end_audio) - r_s
                lag_min = max(exp_lag - 4.5, -r_s + 0.5)
                lag_max = min(exp_lag + 4.5, (audio_dur - r_last) + 6.0)
                if lag_max < lag_min:
                    lag_min, lag_max = exp_lag - 2.0, exp_lag + 2.0
                lag_r, slope_r, ref_r = _fit_hough_segment(
                    audio_bands, score_bands, fps, audio_dur,
                    r_s, r_e, r_first, r_last,
                    lag0_min_sec=lag_min, lag0_max_sec=lag_max,
                    expected_lag_sec=exp_lag, is_opening_regime=False, max_probes=14,
                )

            def _map_r(t_val, _l=lag_r, _sl=slope_r, _rf=ref_r):
                return max(0.0, t_val + _l + _sl * (t_val - _rf))

            m_s, m_e = reg["m_start"], reg["m_end"]
            prev_m_end_t = 0.0 if r_idx == 0 else None
            for mi in range(m_s, m_e + 1):
                m = working_measures[mi]
                old_s = float(m["start_sec"])
                old_e = float(m["end_sec"])
                old_dur = max(0.05, old_e - old_s)
                raw_s = _map_r(old_s)
                new_s = max(prev_m_end_t, raw_s) if prev_m_end_t is not None else raw_s
                new_e = max(new_s + 0.05, _map_r(old_e))
                m["start_sec"] = round(new_s, 4)
                m["end_sec"] = round(new_e, 4)
                m["bpm"] = round(float(m["bpm"]) * (old_dur / max(0.05, new_e - new_s)), 2)
                prev_m_end_t = new_e

            if r_idx > 0:
                prev_reg = regimes[r_idx - 1]
                _stitch_regime_boundary(
                    working_measures, prev_reg["m_start"], prev_reg["m_end"], float(working_measures[m_s]["start_sec"])
                )

            prev_end_audio = float(working_measures[m_e]["end_sec"])
            regime_slopes.append(slope_r)
            regime_weights.append(max(1.0, r_e - r_s))
            print(
                f"  [*] Stage A Regime #{r_idx+1} (M{m_s+1}-M{m_e+1}, {reg['bpm']:.0f} BPM): "
                f"lag={lag_r*1000:+.1f}ms, slope={slope_r*100:+.2f}%, audio=[{working_measures[m_s]['start_sec']:.2f}s..{prev_end_audio:.2f}s]"
            )

        working_notes = _reposition_notes_from_measures(working_notes, working_measures)
        best_slope = float(np.average(regime_slopes, weights=regime_weights))
        init_lag0_sec = float(working_notes[0]["timestamp_sec"] - notes[0]["timestamp_sec"])
    else:
        dur_diff_signed = audio_dur - score_end_sec
        lag0_min_sec = max(-22.0, -first_drum_sec - 0.6, -16.0)
        lag0_max_sec = min(18.0, max(4.0, (audio_dur - last_drum_sec) + 12.0, dur_diff_signed + 6.0))
        init_lag0_sec, best_slope, ref_t = _fit_hough_segment(
            audio_bands, score_bands, fps, audio_dur,
            0.0, score_end_sec, first_drum_sec, last_drum_sec,
            lag0_min_sec=lag0_min_sec, lag0_max_sec=lag0_max_sec,
            expected_lag_sec=None, is_opening_regime=True, max_probes=18,
        )
        print(
            f"[*] Stage A 2D Hough Pre-Fit: lag0={init_lag0_sec*1000:+.1f}ms, "
            f"tempo_scale={1.0+best_slope:.4f} ({best_slope*100:+.2f}%), "
            f"first_drum={first_drum_sec:.2f}s"
        )

        def _lin_map(t_s):
            return max(0.0, t_s + init_lag0_sec + best_slope * (t_s - ref_t))

        if working_measures:
            prev_end = 0.0
            for m in working_measures:
                old_s = float(m["start_sec"])
                old_e = float(m["end_sec"])
                old_dur = max(0.05, old_e - old_s)
                new_s = max(prev_end, _lin_map(old_s))
                new_e = max(new_s + 0.05, _lin_map(old_e))
                m["start_sec"] = round(new_s, 4)
                m["end_sec"] = round(new_e, 4)
                m["bpm"] = round(float(m["bpm"]) * (old_dur / max(0.05, new_e - new_s)), 2)
                prev_end = new_e
            working_notes = _reposition_notes_from_measures(working_notes, working_measures)
        else:
            for n in working_notes:
                nt = _lin_map(n["timestamp_sec"])
                n["timestamp_sec"] = round(nt, 4)
                n["timestamp_ms"] = round(nt * 1000.0, 2)

    # =========================================================================
    # STAGE B: High-Stiffness, Tempo-Boundary-Aware Non-Linear Viterbi Tracker
    # =========================================================================
    # Pass 1: 6s/3s windows (low intra-window rubato smear) over ±2.2s corridor with
    # crisp anti-alias stiffness=24.0 (blocks 1-beat alias hops while tracking ±3% analog rubato!)
    synced_notes, working_measures, match_score_pct, mean_pearson_corr, anchor_centers, res_path_sec = (
        _run_viterbi_refinement_pass(
            working_notes,
            working_measures,
            audio_bands,
            fps,
            audio_dur,
            regime_bounds=regime_bounds,
            win_sec=6.0,
            step_sec=3.0,
            half_drift_sec=2.20,
            max_rubato=0.065,
            stiffness=24.0,
            reg_weight=0.012,
            add_opening_win=True,
        )
    )

    refinement_tag = f"R{max(1, len(regime_bounds))}-P1"

    # Fine 4.5s/2.25s micro-drift polish pass (±0.22s, stiffness=26.0) eliminates residual 20-60ms
    # human rubato drift without ever hopping a beat; accepted only if un-snapped Pearson improves
    # (skipped on dead/uncorrelated candidates with Pearson < 0.08 to save CPU on 1 vCPU GCP VMs)
    if active_span >= 16.0 and mean_pearson_corr >= 0.08:
        cand_n2, cand_m2, mp2, pc2, ac2, rp2 = _run_viterbi_refinement_pass(
            synced_notes,
            working_measures,
            audio_bands,
            fps,
            audio_dur,
            regime_bounds=regime_bounds,
            win_sec=4.5,
            step_sec=2.25,
            half_drift_sec=0.22,
            max_rubato=0.045,
            stiffness=26.0,
            reg_weight=0.015,
            add_opening_win=True,
        )
        if pc2 > mean_pearson_corr + 0.001:
            synced_notes, working_measures, match_score_pct, mean_pearson_corr = cand_n2, cand_m2, mp2, pc2
            anchor_centers, res_path_sec = ac2, rp2
            refinement_tag += "+P2"

    # Compute exact net initial offset & total drift span relative to raw score
    applied_initial_ms = (
        round((synced_notes[0]["timestamp_sec"] - notes[0]["timestamp_sec"]) * 1000.0, 1)
        if (synced_notes and notes)
        else 0.0
    )
    if working_measures and measures and len(working_measures) == len(measures):
        deltas_ms = [(working_measures[i]["start_sec"] - measures[i]["start_sec"]) * 1000.0 for i in range(len(measures))]
        drift_span_ms = round(float(max(deltas_ms) - min(deltas_ms)), 1)
    else:
        drift_span_ms = round(float((np.max(res_path_sec) - np.min(res_path_sec)) * 1000.0), 1) if len(res_path_sec) else 0.0

    anchor_summary = [
        {"score_sec": round(float(anchor_centers[k]), 1), "lag_ms": round(float(res_path_sec[k] * 1000.0), 1)}
        for k in range(len(anchor_centers))
    ]

    elapsed = time.time() - t0
    print(
        f"[✓] Warped v6 Macro-Regime-Hough + Stiff Viterbi ({refinement_tag}) COMPLETE in {elapsed:.2f}s ({sync_method}) | "
        f"Init Offset: {applied_initial_ms:+.1f}ms | Tempo Scale: {best_slope*100:+.2f}% | "
        f"Drift Compensated: {drift_span_ms:.1f}ms | Honest Match: {match_score_pct}% | Pearson c@0: {mean_pearson_corr:+.3f}"
    )

    return {
        "notes": synced_notes,
        "measures": working_measures,
        "match_score_pct": match_score_pct,
        "mean_pearson_corr": mean_pearson_corr,
        "tempo_scale_pct": round(best_slope * 100.0, 2),
        "applied_lag_ms": round(applied_initial_ms, 1),
        "drift_compensated_ms": round(drift_span_ms, 1),
        "sync_method": sync_method,
        "anchor_points": anchor_summary,
        "bpm": bpm,
        "audio_duration_sec": round(audio_dur, 3),
    }
