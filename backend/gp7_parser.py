#!/usr/bin/env python3
"""
DrumPlay - Native Guitar Pro 7 / 8 (.gp) Drum Track Parser
===========================================================
Parses modern `.gp` files (ZIP archives containing `Content/score.gpif` XML)
exported by Guitar Pro 7, Guitar Pro 8, TuxGuitar, and Songsterr — using only
Python's standard library (`zipfile` + `xml.etree.ElementTree`, zero heavy deps).

Features:
  - Identifies drum tracks via InstrumentSet type, GM channel 9, or track name
  - Resolves drum pitches from `<Property name="Midi">` OR `<Element>/<Variation>`
    articulation tables (`<OutputMidiNumber>`) with standard GP7/GP8 drum fallback map
  - Handles repeats (`<Repeat start/end/count>`), alternate endings (`<AlternateEndings>`),
    dynamic tempo automations (including compound tempo bases & linear ramps),
    tuplets, augmentation dots, grace notes (flams), ghost notes, accents, and section markers
  - Exports warped-ready `measures[]`, `measure_index`, `measure_frac`, and PAS 5-line coordinates
"""

import os
import math
import zipfile
import xml.etree.ElementTree as ET

from process_song import _map_drum_note


NOTE_VALUE_WHOLES = {
    "whole": 1.0,
    "half": 0.5,
    "quarter": 0.25,
    "eighth": 0.125,
    "16th": 0.0625,
    "32nd": 0.03125,
    "64th": 0.015625,
    "128th": 0.0078125,
}

# Standard GP7/GP8 GPIF `<Tempo>` `<Value>` second token -> beat duration in whole notes
# GP7/GP8 GPIF tempo bases: 1=eighth, 2=quarter, 3=dotted-quarter, 4=half, 5=dotted-half
GPIF_TEMPO_BASE_WHOLES = {
    1: 0.125,  # eighth
    2: 0.25,   # quarter
    3: 0.375,  # dotted quarter (6/8, 12/8)
    4: 0.5,    # half
    5: 0.75,   # dotted half
}

# Standard Guitar Pro 7/8 fallback drum element-index -> GM MIDI note mapping
GP7_FALLBACK_ELEMENT_MIDI = {
    0: 36,  # Kick Drum
    1: 38,  # Snare Drum
    2: 37,  # Side Stick / Rim
    3: 38,  # Snare alt
    4: 41,  # Low Floor Tom
    5: 43,  # High Floor Tom
    6: 45,  # Low / Mid Tom
    7: 47,  # Mid Tom
    8: 48,  # High Tom
    9: 50,  # Very High Tom
    10: 42, # Hi-Hat (variation 1/2 -> open/pedal handled below)
    11: 51, # Ride Cymbal
    12: 55, # Splash Cymbal
    13: 52, # China Cymbal
    14: 49, # Crash 1
    15: 57, # Crash 2
    16: 53, # Ride Bell
}

GPIF_DYNAMIC_VELOCITY = {
    "ppp": 28,
    "pp": 44,
    "p": 60,
    "mp": 75,
    "mf": 90,
    "f": 106,
    "ff": 118,
    "fff": 127,
}


def _strip_ns(root):
    """Strips optional XML namespaces in-place for clean tag matching."""
    for elem in root.iter():
        if isinstance(elem.tag, str) and "}" in elem.tag:
            elem.tag = elem.tag.split("}", 1)[1]


def _text(elem, path, default=""):
    if elem is None:
        return default
    node = elem.find(path)
    if node is not None and node.text is not None:
        return node.text.strip()
    return default


def _parse_tempo_automations(root):
    """Parses MasterTrack tempo automations from GPIF XML."""
    automations = []
    for auto in root.findall("./MasterTrack/Automations/Automation"):
        atype = _text(auto, "Type").lower()
        if atype != "tempo":
            continue
        try:
            bar_idx = int(_text(auto, "Bar", "0"))
            pos = float(_text(auto, "Position", "0"))
            val_parts = _text(auto, "Value", "120 2").split()
            bpm = float(val_parts[0])
            base_code = int(val_parts[1]) if len(val_parts) > 1 else 2
            linear = _text(auto, "Linear", "false").lower() == "true"
            automations.append({
                "measure": bar_idx,
                "position": pos,
                "bpm": max(20.0, min(400.0, bpm)),
                "beat_wholes": GPIF_TEMPO_BASE_WHOLES.get(base_code, 0.25),
                "linear": linear,
            })
        except (ValueError, IndexError):
            continue

    automations.sort(key=lambda x: (x["measure"], x["position"]))
    return automations


def _build_gp7_art_map(drum_track):
    """Builds (element_type_idx, variation_idx) -> MIDI output number from a GP7 Track's InstrumentSet."""
    art_map = {}
    elements = drum_track.findall("./InstrumentSet/Elements/Element")
    for e_idx, el in enumerate(elements):
        el_type = _text(el, "Type").lower()
        art_nodes = el.findall("./Articulations/Articulation")
        for a_idx, art in enumerate(art_nodes):
            out_midi_str = _text(art, "OutputMidiNumber")
            if out_midi_str:
                try:
                    midi_val = int(out_midi_str)
                    art_map[(e_idx, a_idx)] = midi_val
                except ValueError:
                    pass
            if (e_idx, 0) not in art_map and out_midi_str:
                try:
                    art_map[(e_idx, 0)] = int(out_midi_str)
                except ValueError:
                    pass

        if (e_idx, 0) not in art_map and el_type:
            if "kick" in el_type or "bass" in el_type:
                art_map[(e_idx, 0)] = 36
            elif "snare" in el_type:
                art_map[(e_idx, 0)] = 38
            elif "hihat" in el_type or "hi-hat" in el_type:
                art_map[(e_idx, 0)] = 42
                art_map[(e_idx, 1)] = 46
                art_map[(e_idx, 2)] = 44
            elif "ride" in el_type:
                art_map[(e_idx, 0)] = 51
            elif "crash" in el_type:
                art_map[(e_idx, 0)] = 49
            elif "china" in el_type:
                art_map[(e_idx, 0)] = 52
            elif "splash" in el_type:
                art_map[(e_idx, 0)] = 55
            elif "tom" in el_type:
                if "floor" in el_type or "low" in el_type:
                    art_map[(e_idx, 0)] = 43
                elif "mid" in el_type:
                    art_map[(e_idx, 0)] = 45
                else:
                    art_map[(e_idx, 0)] = 48
    return art_map


def _count_gp7_track_drum_notes(bar_slot_idx, art_map, master_bars, bars_by_id, voices_by_id, beats_by_id, notes_by_id):
    """Counts mapped Alesis drum notes and unique pads inside a candidate GP7 percussion track."""
    mapped_count = 0
    pads = set()
    for mb in master_bars:
        bar_ids = _text(mb, "Bars").split()
        if bar_slot_idx >= len(bar_ids):
            continue
        bar_elem = bars_by_id.get(bar_ids[bar_slot_idx])
        if bar_elem is None:
            continue
        for vid in _text(bar_elem, "Voices").split():
            if vid == "-1":
                continue
            v_elem = voices_by_id.get(vid)
            if v_elem is None:
                continue
            for bid in _text(v_elem, "Beats").split():
                b_elem = beats_by_id.get(bid)
                if b_elem is None:
                    continue
                n_txt = _text(b_elem, "Notes")
                if not n_txt:
                    continue
                for nid in n_txt.split():
                    n_elem = notes_by_id.get(nid)
                    if n_elem is None:
                        continue
                    tie = n_elem.find("Tie")
                    if tie is not None and tie.attrib.get("destination", "false").lower() == "true":
                        continue
                    raw_midi = _resolve_gpif_note_midi(n_elem, art_map)
                    if raw_midi is None:
                        continue
                    _, pad_info = _map_drum_note(raw_midi)
                    if pad_info:
                        mapped_count += 1
                        pads.add(pad_info["code"])
    return mapped_count, pads


def _find_drum_track_and_stave_offset(
    root,
    master_bars,
    bars_by_id,
    voices_by_id,
    beats_by_id,
    notes_by_id,
    track_idx_override=None,
):
    """
    Identifies ALL drum/percussion tracks in `<Tracks>`, scores each by actual drum kit
    completeness & note density (never blindly picking the first auxiliary percussion track!),
    and returns: (bar_slot_idx, art_map, selected_track_index, available_tracks)
    """
    tracks = root.findall("./Tracks/Track")
    candidates = []
    stave_offset = 0

    for t_idx, track in enumerate(tracks):
        staves = track.findall("./Staves/Staff")
        n_staves = max(1, len(staves))

        t_name_raw = _text(track, "Name") or f"Percusión {t_idx + 1}"
        t_name = t_name_raw.lower()
        t_short = _text(track, "ShortName").lower()
        inst_type = _text(track, "./InstrumentSet/Type").lower()
        inst_name = _text(track, "./InstrumentSet/Name").lower()

        is_ch9 = any(
            ch_node.text and ch_node.text.strip() == "9"
            for ch_node in track.findall(".//PrimaryChannel")
        )

        is_drum = (
            "drum" in inst_type
            or "drum" in inst_name
            or "percussion" in inst_type
            or is_ch9
            or "drum" in t_name
            or "drum" in t_short
            or "bater" in t_name
            or "perc" in t_name
        )

        if is_drum:
            art_map = _build_gp7_art_map(track)
            cnt, pads = _count_gp7_track_drum_notes(
                stave_offset, art_map, master_bars, bars_by_id, voices_by_id, beats_by_id, notes_by_id
            )
            if cnt == 0:
                score = -9999.0
            else:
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
                score += min(1600.0, float(cnt))
                if "drum" in inst_type or is_ch9:
                    score += 60.0
                if any(k in t_name for k in ("kit", "drumset", "drums", "drum", "bater", "joey", "#1")):
                    score += 200.0
                if any(
                    k in t_name
                    for k in (
                        "aux", "perc", "click", "sfx", "turntable", "sample",
                        "keg", "cowbell", "tambour", "shaker", "dj", "#0", "#6", "#3", "clown",
                    )
                ):
                    score -= 240.0
            candidates.append((round(score, 2), t_idx, stave_offset, track, art_map, cnt, pads, t_name_raw))

        stave_offset += n_staves

    if not candidates:
        raise ValueError("No se encontró ninguna pista de batería en este archivo Guitar Pro (.gp).")

    non_empty = [c for c in candidates if c[5] > 0]
    pool = non_empty if non_empty else candidates
    pool_sorted = sorted(pool, key=lambda x: (-x[0], x[1]))

    available_tracks = [
        {
            "index": ti,
            "name": f"{t_name_raw.strip()} ({cnt} notas)",
            "raw_name": t_name_raw.strip(),
            "note_count": cnt,
        }
        for (_, ti, _, _, _, cnt, _, t_name_raw) in pool_sorted
    ]

    chosen = None
    if track_idx_override is not None:
        for item in pool_sorted:
            if item[1] == int(track_idx_override):
                chosen = item
                break
    if chosen is None:
        chosen = pool_sorted[0]

    sc, t_idx, bar_slot_idx, drum_track, art_map, cnt, pads, t_name_raw = chosen
    print(
        f"[✓] GP7/GP8 drum track identified: '{t_name_raw}' "
        f"(track={t_idx}, bar_slot={bar_slot_idx}, notes={cnt}, pads={len(pads)}, articulations={len(art_map)}, score={sc})"
    )
    return bar_slot_idx, art_map, t_idx, available_tracks


def _expand_gpif_master_bars(master_bars, max_expanded=2500):
    """Expands GPIF `<MasterBar>` list into true playback order resolving repeats & multi-bar alternate endings."""
    n = len(master_bars)
    expanded = []
    repeat_start = 0
    repeat_counts = {}
    current_pass = 1
    active_allowed = None
    last_repeat_max_plays = 1
    i = 0
    steps = 0

    while i < n and steps < max_expanded:
        steps += 1
        mb = master_bars[i]
        rep = mb.find("Repeat")
        is_start = rep is not None and rep.attrib.get("start", "false").lower() == "true"
        is_end = rep is not None and rep.attrib.get("end", "false").lower() == "true"
        rep_count = int(rep.attrib.get("count", "2")) if (is_end and rep is not None) else 0

        if is_start and i != repeat_start:
            repeat_start = i
            current_pass = 1
            active_allowed = None
            last_repeat_max_plays = 1

        alt_txt = _text(mb, "AlternateEndings")
        if alt_txt:
            try:
                allowed = [int(x) for x in alt_txt.split()]
            except ValueError:
                allowed = []
            active_allowed = allowed if allowed else None
        elif active_allowed is not None and current_pass > last_repeat_max_plays:
            active_allowed = None
            current_pass = 1

        if active_allowed is not None:
            if current_pass not in active_allowed:
                if is_end and rep_count >= 2:
                    active_allowed = None
                i += 1
                continue

        expanded.append((i, mb))

        if is_end and rep_count >= 2:
            last_repeat_max_plays = max(last_repeat_max_plays, rep_count)
            played = repeat_counts.get(i, 1)
            if played < rep_count:
                repeat_counts[i] = played + 1
                current_pass = played + 1
                active_allowed = None
                i = repeat_start
                continue
            else:
                repeat_counts[i] = 1
                current_pass = 1
                active_allowed = None
                last_repeat_max_plays = 1
                repeat_start = i + 1

        i += 1

    return expanded


def _resolve_gpif_note_midi(note_elem, art_map):
    """Resolves GM drum MIDI pitch from a GPIF `<Note>` element."""
    props = {}
    for prop in note_elem.findall("./Properties/Property"):
        pname = prop.attrib.get("name", "")
        if pname == "Midi":
            num = _text(prop, "Number")
            if num:
                try:
                    return int(num)
                except ValueError:
                    pass
        elif pname == "Element":
            el = _text(prop, "Element") or _text(prop, "Number")
            if el:
                try:
                    props["element"] = int(el)
                except ValueError:
                    pass
        elif pname == "Variation":
            var = _text(prop, "Variation") or _text(prop, "Number")
            if var:
                try:
                    props["variation"] = int(var)
                except ValueError:
                    pass

    if "element" in props:
        el_idx = props["element"]
        var_idx = props.get("variation", 0)
        if (el_idx, var_idx) in art_map:
            return art_map[(el_idx, var_idx)]
        if (el_idx, 0) in art_map:
            base_midi = art_map[(el_idx, 0)]
            # Common GP7 Hi-Hat variation convention: 0=closed(42), 1=half/open(46), 2=open(46)/pedal(44)
            if base_midi == 42 and var_idx == 1:
                return 46
            if base_midi == 42 and var_idx == 2:
                return 44
            return base_midi
        if el_idx in GP7_FALLBACK_ELEMENT_MIDI:
            base_midi = GP7_FALLBACK_ELEMENT_MIDI[el_idx]
            if base_midi == 42 and var_idx == 1:
                return 46
            if base_midi == 42 and var_idx == 2:
                return 44
            return base_midi

    return None


def parse_gp7_file_detailed(gp_path, track_idx_override=None):
    """
    Parses a Guitar Pro 7 / 8 `.gp` archive (ZIP + `Content/score.gpif` XML) with
    multi-percussion track scoring and returns:
      (notes, initial_bpm, measures_meta, title, artist, available_tracks, selected_track_index)
    """
    if not zipfile.is_zipfile(gp_path):
        raise ValueError(
            "Este archivo .gp no es un contenedor Guitar Pro 7/8 válido (ZIP/GPIF). "
            "Si es Guitar Pro 6 (.gpx), expórtalo como .gp, .gp5 o .mid."
        )

    with zipfile.ZipFile(gp_path, "r") as zf:
        gpif_name = None
        for name in zf.namelist():
            if name.lower().endswith("score.gpif"):
                gpif_name = name
                break
        if not gpif_name:
            raise ValueError("No se encontró 'Content/score.gpif' dentro del archivo .gp.")
        xml_bytes = zf.read(gpif_name)

    root = ET.fromstring(xml_bytes)
    _strip_ns(root)

    title = _text(root, "./Score/Title") or os.path.splitext(os.path.basename(gp_path))[0]
    artist = _text(root, "./Score/Artist")

    # Index lookup tables by ID first so track selection can count mapped drum notes!
    bars_by_id = {b.attrib["id"]: b for b in root.findall("./Bars/Bar") if "id" in b.attrib}
    voices_by_id = {v.attrib["id"]: v for v in root.findall("./Voices/Voice") if "id" in v.attrib}
    beats_by_id = {b.attrib["id"]: b for b in root.findall("./Beats/Beat") if "id" in b.attrib}
    notes_by_id = {n.attrib["id"]: n for n in root.findall("./Notes/Note") if "id" in n.attrib}
    master_bars = root.findall("./MasterBars/MasterBar")
    if not master_bars:
        raise ValueError("El archivo .gp no contiene compases (<MasterBars>).")

    bar_slot_idx, art_map, sel_track_idx, available_tracks = _find_drum_track_and_stave_offset(
        root,
        master_bars,
        bars_by_id,
        voices_by_id,
        beats_by_id,
        notes_by_id,
        track_idx_override=track_idx_override,
    )
    automations = _parse_tempo_automations(root)
    default_tempo = {
        "bpm": automations[0]["bpm"] if automations else 120.0,
        "beat_wholes": automations[0]["beat_wholes"] if automations else 0.25,
    }
    initial_bpm = default_tempo["bpm"]

    def get_tempo_at(src_m, pos):
        active = dict(default_tempo)
        for a in automations:
            if a["measure"] < src_m or (a["measure"] == src_m and a["position"] <= pos + 1e-6):
                active = {"bpm": a["bpm"], "beat_wholes": a["beat_wholes"]}
            else:
                break
        return active

    # Pre-calculate rhythm durations in whole notes
    rhythm_wholes = {}
    for r in root.findall("./Rhythms/Rhythm"):
        rid = r.attrib.get("id")
        if not rid:
            continue
        nv = _text(r, "NoteValue", "Quarter").lower()
        dur = NOTE_VALUE_WHOLES.get(nv, 0.25)
        dot_node = r.find("AugmentationDot")
        if dot_node is not None:
            dots = int(dot_node.attrib.get("count", "1"))
            if dots == 1:
                dur *= 1.5
            elif dots >= 2:
                dur *= 1.75
        tup = r.find("PrimaryTuplet")
        if tup is not None:
            try:
                num = float(tup.attrib.get("num", "1"))
                den = float(tup.attrib.get("den", "1"))
                if num > 0 and den > 0:
                    dur *= den / num
            except ValueError:
                pass
        rhythm_wholes[rid] = dur

    # Pre-resolve signatures per source MasterBar
    sig_by_src = {}
    cur_sig = [4, 4]
    for idx, mb in enumerate(master_bars):
        t_str = _text(mb, "Time")
        if "/" in t_str:
            parts = t_str.split("/", 1)
            try:
                cur_sig = [int(parts[0]), int(parts[1])]
            except ValueError:
                pass
        sig_by_src[idx] = list(cur_sig)

    playback_bars = _expand_gpif_master_bars(master_bars)

    measures_meta = []
    notes = []
    seen_notes = set()
    accumulated_time = 0.0

    for p_idx, (src_idx, mb) in enumerate(playback_bars):
        sig = sig_by_src.get(src_idx, [4, 4])
        measure_len_whole = float(sig[0]) / float(sig[1])

        start_tempo = get_tempo_at(src_idx, 0.0)
        sec_per_whole = 60.0 / (start_tempo["bpm"] * start_tempo["beat_wholes"])

        # Handle mid-measure tempo changes cleanly
        m_autos = [a for a in automations if a["measure"] == src_idx and 0.0 < a["position"] < 1.0]
        m_autos.sort(key=lambda x: x["position"])

        def offset_within_measure(pos_whole):
            pos_whole = max(0.0, min(measure_len_whole, pos_whole))
            if not m_autos:
                return pos_whole * sec_per_whole
            elapsed = 0.0
            cur_p = 0.0
            cur_spw = sec_per_whole
            for a in m_autos:
                ap_whole = a["position"] * measure_len_whole
                if pos_whole <= cur_p:
                    break
                seg = min(pos_whole, ap_whole) - cur_p
                if seg > 0:
                    elapsed += seg * cur_spw
                cur_p = ap_whole
                cur_spw = 60.0 / (a["bpm"] * a["beat_wholes"])
            if pos_whole > cur_p:
                elapsed += (pos_whole - cur_p) * cur_spw
            return elapsed

        m_dur = max(0.05, offset_within_measure(measure_len_whole))
        m_start = accumulated_time
        m_end = m_start + m_dur
        marker_text = _text(mb, "./Section/Text") or _text(mb, "./Section/Letter")

        measures_meta.append({
            "index": p_idx,
            "source_index": src_idx,
            "start_sec": round(m_start, 4),
            "end_sec": round(m_end, 4),
            "bpm": round(start_tempo["bpm"], 2),
            "signature": sig,
            "marker": marker_text,
        })

        # Locate the drum bar ID inside `<MasterBar><Bars>`
        bar_ids = _text(mb, "Bars").split()
        if bar_slot_idx < len(bar_ids):
            bar_id = bar_ids[bar_slot_idx]
            bar_elem = bars_by_id.get(bar_id)
            if bar_elem is not None:
                voice_ids = [vid for vid in _text(bar_elem, "Voices").split() if vid != "-1"]
                for vid in voice_ids:
                    v_elem = voices_by_id.get(vid)
                    if v_elem is None:
                        continue
                    beat_pos_whole = 0.0
                    for bid in _text(v_elem, "Beats").split():
                        b_elem = beats_by_id.get(bid)
                        if b_elem is None:
                            continue
                        r_node = b_elem.find("Rhythm")
                        rid = r_node.attrib.get("ref") if r_node is not None else None
                        b_dur_whole = rhythm_wholes.get(rid, 0.25)

                        grace_txt = _text(b_elem, "GraceNotes")
                        is_grace = bool(grace_txt)

                        beat_off_sec = offset_within_measure(beat_pos_whole)
                        if is_grace and grace_txt.lower() != "onbeat":
                            beat_off_sec = max(0.0, beat_off_sec - 0.025)

                        abs_t = m_start + beat_off_sec
                        m_frac = max(0.0, min(0.9999, beat_off_sec / m_dur))

                        dyn = _text(b_elem, "Dynamic").lower()
                        base_vel = GPIF_DYNAMIC_VELOCITY.get(dyn, 95)

                        note_ids_txt = _text(b_elem, "Notes")
                        if note_ids_txt:
                            for nid in note_ids_txt.split():
                                n_elem = notes_by_id.get(nid)
                                if n_elem is None:
                                    continue
                                tie = n_elem.find("Tie")
                                if tie is not None and tie.attrib.get("destination", "false").lower() == "true":
                                    continue

                                raw_midi = _resolve_gpif_note_midi(n_elem, art_map)
                                if raw_midi is None:
                                    continue

                                mapped_note, pad_info = _map_drum_note(raw_midi)
                                if not pad_info:
                                    continue

                                is_ghost = (
                                    _text(n_elem, "AntiAccent").lower() in ("normal", "true")
                                    or _text(n_elem, "GhostNote").lower() == "true"
                                )
                                is_accent = bool(_text(n_elem, "Accent"))

                                vel = base_vel
                                if is_grace:
                                    vel = min(vel, 55)
                                elif is_ghost:
                                    vel = min(vel, 45)
                                elif is_accent:
                                    vel = min(127, max(vel, 118))

                                dedup_key = (p_idx, round(abs_t, 3), mapped_note)
                                if dedup_key in seen_notes:
                                    continue
                                seen_notes.add(dedup_key)

                                notes.append({
                                    "id": len(notes) + 1,
                                    "timestamp_sec": round(abs_t, 4),
                                    "timestamp_ms": round(abs_t * 1000.0, 2),
                                    "midi_note": mapped_note,
                                    "pad_code": pad_info["code"],
                                    "pad_name": pad_info["name"],
                                    "velocity": int(vel),
                                    "stave_line": pad_info["line"],
                                    "color": pad_info["color"],
                                    "measure_index": p_idx,
                                    "measure_frac": round(m_frac, 5),
                                    "ghost": is_ghost,
                                    "accent": is_accent,
                                    "grace": is_grace,
                                })

                        if not is_grace:
                            beat_pos_whole += b_dur_whole

        accumulated_time = m_end

    notes.sort(key=lambda x: (x["timestamp_sec"], x["midi_note"]))
    for idx, n in enumerate(notes):
        n["id"] = idx + 1

    print(f"[✓] Parsed GP7/GP8 (.gp) '{os.path.basename(gp_path)}': {len(notes)} notes across {len(measures_meta)} measures ({initial_bpm} BPM)")
    return notes, initial_bpm, measures_meta, title, artist, available_tracks, sel_track_idx


def parse_gp7_file_with_measures(gp_path, track_idx_override=None):
    """Backward-compatible wrapper returning (notes, initial_bpm, measures_meta, title, artist)."""
    notes, initial_bpm, measures_meta, title, artist, _, _ = parse_gp7_file_detailed(
        gp_path, track_idx_override=track_idx_override
    )
    return notes, initial_bpm, measures_meta, title, artist
