#!/usr/bin/env python3
"""
DrumPlay - Guitar Pro (.gp3 / .gp4 / .gp5) Drum Track Parser
=============================================================
Uses PyGuitarPro to parse local/user-uploaded Guitar Pro files with:
  - Dynamic measure-by-measure tempo map across all tracks (mixTableChange)
  - Accurate GP3/GP4/GP5 repeat expansion (`repeatClose + 1` total plays)
  - Multi-bar alternate ending (volta) state tracking (`repeatAlternative` bitmask)
  - Redundant-repeat detection for community GP3 tabs where a `repeatClose=1` block
    is followed verbatim by an already-unrolled copy (e.g. Papa Roach - Last Resort)
  - Clean dynamics (explicit GP accents & ghost notes without `fff=127` clutter)
  - Full `measures[]` export with `measure_index`, `measure_frac` & PAS 5-line coordinates
"""

import os
import statistics
try:
    import guitarpro
except ImportError:
    guitarpro = None

from process_song import ALESIS_NITRO_MAP, _map_drum_note


def _measure_drum_fingerprint(measure):
    """Compact structural fingerprint of a measure's drum notes for redundant-repeat detection."""
    fp = []
    for voice in measure.voices:
        for beat in voice.beats:
            off = max(0, int(beat.start - measure.start))
            for note in beat.notes:
                if note.type and note.type.name in ("rest", "tie"):
                    continue
                val = int(note.value or 0)
                if val > 0:
                    fp.append((off, val))
    fp.sort()
    return tuple(fp)


def _find_redundant_repeat_indices(measures):
    """
    Detects `repeatClose == 1` blocks `[repeat_start .. i]` that are IMMEDIATELY followed
    by a verbatim unrolled copy `[i+1 .. i+L]` (common authoring bug in old GP3 tabs).
    Returns the set of 0-based closing measure indices `i` that look redundantly repeated.
    """
    n = len(measures)
    fps = [_measure_drum_fingerprint(m) for m in measures]
    redundant = set()
    repeat_start = 0
    for i, m in enumerate(measures):
        h = m.header
        if h.isRepeatOpen:
            repeat_start = i
        if h.repeatClose == 1 and (getattr(h, "repeatAlternative", 0) or 0) == 0:
            block_len = i - repeat_start + 1
            if 1 <= block_len <= 8 and (i + block_len) < n:
                # Ensure the following block doesn't itself open/close another repeat
                next_slice = measures[i + 1 : i + 1 + block_len]
                next_clean = all(
                    not nm.header.isRepeatOpen and nm.header.repeatClose <= 0
                    for nm in next_slice
                )
                if next_clean:
                    block_fps = fps[repeat_start : i + 1]
                    next_fps = fps[i + 1 : i + 1 + block_len]
                    # Require at least one non-empty measure and exact verbatim match
                    if any(block_fps) and block_fps == next_fps:
                        redundant.add(i)
            repeat_start = i + 1
        elif h.repeatClose > 0:
            repeat_start = i + 1
    return redundant


def _expand_gp_measures(measures, skip_close_indices=None):
    """
    Expands Guitar Pro measures into playback order with proper GP3/GP4/GP5 semantics:
      - h.repeatClose == -1 -> no repeat close
      - h.repeatClose == N (> 0) -> repeat N times (= N + 1 total plays!)
      - Multi-bar alternate endings (`repeatAlternative` bitmask persists across bars of an ending)
    """
    skip_close_indices = skip_close_indices or set()
    n_measures = len(measures)
    playback_measures = []
    repeat_start = 0
    repeat_counts = {}
    current_pass = 1
    active_alt_mask = 0
    last_repeat_max_plays = 1
    i = 0
    safety = 0

    while i < n_measures and safety < 2500:
        safety += 1
        measure = measures[i]
        h = measure.header

        if h.isRepeatOpen and i != repeat_start:
            repeat_start = i
            current_pass = 1
            active_alt_mask = 0
            last_repeat_max_plays = 1

        alt_mask = getattr(h, "repeatAlternative", 0) or 0
        if alt_mask > 0:
            active_alt_mask = alt_mask
        elif active_alt_mask > 0 and current_pass > last_repeat_max_plays:
            # Exited final alternate ending into normal measures
            active_alt_mask = 0
            current_pass = 1

        if active_alt_mask > 0:
            if not (active_alt_mask & (1 << (current_pass - 1))):
                # Skip measure belonging to a different alternate ending pass
                if h.repeatClose > 0:
                    # Leaving the skipped ending's close bar; next measure starts next ending
                    active_alt_mask = 0
                i += 1
                continue

        playback_measures.append((i, measure))

        if h.repeatClose > 0 and i not in skip_close_indices:
            total_plays = int(h.repeatClose) + 1
            last_repeat_max_plays = max(last_repeat_max_plays, total_plays)
            played = repeat_counts.get(i, 1)
            if played < total_plays:
                repeat_counts[i] = played + 1
                current_pass = played + 1
                active_alt_mask = 0
                i = repeat_start
                continue
            else:
                repeat_counts[i] = 1
                current_pass = 1
                active_alt_mask = 0
                last_repeat_max_plays = 1
                repeat_start = i + 1
        elif h.repeatClose > 0 and i in skip_close_indices:
            repeat_start = i + 1
            current_pass = 1
            active_alt_mask = 0

        i += 1

    return playback_measures


def _score_gp_percussion_track(track):
    """
    Evaluates a Guitar Pro track's drum kit completeness & density so multi-percussion
    tabs (e.g. Slipknot with Joey '#1', Clown '#6', Chris '#3', Sid '#0') ALWAYS select
    the main Drum Kit instead of stopping on the first auxiliary percussion track!
    Returns: (score, mapped_note_count, unique_pads_set)
    """
    mapped_count = 0
    pads = set()
    for measure in track.measures:
        for voice in measure.voices:
            for beat in voice.beats:
                for note in beat.notes:
                    if note.type and note.type.name in ("rest", "tie"):
                        continue
                    midi_val = int(note.value or 0)
                    if midi_val <= 0:
                        continue
                    _, pad_info = _map_drum_note(midi_val)
                    if pad_info:
                        mapped_count += 1
                        pads.add(pad_info["code"])

    if mapped_count == 0:
        return -9999.0, 0, pads

    score = 0.0
    if "KICK" in pads:
        score += 360.0
    if any(p.startswith("SNARE") for p in pads):
        score += 360.0
    if any(p.startswith("HH") or p == "RIDE" for p in pads):
        score += 240.0
    if "CRASH" in pads:
        score += 90.0
    if any(p.startswith("TOM") for p in pads):
        score += 80.0

    # Reward real full-song drum density (capped so kit completeness always leads)
    score += min(1600.0, float(mapped_count))

    tname = (track.name or "").strip().lower()
    if any(kw in tname for kw in ("drum", "kit", "bater", "joey", "#1")):
        score += 220.0
    if any(
        kw in tname
        for kw in (
            "percussion", "percu", "aux", "keg", "cowbell", "tambour",
            "shaker", "conga", "bongo", "timbal", "dj", "turntable",
            "sample", "click", "sfx", "#0", "clown", "#6", "#3",
        )
    ):
        score -= 260.0

    return round(score, 2), mapped_count, pads


def _select_gp_drum_track(song, track_idx_override=None):
    """
    Collects ALL percussion/drum tracks in a GP3/GP4/GP5 file, scores each by kit
    completeness & note density, and returns:
      (selected_track, selected_track_index, available_tracks_list)
    """
    candidates = []
    for ti, track in enumerate(song.tracks):
        tname_l = (track.name or "").lower()
        is_perc = bool(getattr(track, "isPercussionTrack", False)) or any(
            kw in tname_l for kw in ("drum", "bateria", "batería", "percu")
        )
        if not is_perc:
            continue
        sc, cnt, pads = _score_gp_percussion_track(track)
        candidates.append((sc, ti, track, cnt, pads))

    if not candidates:
        raise ValueError("No se encontró una pista de batería en este archivo Guitar Pro.")

    # Prefer tracks that actually contain mapped drum notes
    non_empty = [c for c in candidates if c[3] > 0]
    pool = non_empty if non_empty else candidates
    pool_sorted = sorted(pool, key=lambda x: (-x[0], x[1]))

    available_tracks = [
        {
            "index": ti,
            "name": f"{(tr.name or f'Percusión {ti+1}').strip()} ({cnt} notas)",
            "raw_name": (tr.name or f"Percusión {ti+1}").strip(),
            "note_count": cnt,
        }
        for (_, ti, tr, cnt, _) in pool_sorted
    ]

    chosen = None
    if track_idx_override is not None:
        for item in pool_sorted:
            if item[1] == int(track_idx_override):
                chosen = item
                break
    if chosen is None:
        chosen = pool_sorted[0]

    sc, sel_idx, drum_track, cnt, pads = chosen
    if len(candidates) > 1:
        summary_str = ", ".join(
            f"#{c[1]} '{(c[2].name or '').strip()}'={c[3]}n" for c in candidates
        )
        print(
            f"[✓] GP multi-percussion selector: chose Track #{sel_idx} "
            f"'{(drum_track.name or '').strip()}' ({cnt} raw notes, {len(pads)} pads, score={sc}) "
            f"from [{summary_str}]"
        )
    return drum_track, sel_idx, available_tracks


def _extract_song_drum_data(song, gp_path, skip_close_indices=None, drum_track=None):
    """Internal helper extracting (notes, initial_bpm, measures_meta, title, artist) from a parsed GP song."""
    bpm = float(song.tempo or 120.0)
    title = (song.title or "").strip() or os.path.splitext(os.path.basename(gp_path))[0]
    artist = (song.artist or "").strip()

    if drum_track is None:
        drum_track, _, _ = _select_gp_drum_track(song)

    measures = drum_track.measures
    n_measures = len(measures)

    # 1. Resolve measure tempos dynamically across all tracks (header tempo + mixTableChange)
    measure_tempos = {}
    current_tempo = bpm
    for m_idx in range(n_measures):
        measure = measures[m_idx]
        found_tempo = False
        if hasattr(measure, "tempo") and getattr(measure, "tempo", None):
            t_obj = getattr(measure, "tempo")
            current_tempo = float(t_obj.value if hasattr(t_obj, "value") else t_obj)
            found_tempo = True
        elif hasattr(measure.header, "tempo") and getattr(measure.header, "tempo", None):
            t_obj = getattr(measure.header, "tempo")
            current_tempo = float(t_obj.value if hasattr(t_obj, "value") else t_obj)
            found_tempo = True

        # Always check mixTableChange across all tracks too (GP3/GP4/GP5 store tempo changes here!)
        if not found_tempo:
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

    # 2. Expand playback order (repeats + multi-bar alternate endings)
    playback_measures = _expand_gp_measures(measures, skip_close_indices=skip_close_indices)

    # Measure median velocity so rock tabs written uniformly at fff (127) don't mark every hit as '>' accent
    raw_vels = []
    for _, measure in playback_measures:
        for voice in measure.voices:
            for beat in voice.beats:
                for note in beat.notes:
                    if note.type and note.type.name in ("rest", "tie"):
                        continue
                    v = int(note.velocity) if hasattr(note, "velocity") and note.velocity else 95
                    raw_vels.append(v)
    median_vel = statistics.median(raw_vels) if raw_vels else 95

    # 3. Build warped-ready `measures_meta` and extract notes
    measures_meta = []
    notes = []
    seen_notes = set()
    accumulated_time_sec = 0.0

    for p_idx, (src_idx, measure) in enumerate(playback_measures):
        m_tempo = measure_tempos.get(measure.number, bpm)
        num = int(measure.timeSignature.numerator)
        den = int(measure.timeSignature.denominator.value)
        m_dur = max(0.05, (num * 240.0) / (den * max(20.0, m_tempo)))
        m_start = accumulated_time_sec
        m_end = m_start + m_dur
        marker_text = (
            measure.header.marker.title.strip()
            if (measure.header and measure.header.marker and measure.header.marker.title)
            else ""
        )

        measures_meta.append({
            "index": p_idx,
            "source_index": src_idx,
            "start_sec": round(m_start, 4),
            "end_sec": round(m_end, 4),
            "bpm": round(m_tempo, 2),
            "signature": [num, den],
            "marker": marker_text,
        })

        for voice in measure.voices:
            for beat in voice.beats:
                for note in beat.notes:
                    if note.type and note.type.name in ("rest", "tie"):
                        continue
                    midi_val = int(note.value or 0)
                    if midi_val <= 0:
                        continue
                    mapped_note, pad_info = _map_drum_note(midi_val)
                    if not pad_info:
                        continue

                    start_tick = beat.start
                    note_key = (p_idx, start_tick, mapped_note)
                    if note_key in seen_notes:
                        continue
                    seen_notes.add(note_key)

                    beat_offset_ticks = max(0, start_tick - measure.start)
                    beat_offset_sec = (beat_offset_ticks / 960.0) * (60.0 / max(20.0, m_tempo))
                    timestamp_sec = m_start + beat_offset_sec
                    m_frac = max(0.0, min(0.9999, beat_offset_sec / m_dur))

                    vel = int(note.velocity) if hasattr(note, "velocity") and note.velocity else 95
                    explicit_ghost = bool(note.effect and getattr(note.effect, "ghostNote", False))
                    explicit_accent = bool(
                        note.effect
                        and (
                            getattr(note.effect, "accentuatedNote", False)
                            or getattr(note.effect, "heavyAccentuatedNote", False)
                        )
                    )
                    is_ghost = explicit_ghost or (vel < 48 and median_vel >= 64)
                    is_accent = explicit_accent or (vel >= 122 and median_vel <= 105)
                    is_grace = bool(note.effect and getattr(note.effect, "grace", None))

                    notes.append({
                        "id": len(notes) + 1,
                        "timestamp_sec": round(timestamp_sec, 4),
                        "timestamp_ms": round(timestamp_sec * 1000.0, 2),
                        "midi_note": mapped_note,
                        "pad_code": pad_info["code"],
                        "pad_name": pad_info["name"],
                        "velocity": vel,
                        "stave_line": pad_info["line"],
                        "color": pad_info["color"],
                        "measure_index": p_idx,
                        "measure_frac": round(m_frac, 5),
                        "ghost": is_ghost,
                        "accent": is_accent,
                        "grace": is_grace,
                    })

        accumulated_time_sec = m_end

    notes.sort(key=lambda x: (x["timestamp_sec"], x["midi_note"]))
    for idx, n in enumerate(notes):
        n["id"] = idx + 1

    return notes, bpm, measures_meta, title, artist


def parse_guitarpro_file_with_measures(gp_path, auto_dedup_redundant_repeats=True, track_idx_override=None):
    """
    Parses a Guitar Pro (.gp3/.gp4/.gp5) file using pyguitarpro.
    Returns: (notes, initial_bpm, measures_meta, title, artist)
    """
    if guitarpro is None:
        raise RuntimeError("PyGuitarPro no está instalado en este servidor.")

    song = guitarpro.parse(gp_path)
    bpm = float(song.tempo or 120.0)
    title = (song.title or "").strip() or os.path.splitext(os.path.basename(gp_path))[0]
    artist = (song.artist or "").strip()
    print(f"[*] Parsing GP tab. Artist: '{artist}', Title: '{title}', BPM: {bpm}")

    drum_track, _, _ = _select_gp_drum_track(song, track_idx_override=track_idx_override)

    redundant = _find_redundant_repeat_indices(drum_track.measures) if auto_dedup_redundant_repeats else set()
    if redundant:
        print(f"[*] Detected redundant GP repeat block(s) followed by verbatim unrolled copy at bar(s): {[i+1 for i in sorted(redundant)]}")

    notes, bpm, measures_meta, title, artist = _extract_song_drum_data(
        song, gp_path, skip_close_indices=redundant, drum_track=drum_track
    )
    print(f"[✓] Extracted {len(notes)} drum notes across {len(measures_meta)} measures from GP file.")
    return notes, bpm, measures_meta, title, artist


def parse_guitarpro_variants_detailed(gp_path, track_idx_override=None):
    """
    Parses a GP3/GP4/GP5 file, selecting the best main drum kit track (or `track_idx_override`)
    and returning both repeat variants and multi-percussion track metadata (`available_tracks`,
    `selected_track_index`) so the UI track switcher works for local/free GP tabs too.
    Returns: (variants_list, available_tracks, selected_track_index)
    where each item in variants_list is: (variant_tag, notes, bpm, measures_meta, title, artist)
    """
    if guitarpro is None:
        raise RuntimeError("PyGuitarPro no está instalado en este servidor.")

    song = guitarpro.parse(gp_path)
    drum_track, sel_idx, available_tracks = _select_gp_drum_track(song, track_idx_override=track_idx_override)

    redundant = _find_redundant_repeat_indices(drum_track.measures)
    variants = []
    if redundant:
        v_dedup = _extract_song_drum_data(song, gp_path, skip_close_indices=redundant, drum_track=drum_track)
        variants.append(("dedup_repeat", *v_dedup))
        v_std = _extract_song_drum_data(song, gp_path, skip_close_indices=set(), drum_track=drum_track)
        if len(v_std[2]) != len(v_dedup[2]):
            variants.append(("std_repeat", *v_std))
    else:
        v_std = _extract_song_drum_data(song, gp_path, skip_close_indices=set(), drum_track=drum_track)
        variants.append(("std", *v_std))
    return variants, available_tracks, sel_idx


def parse_guitarpro_variants(gp_path, track_idx_override=None):
    """
    Backward-compatible wrapper returning 1 (or 2 when redundant GP3 repeats are detected)
    structural variants: [(variant_tag, notes, bpm, measures_meta, title, artist), ...]
    """
    variants, _, _ = parse_guitarpro_variants_detailed(gp_path, track_idx_override=track_idx_override)
    return variants


def parse_guitarpro_file(gp_path):
    """Backward-compatible wrapper returning (notes, bpm)."""
    try:
        notes, bpm, _, _, _ = parse_guitarpro_file_with_measures(gp_path)
        return notes, bpm
    except Exception as e:
        print(f"[!] PyGuitarPro failed to parse {gp_path}: {e}")
        return None, 120.0
