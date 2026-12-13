#!/usr/bin/env python3
"""
DrumPlay - Multi-Track MIDI Drum Parser & Alesis Nitro Mesh PAS Mapping
========================================================================
Accurately parses Type 0 and Type 1 multi-track `.mid`/`.midi` files:
  - Builds a global tick-to-seconds tempo & time-signature timeline across all tracks
  - Filters strictly for GM percussion Channel 9 (MIDI Ch 10) when present (avoiding guitar/bass bleed)
  - Exports exact `measures[]`, `measure_index`, `measure_frac`, dynamics, and PAS 5-line stave coordinates
"""

import os
import sys
import subprocess

# Alesis Nitro Mesh Standard General MIDI Note Mapping (PAS 5-Line Stave: 0.0=top line .. 4.0=bottom line)
ALESIS_NITRO_MAP = {
    36: {"name": "Kick", "line": 3.5, "color": "#10B981", "code": "KICK"},              # Bottom space (1st space)
    35: {"name": "Kick 2", "line": 3.5, "color": "#10B981", "code": "KICK"},            # Bottom space
    38: {"name": "Snare Head", "line": 1.5, "color": "#EF4444", "code": "SNARE"},       # 3rd space (PAS standard)
    40: {"name": "Snare Rim", "line": 1.5, "color": "#F87171", "code": "SNARE_RIM"},    # 3rd space
    37: {"name": "Side Stick", "line": 1.5, "color": "#FB7185", "code": "SNARE_XSTICK"},# 3rd space
    42: {"name": "Hi-Hat Closed", "line": -0.5, "color": "#3B82F6", "code": "HH_CLOSED"}, # Above top line
    46: {"name": "Hi-Hat Open", "line": -0.5, "color": "#60A5FA", "code": "HH_OPEN"},     # Above top line
    23: {"name": "Hi-Hat Half-Open", "line": -0.5, "color": "#60A5FA", "code": "HH_OPEN"},
    21: {"name": "Hi-Hat Splash", "line": 4.5, "color": "#2563EB", "code": "HH_PEDAL"},
    44: {"name": "Hi-Hat Pedal", "line": 4.5, "color": "#2563EB", "code": "HH_PEDAL"},    # Below bottom line
    48: {"name": "Tom 1 (High)", "line": 0.5, "color": "#F59E0B", "code": "TOM1"},        # 4th space
    50: {"name": "Tom 1 Rim", "line": 0.5, "color": "#F59E0B", "code": "TOM1"},
    45: {"name": "Tom 2 (Mid)", "line": 1.0, "color": "#EAB308", "code": "TOM2"},         # 4th line
    47: {"name": "Tom 2 Rim", "line": 1.0, "color": "#EAB308", "code": "TOM2"},
    43: {"name": "Tom 3 (Low/Floor)", "line": 2.5, "color": "#A855F7", "code": "TOM3"},   # 2nd space
    41: {"name": "Tom 3 Rim", "line": 2.5, "color": "#A855F7", "code": "TOM3"},
    49: {"name": "Crash Cymbal", "line": -1.0, "color": "#06B6D4", "code": "CRASH"},      # Ledger line above staff
    57: {"name": "Crash Cymbal 2", "line": -1.0, "color": "#06B6D4", "code": "CRASH"},
    52: {"name": "China Cymbal", "line": -1.25, "color": "#06B6D4", "code": "CRASH"},
    55: {"name": "Splash Cymbal", "line": -0.75, "color": "#06B6D4", "code": "CRASH"},
    51: {"name": "Ride Cymbal", "line": 0.0, "color": "#EC4899", "code": "RIDE"},         # Top line (5th line)
    53: {"name": "Ride Bell", "line": 0.0, "color": "#EC4899", "code": "RIDE"},
    59: {"name": "Ride Cymbal Edge", "line": 0.0, "color": "#EC4899", "code": "RIDE"},
}


def _map_drum_note(note_num):
    pad_info = ALESIS_NITRO_MAP.get(note_num)
    if pad_info:
        return note_num, pad_info
    if note_num in (35, 36):
        return 36, ALESIS_NITRO_MAP[36]
    if note_num == 37:
        return 37, ALESIS_NITRO_MAP[37]
    if note_num in (38, 39, 40):
        return 38, ALESIS_NITRO_MAP[38]
    if note_num in (42, 44, 46):
        return note_num, ALESIS_NITRO_MAP[note_num]
    if note_num in (48, 50):
        return 48, ALESIS_NITRO_MAP[48]
    if note_num in (45, 47):
        return 45, ALESIS_NITRO_MAP[45]
    if note_num in (41, 43):
        return 43, ALESIS_NITRO_MAP[43]
    if note_num in (49, 52, 55, 57):
        return 49, ALESIS_NITRO_MAP[49]
    if note_num in (51, 53, 59):
        return 51, ALESIS_NITRO_MAP[51]
    return note_num, None


def parse_midi_file_with_measures(midi_path, bpm_default=120.0):
    """
    Parses a Type 0 or Type 1 MIDI file using merged global tempo & time-signature timelines.
    Returns: (notes, initial_bpm, measures_meta)
    """
    notes = []
    measures_meta = []
    initial_bpm = float(bpm_default)

    try:
        import mido

        mid = mido.MidiFile(midi_path)
        tpb = max(1, int(mid.ticks_per_beat))

        # Check whether the MIDI has explicit Channel 9 (GM Drums) notes
        has_ch9 = any(
            msg.type == "note_on" and msg.velocity > 0 and getattr(msg, "channel", None) == 9
            for track in mid.tracks
            for msg in track
        )

        # Merge all tracks chronologically so tempo & time-signature meta-events apply to ALL tracks!
        merged = mido.merge_tracks(mid.tracks)

        tempo_us = mido.bpm2tempo(initial_bpm)
        saw_first_tempo = False
        cur_sig = [4, 4]
        abs_tick = 0
        abs_sec = 0.0

        # Track tempo & signature changes by tick for exact measure construction
        tempo_events = [(0, tempo_us)]
        sig_events = [(0, [4, 4])]
        raw_hits = []

        for msg in merged:
            if msg.time > 0:
                abs_sec += mido.tick2second(msg.time, tpb, tempo_us)
                abs_tick += msg.time

            if msg.type == "set_tempo":
                tempo_us = msg.tempo
                if not saw_first_tempo:
                    initial_bpm = round(float(mido.tempo2bpm(tempo_us)), 2)
                    saw_first_tempo = True
                tempo_events.append((abs_tick, tempo_us))
            elif msg.type == "time_signature":
                cur_sig = [int(msg.numerator), int(msg.denominator)]
                sig_events.append((abs_tick, list(cur_sig)))
            elif msg.type == "note_on" and msg.velocity > 0:
                if has_ch9 and getattr(msg, "channel", None) != 9:
                    continue
                mapped_note, pad_info = _map_drum_note(msg.note)
                if pad_info:
                    raw_hits.append((abs_tick, abs_sec, mapped_note, int(msg.velocity), pad_info))

        max_tick = max([abs_tick] + [h[0] for h in raw_hits] + [tpb * 4])

        # Helper to convert any tick -> seconds using global tempo_events
        def tick_to_sec(target_tick):
            sec = 0.0
            prev_t = 0
            cur_tempo = tempo_events[0][1]
            for ev_tick, ev_tempo in tempo_events:
                if ev_tick >= target_tick:
                    break
                if ev_tick > prev_t:
                    sec += mido.tick2second(ev_tick - prev_t, tpb, cur_tempo)
                    prev_t = ev_tick
                cur_tempo = ev_tempo
            if target_tick > prev_t:
                sec += mido.tick2second(target_tick - prev_t, tpb, cur_tempo)
            return sec, float(mido.tempo2bpm(cur_tempo))

        def sig_at_tick(t):
            s = [4, 4]
            for ev_t, ev_s in sig_events:
                if ev_t <= t:
                    s = ev_s
                else:
                    break
            return s

        # Build measure boundaries in ticks & seconds
        m_tick = 0
        m_idx = 0
        measure_tick_bounds = []
        while m_tick <= max_tick and m_idx < 2000:
            sig = sig_at_tick(m_tick)
            ticks_per_measure = max(1, int(round(tpb * 4.0 * (sig[0] / float(sig[1])))))
            next_tick = m_tick + ticks_per_measure
            s_sec, m_bpm = tick_to_sec(m_tick)
            e_sec, _ = tick_to_sec(next_tick)
            measures_meta.append({
                "index": m_idx,
                "source_index": m_idx,
                "start_sec": round(s_sec, 4),
                "end_sec": round(max(s_sec + 0.05, e_sec), 4),
                "bpm": round(m_bpm, 2),
                "signature": list(sig),
                "marker": "Intro" if m_idx == 0 else "",
            })
            measure_tick_bounds.append((m_tick, next_tick))
            m_tick = next_tick
            m_idx += 1

        # Assign each drum hit to its measure with exact measure_frac
        seen_keys = set()
        m_ptr = 0
        n_m = len(measures_meta)
        for h_tick, h_sec, mapped_note, vel, pad_info in raw_hits:
            while m_ptr + 1 < n_m and h_tick >= measure_tick_bounds[m_ptr][1]:
                m_ptr += 1
            m_obj = measures_meta[m_ptr] if n_m else None
            m_dur = max(0.05, m_obj["end_sec"] - m_obj["start_sec"]) if m_obj else 2.0
            m_frac = max(0.0, min(0.9999, (h_sec - m_obj["start_sec"]) / m_dur)) if m_obj else 0.0

            dedup_key = (round(h_sec, 3), mapped_note)
            if dedup_key in seen_keys:
                continue
            seen_keys.add(dedup_key)

            notes.append({
                "id": len(notes) + 1,
                "timestamp_ms": round(h_sec * 1000.0, 2),
                "timestamp_sec": round(h_sec, 4),
                "midi_note": mapped_note,
                "pad_code": pad_info["code"],
                "pad_name": pad_info["name"],
                "velocity": vel,
                "stave_line": pad_info["line"],
                "color": pad_info["color"],
                "measure_index": m_ptr,
                "measure_frac": round(m_frac, 5),
                "ghost": vel < 48,
                "accent": vel >= 116,
                "grace": False,
            })

        notes.sort(key=lambda x: (x["timestamp_sec"], x["midi_note"]))
        for i, n in enumerate(notes):
            n["id"] = i + 1

        print(f"[✓] Parsed MIDI '{os.path.basename(midi_path)}': {len(notes)} drum notes, {len(measures_meta)} measures, {initial_bpm} BPM (ch9_only={has_ch9})")
    except Exception as e:
        print(f"[!] Warning: Could not parse MIDI '{midi_path}' ({e}).")

    return notes, initial_bpm, measures_meta


def parse_midi_file(midi_path, bpm_default=120):
    """Backward-compatible wrapper returning (notes, bpm)."""
    notes, bpm, _ = parse_midi_file_with_measures(midi_path, bpm_default=bpm_default)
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
    except Exception:
        return None
