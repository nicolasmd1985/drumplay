#!/usr/bin/env python3
"""
DrumPlay - Hybrid Audio-to-Score Tournament, Validator & Refiner
=================================================================
Combines free community Guitar Pro / MIDI drum scores with physical audio DSP analysis
(HPSS multi-band spectral flux, or isolated Demucs drums.wav when available locally):

  1. Multi-Candidate Audio Tournament (`run_hybrid_candidate_tournament`):
     Evaluates multiple free tab candidates (and redundant-repeat structural variants)
     against the real audio waveform in ~1-2 seconds (reusing a single precomputed STFT/HPSS
     extraction) and automatically selects the winner by:
       - True post-warp multi-band Pearson audio correlation (`mean_pearson_corr`)
       - Honest band-specific onset match percentage (`match_score_pct`)
       - Symmetric duration match (penalizing BOTH truncated AND overlong tabs)
       - Drum kit orchestration richness (Kick, Snare, Hi-Hat/Ride, Crash, Toms)

  2. Hybrid Note Validation & Refinement (`validate_and_enhance_with_audio`):
     - Confirms every score note against real band-specific percussive peaks (`audio_confirmed`)
     - Conservatively micro-snaps confirmed notes (±25 ms) and updates `measure_frac`
       so the scrolling canvas and engraved PAS sheet stay 100% consistent
     - Detects genuine sustained un-transcribed drum gaps (>=7.5s where score is empty
       but physical Kick + Snare + Cymbals are strongly firing) and augments them cleanly
"""

import time
import numpy as np

from process_song import ALESIS_NITRO_MAP
from warped_sync import (
    extract_multiband_percussive_onsets,
    warped_multiband_sync,
    _resolve_isolated_drums,
)
from hybrid_ensemble import _detect_band_peak_times


def precompute_audio_features(audio_path):
    """Extracts HPSS multi-band percussive onset envelopes ONCE (or uses cached Demucs drums.wav)."""
    isolated = _resolve_isolated_drums(audio_path)
    target = isolated if isolated else audio_path
    bands, fps, dur = extract_multiband_percussive_onsets(
        target, sr=22050, n_fft=1024, hop_length=256, is_isolated_drums=bool(isolated)
    )
    return (bands, fps, dur), bool(isolated)


def _kit_richness_score(notes):
    """Scores 0..100 based on how complete the drum kit orchestration is (Kick, Snare, Hat/Ride, Crash, Toms)."""
    if not notes:
        return 0.0
    pads = {n.get("pad_code", "") for n in notes}
    has_kick = "KICK" in pads
    has_snare = any(p.startswith("SNARE") for p in pads)
    pts = 0.0
    if has_kick:
        pts += 30.0
    if has_snare:
        pts += 30.0
    if any(p.startswith("HH") or p == "RIDE" for p in pads):
        pts += 20.0
    if "CRASH" in pads:
        pts += 10.0
    if any(p.startswith("TOM") for p in pads):
        pts += 10.0
    # Auxiliary percussion-only tracks (no Kick and no Snare) cannot score as a full kit
    if not has_kick and not has_snare:
        pts = min(pts, 18.0)
    if len(notes) < 80:
        pts *= max(0.20, len(notes) / 80.0)
    return round(pts, 1)


def run_hybrid_candidate_tournament(parsed_candidates, audio_path, precomputed=None):
    """
    Runs a fast audio-validated tournament over `parsed_candidates` (each dict must have
    `notes`, `measures`, `bpm`, `title`, `source_label`, `file_path`, optional `candidate_meta`).
    Returns: (winning_candidate, winning_sync_res, tournament_summary, precomputed_audio)
    """
    t0 = time.time()
    if precomputed is None:
        precomputed_audio, is_demucs = precompute_audio_features(audio_path)
    else:
        precomputed_audio = precomputed
        is_demucs = False

    _, _, audio_dur = precomputed_audio
    evaluated = []

    # Pre-filter & prioritize full-length drum charts over short/stub fragments so early-stop
    # finds the A+ winner in 2-3 syncs (~8-15s) instead of grinding 70-80s on a 1 vCPU GCP VM!
    scored_input = []
    for cand in parsed_candidates:
        notes = cand.get("notes") or []
        measures = cand.get("measures") or []
        if len(notes) < 25:
            continue
        raw_end = max(notes[-1]["timestamp_sec"], measures[-1]["end_sec"] if measures else 0.0)
        raw_ratio = (min(raw_end, audio_dur) / max(1.0, max(raw_end, audio_dur))) if audio_dur > 10.0 else 1.0
        scored_input.append((raw_ratio, len(notes), cand))

    full_len_count = sum(1 for r, _, _ in scored_input if r >= 0.72)
    filtered_cands = [
        c for r, _, c in scored_input
        if not (full_len_count >= 2 and r < 0.45)
    ]

    for idx, cand in enumerate(filtered_cands):
        notes = cand.get("notes") or []
        measures = cand.get("measures") or []
        if len(notes) < 25:
            continue

        raw_end = max(
            notes[-1]["timestamp_sec"],
            measures[-1]["end_sec"] if measures else 0.0,
        )

        sync_res = warped_multiband_sync(
            notes=notes,
            audio_path=audio_path,
            bpm=cand.get("bpm", 120.0),
            measures=measures,
            video_points=cand.get("video_points"),
            video_points_match_type=cand.get("video_points_match_type"),
            precomputed_audio=precomputed_audio,
        )

        w_notes = sync_res["notes"]
        match_pct = float(sync_res["match_score_pct"])
        pearson_c0 = float(sync_res.get("mean_pearson_corr", 0.0))
        # Scale multi-band Pearson correlation (+0.00..+0.33) -> 0..100
        pearson_pct = max(0.0, min(100.0, pearson_c0 * 300.0))

        # SYMMETRIC duration match: penalize BOTH truncated tabs (too short) AND bloated tabs (too long)
        if w_notes and audio_dur > 10.0:
            raw_ratio = min(raw_end, audio_dur) / max(1.0, max(raw_end, audio_dur))
            warped_span = max(0.0, w_notes[-1]["timestamp_sec"] - w_notes[0]["timestamp_sec"])
            span_cov = min(1.0, warped_span / max(1.0, audio_dur * 0.80))
            dur_match_pct = (0.60 * raw_ratio + 0.40 * span_cov) * 100.0

            # Penalize candidates whose warped ending spills noticeably past the actual audio duration
            overshoot_sec = max(0.0, w_notes[-1]["timestamp_sec"] - (audio_dur + 1.5))
            overshoot_penalty = min(18.0, overshoot_sec * 3.0)
        else:
            dur_match_pct = 0.0
            overshoot_penalty = 0.0

        richness_pct = _kit_richness_score(w_notes)

        # Mild penalty for extreme global tempo mismatch (>5%) when a native-BPM tab is available
        tempo_dev_pct = abs(float(sync_res.get("tempo_scale_pct", 0.0)))
        tempo_penalty = max(0.0, (tempo_dev_pct - 4.0) * 1.5)

        # Sparsity penalty: prevent auxiliary/stub percussion tracks (e.g. 28 hits over 2:40)
        # from beating a complete drum kit chart!
        notes_per_min = len(w_notes) / max(0.5, audio_dur / 60.0) if audio_dur > 10.0 else 120.0
        sparsity_penalty = max(0.0, (55.0 - notes_per_min) * 0.6) if notes_per_min < 55.0 else 0.0

        hybrid_quality = round(
            0.35 * pearson_pct
            + 0.30 * match_pct
            + 0.20 * dur_match_pct
            + 0.15 * richness_pct
            - overshoot_penalty
            - tempo_penalty
            - sparsity_penalty,
            2,
        )

        evaluated.append({
            "cand": cand,
            "sync_res": sync_res,
            "hybrid_quality": hybrid_quality,
            "match_pct": match_pct,
            "pearson_c0": pearson_c0,
            "coverage_pct": round(dur_match_pct, 1),
            "richness_pct": round(richness_pct, 1),
        })
        print(
            f"  [Tournament #{idx+1}/{len(filtered_cands)}] {cand.get('source_label')} -> "
            f"quality={hybrid_quality:.1f} (pearson={pearson_c0:+.3f}, match={match_pct:.1f}%, "
            f"dur={dur_match_pct:.0f}%, kit={richness_pct:.0f}%, notes={len(w_notes)})"
        )

        # Smart Early-Stop: once we evaluated >= 2 candidates and already locked an A+ studio-grade chart,
        # skip remaining mirror candidates to save 40-60s of 1-vCPU load on GCP!
        if (
            len(evaluated) >= 2
            and hybrid_quality >= 93.0
            and pearson_c0 >= 0.30
            and dur_match_pct >= 92.0
            and richness_pct >= 90.0
            and idx + 1 < len(filtered_cands)
        ):
            print(f"  [✓] Early-stop triggered: A+ winner already found (skipped {len(filtered_cands) - idx - 1} remaining candidate(s)).")
            break

    if not evaluated:
        return None, None, [], precomputed_audio

    evaluated.sort(key=lambda x: -x["hybrid_quality"])
    winner = evaluated[0]

    summary = [
        {
            "source_label": e["cand"].get("source_label"),
            "title": e["cand"].get("title"),
            "hybrid_quality": e["hybrid_quality"],
            "match_pct": e["match_pct"],
            "pearson_c0": e["pearson_c0"],
            "coverage_pct": e["coverage_pct"],
            "notes_count": len(e["sync_res"]["notes"]),
            "winner": (e is winner),
        }
        for e in evaluated
    ]

    print(
        f"[✓] Hybrid Tournament WINNER in {time.time()-t0:.2f}s: "
        f"'{winner['cand'].get('source_label')}' (quality={winner['hybrid_quality']:.1f}, "
        f"pearson={winner['pearson_c0']:+.3f}, audio_match={winner['match_pct']:.1f}%, demucs_stem={is_demucs})"
    )
    return winner["cand"], winner["sync_res"], summary, precomputed_audio


def _assign_measure_coords(note, measures):
    """Assigns or refreshes (measure_index, measure_frac) so traditional PAS sheet matches canvas 100%."""
    if not measures:
        return
    t = float(note["timestamp_sec"])
    m_idx = note.get("measure_index")
    if m_idx is not None and 0 <= m_idx < len(measures):
        m = measures[m_idx]
        if m["start_sec"] - 0.05 <= t <= m["end_sec"] + 0.05:
            m_dur = max(0.05, m["end_sec"] - m["start_sec"])
            note["measure_frac"] = round(max(0.0, min(0.9999, (t - m["start_sec"]) / m_dur)), 5)
            return
    # Binary/linear lookup for gap-filled notes
    for i, m in enumerate(measures):
        if m["start_sec"] <= t < m["end_sec"]:
            m_dur = max(0.05, m["end_sec"] - m["start_sec"])
            note["measure_index"] = i
            note["measure_frac"] = round(max(0.0, min(0.9999, (t - m["start_sec"]) / m_dur)), 5)
            return


def validate_and_enhance_with_audio(
    notes,
    measures,
    audio_path,
    precomputed_audio=None,
    snap_window_sec=0.025,
    confirm_window_sec=0.045,
    enable_gap_fill=True,
):
    """
    Validates every note in the warped score against physical HPSS multi-band audio transients,
    applies conservative ±25ms micro-snapping on confirmed hits (keeping `measure_frac` synced),
    and fills genuine sustained missing-drum gaps (>=7.5s where score has 0 notes while physical
    Kick + Snare + Cymbals are unmistakably firing).

    Returns: (enhanced_notes, stats_dict)
    """
    if not notes:
        return notes, {
            "confirmed_count": 0,
            "confirmed_pct": 0.0,
            "snapped_count": 0,
            "hybrid_added_notes": 0,
            "gaps_filled": 0,
        }

    if precomputed_audio is None:
        precomputed_audio, _ = precompute_audio_features(audio_path)

    bands, fps, audio_dur = precomputed_audio

    times_low = _detect_band_peak_times(bands["low"], fps, min_height=0.28, min_sep_sec=0.07)
    times_mid = _detect_band_peak_times(bands["mid"], fps, min_height=0.25, min_sep_sec=0.05)
    times_high = _detect_band_peak_times(bands["high"], fps, min_height=0.22, min_sep_sec=0.045)
    all_times = (
        np.sort(np.concatenate([times_low, times_mid, times_high]))
        if (len(times_low) + len(times_mid) + len(times_high))
        else np.array([])
    )

    def _nearest(target_t, arr, max_win):
        if len(arr) == 0:
            return None, 999.0
        pos = int(np.searchsorted(arr, target_t))
        best_t = None
        best_d = max_win + 1.0
        for ci in (pos - 1, pos):
            if 0 <= ci < len(arr):
                d = abs(float(arr[ci]) - target_t)
                if d <= max_win and d < best_d:
                    best_d = d
                    best_t = float(arr[ci])
        return best_t, best_d

    confirmed_count = 0
    snapped_count = 0

    for note in notes:
        orig_t = float(note["timestamp_sec"])
        pad_code = note.get("pad_code", "")
        midi_note = note.get("midi_note", 38)

        if pad_code == "KICK" or midi_note in (35, 36):
            band_arr = times_low
        elif pad_code.startswith("SNARE") or pad_code.startswith("TOM"):
            band_arr = times_mid
        else:
            band_arr = times_high

        matched_t, dist = _nearest(orig_t, band_arr, confirm_window_sec)
        if matched_t is None:
            matched_t, dist = _nearest(orig_t, all_times, confirm_window_sec * 0.7)

        is_confirmed = matched_t is not None
        note["audio_confirmed"] = is_confirmed
        note["hybrid_inferred"] = False

        if is_confirmed:
            confirmed_count += 1
            if not note.get("grace") and snap_window_sec > 0 and dist <= snap_window_sec:
                refined = 0.70 * matched_t + 0.30 * orig_t
                note["timestamp_sec"] = round(refined, 4)
                note["timestamp_ms"] = round(refined * 1000.0, 2)
                _assign_measure_coords(note, measures)
                snapped_count += 1

    # Conservative Smart Gap-Fill: ONLY fill genuine sustained un-transcribed drum sections
    # (>=7.5s internal gap or >=8.0s missing outro) where all 3 drum bands fire strongly!
    added_notes = []
    gaps_filled = 0

    if enable_gap_fill and len(notes) >= 20 and audio_dur > 20.0:
        notes.sort(key=lambda x: x["timestamp_sec"])
        candidate_gaps = []
        for i in range(len(notes) - 1):
            t_a = notes[i]["timestamp_sec"]
            t_b = notes[i + 1]["timestamp_sec"]
            if (t_b - t_a) >= 7.5:
                candidate_gaps.append((t_a + 0.5, t_b - 0.5))
        last_t = notes[-1]["timestamp_sec"]
        if (audio_dur - last_t) >= 8.0:
            candidate_gaps.append((last_t + 0.5, audio_dur - 1.2))

        gap_kicks = _detect_band_peak_times(bands["low"], fps, min_height=0.52, min_sep_sec=0.14)
        gap_snares = _detect_band_peak_times(bands["mid"], fps, min_height=0.55, min_sep_sec=0.15)
        gap_cyms = _detect_band_peak_times(bands["high"], fps, min_height=0.48, min_sep_sec=0.11)

        for g0, g1 in candidate_gaps:
            if g1 <= g0 + 4.0:
                continue
            k_in = gap_kicks[(gap_kicks >= g0) & (gap_kicks <= g1)]
            s_in = gap_snares[(gap_snares >= g0) & (gap_snares <= g1)]
            c_in = gap_cyms[(gap_cyms >= g0) & (gap_cyms <= g1)]
            span_s = g1 - g0

            if (len(k_in) / span_s >= 0.65) and (len(s_in) / span_s >= 0.45) and (len(c_in) / span_s >= 0.70):
                gaps_filled += 1
                for t_val, midi_n in (
                    [(t, 36) for t in k_in]
                    + [(t, 38) for t in s_in]
                    + [(t, 42) for t in c_in]
                ):
                    info = ALESIS_NITRO_MAP[midi_n]
                    new_n = {
                        "id": 0,
                        "timestamp_sec": round(float(t_val), 4),
                        "timestamp_ms": round(float(t_val) * 1000.0, 2),
                        "midi_note": midi_n,
                        "pad_code": info["code"],
                        "pad_name": info["name"],
                        "velocity": 92,
                        "stave_line": info["line"],
                        "color": info["color"],
                        "ghost": False,
                        "accent": False,
                        "grace": False,
                        "audio_confirmed": True,
                        "hybrid_inferred": True,
                    }
                    _assign_measure_coords(new_n, measures)
                    added_notes.append(new_n)

    if added_notes:
        notes.extend(added_notes)

    notes.sort(key=lambda x: (x["timestamp_sec"], x.get("midi_note", 0)))
    for i, n in enumerate(notes):
        n["id"] = i + 1

    orig_total = max(1, len(notes) - len(added_notes))
    raw_confirmed_pct = (confirmed_count / float(orig_total)) * 100.0
    # Weight by score-to-total ratio so a 28-note stub track augmented with 374 IA notes
    # never falsely displays "Validado 100%"!
    score_share = float(orig_total) / float(max(1, len(notes)))
    confirmed_pct = round(raw_confirmed_pct * score_share, 1)

    stats = {
        "confirmed_count": confirmed_count,
        "confirmed_pct": confirmed_pct,
        "orig_confirmed_pct": round(raw_confirmed_pct, 1),
        "snapped_count": snapped_count,
        "hybrid_added_notes": len(added_notes),
        "gaps_filled": gaps_filled,
    }
    print(
        f"[✓] Hybrid Audio Validator: {confirmed_count}/{orig_total} notes physically confirmed ({confirmed_pct}%), "
        f"micro-snapped={snapped_count}, gap-filled={len(added_notes)} notes across {gaps_filled} gap(s)."
    )
    return notes, stats
