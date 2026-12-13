#!/usr/bin/env python3
"""
DrumPlay - Official Songsterr REST API Tab Search, Parser & Video-Points Resolver
==================================================================================
Queries Songsterr's direct REST API (<1s, headless-safe), ranks candidates by drum track
availability and artist/title similarity, downloads the CDN drum track JSON, resolves
measure-by-measure YouTube sync points (`video-points`) when available, and parses
repeats/voltas, grace notes (flams), compound tempo types, dynamics (ghost/accent),
and PAS 5-line stave coordinates.
"""

import os
import re
import math
import json
import difflib
import urllib.parse
import requests

try:
    from playwright.sync_api import sync_playwright
except ImportError:
    sync_playwright = None


DEFAULT_HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
        "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/124.0.0.0 Safari/537.36"
    ),
    "Accept": "application/json, text/plain, */*",
}


class SongsterrBlockedError(RuntimeError):
    """Raised when Songsterr gates automated API calls behind a human verification challenge (HTTP 429)."""
    pass


def _check_songsterr_challenge(resp):
    """Detects Songsterr anti-bot challenge responses cleanly without attempting any bypass."""
    if resp.status_code == 429 or "challenge_required" in (resp.text or "")[:300]:
        raise SongsterrBlockedError(
            "Songsterr bloqueó las consultas automáticas del servidor con verificación humana "
            "(HTTP 429 challenge_required). Puedes adjuntar una partitura .mid / .gp3 / .gp4 / .gp5 "
            "para sincronizarla con tu audio o YouTube."
        )

# Unified PAS (Percussive Arts Society) Standard 5-Line Stave Mapping (0.0 = top line, 4.0 = bottom line)
# Harmonized with Alesis Nitro Mesh General MIDI & Drumkit SVG colors
ALESIS_NITRO_MAP = {
    36: {"code": "KICK", "name": "Kick Drum", "line": 3.5, "color": "#10B981"},            # Bottom space (1st space)
    35: {"code": "KICK", "name": "Kick Drum 2", "line": 3.5, "color": "#10B981"},          # Bottom space
    38: {"code": "SNARE", "name": "Snare Drum", "line": 1.5, "color": "#EF4444"},          # 3rd space (PAS standard)
    40: {"code": "SNARE_RIM", "name": "Snare Rim", "line": 1.5, "color": "#F87171"},       # 3rd space
    37: {"code": "SNARE_XSTICK", "name": "Side Stick", "line": 1.5, "color": "#FB7185"},   # 3rd space (X head)
    42: {"code": "HH_CLOSED", "name": "Closed Hi-Hat", "line": -0.5, "color": "#3B82F6"},  # Space above top line
    46: {"code": "HH_OPEN", "name": "Open Hi-Hat", "line": -0.5, "color": "#60A5FA"},      # Space above top line + 'o'
    23: {"code": "HH_OPEN", "name": "Half-Open Hi-Hat", "line": -0.5, "color": "#60A5FA"}, # Alesis Nitro Half-Open
    21: {"code": "HH_PEDAL", "name": "Hi-Hat Splash", "line": 4.5, "color": "#2563EB"},    # Alesis Nitro Splash
    44: {"code": "HH_PEDAL", "name": "Pedal Hi-Hat", "line": 4.5, "color": "#2563EB"},     # Space below bottom line
    48: {"code": "TOM1", "name": "High Tom", "line": 0.5, "color": "#F59E0B"},             # 4th space
    50: {"code": "TOM1", "name": "High Tom Rim", "line": 0.5, "color": "#F59E0B"},         # 4th space
    45: {"code": "TOM2", "name": "Mid Tom", "line": 1.0, "color": "#EAB308"},              # 4th line
    47: {"code": "TOM2", "name": "Mid Tom Rim", "line": 1.0, "color": "#EAB308"},          # 4th line
    43: {"code": "TOM3", "name": "Floor Tom", "line": 2.5, "color": "#A855F7"},            # 2nd space
    41: {"code": "TOM3", "name": "Floor Tom 2", "line": 2.5, "color": "#A855F7"},          # 2nd space
    49: {"code": "CRASH", "name": "Crash Cymbal", "line": -1.0, "color": "#06B6D4"},       # Ledger line above staff
    57: {"code": "CRASH", "name": "Crash Cymbal 2", "line": -1.0, "color": "#06B6D4"},     # Ledger line above staff
    52: {"code": "CRASH", "name": "China Cymbal", "line": -1.25, "color": "#06B6D4"},      # High crash
    55: {"code": "CRASH", "name": "Splash Cymbal", "line": -0.75, "color": "#06B6D4"},     # High crash
    51: {"code": "RIDE", "name": "Ride Cymbal", "line": 0.0, "color": "#EC4899"},          # Top line (5th line)
    53: {"code": "RIDE", "name": "Ride Bell", "line": 0.0, "color": "#EC4899"},            # Top line
    59: {"code": "RIDE", "name": "Ride Edge", "line": 0.0, "color": "#EC4899"},            # Top line
}

DYNAMIC_VELOCITY_MAP = {
    "ppp": 28,
    "pp": 44,
    "p": 60,
    "mp": 75,
    "mf": 90,
    "f": 106,
    "ff": 118,
    "fff": 127,
}

SONGSTERR_URL_ID_RE = re.compile(r"songsterr\.com/.+-s(\d+)(?:t(\d+))?", re.IGNORECASE)


def parse_songsterr_url_id(text):
    """If the input is a Songsterr tab URL, extract (song_id, optional track_idx)."""
    if not text:
        return None, None
    m = SONGSTERR_URL_ID_RE.search(str(text))
    if not m:
        return None, None
    song_id = int(m.group(1))
    track_idx = int(m.group(2)) if m.group(2) is not None else None
    return song_id, track_idx


def clean_song_query(filename):
    """
    Cleans audio filenames or free-text queries while preserving meaningful numbers
    (e.g. 'Blink-182', '46 & 2', '512').
    """
    name = os.path.splitext(os.path.basename(str(filename or "")))[0]
    while re.match(r"^[a-f0-9]{8,32}[_\-]", name, flags=re.IGNORECASE):
        name = re.sub(r"^[a-f0-9]{8,32}[_\-]", "", name, count=1, flags=re.IGNORECASE)
    # Strip leading track index like "01. " or "02 - " only when followed by a word
    name = re.sub(r"^\d{1,3}[\s._\-]+(?=[A-Za-z])", "", name)
    name = re.sub(r"\[.*?\]|\(.*?\)", " ", name)
    name = re.sub(
        r"(?i)\b(official|music\s*video|video|audio|lyrics?|remix|ft\.|feat\.|hd|hq|4k|320kbps|remastered|vevo|topic)\b",
        " ",
        name,
    )
    name = re.sub(r"[^a-zA-Z0-9\s'&]", " ", name)
    return " ".join(name.split())


def _normalize_text(s):
    return " ".join(re.sub(r"[^a-z0-9\s]", " ", str(s or "").lower()).split())


def _has_drum_track_in_record(record):
    tracks = record.get("tracks") or []
    for t in tracks:
        inst_id = t.get("instrumentId")
        inst = str(t.get("instrument", "")).lower()
        name = str(t.get("name", "")).lower()
        if inst_id == 1024 or "drum" in inst or "drum" in name or "percussion" in inst or "percussion" in name:
            return True
    return False


def _score_songsterr_record(record, query_norm, artist_norm="", title_norm=""):
    rec_title = _normalize_text(record.get("title", ""))
    rec_artist = _normalize_text(record.get("artist", ""))
    rec_combined = f"{rec_artist} {rec_title}".strip()

    score = 0.0

    # 1. Must strongly prefer records that actually contain a drum track
    has_drums = _has_drum_track_in_record(record)
    score += 55.0 if has_drums else -80.0

    if record.get("hasPlayer", True):
        score += 5.0

    # 2. Artist + Title textual similarity
    if artist_norm and title_norm:
        a_sim = difflib.SequenceMatcher(None, artist_norm, rec_artist).ratio()
        t_sim = difflib.SequenceMatcher(None, title_norm, rec_title).ratio()
        score += a_sim * 25.0 + t_sim * 35.0
        if artist_norm == rec_artist:
            score += 12.0
        if title_norm == rec_title:
            score += 18.0
    else:
        c_sim = difflib.SequenceMatcher(None, query_norm, rec_combined).ratio()
        t_sim = difflib.SequenceMatcher(None, query_norm, rec_title).ratio()
        score += max(c_sim, t_sim) * 45.0
        # Token overlap bonus
        q_tokens = set(query_norm.split())
        r_tokens = set(rec_combined.split())
        if q_tokens:
            score += (len(q_tokens & r_tokens) / len(q_tokens)) * 20.0

    # 3. Penalize alternate/non-studio versions unless the user explicitly asked for them
    penalty_tags = ["live", "acoustic", "unplugged", "cover", "karaoke", "8 bit", "8bit", "remix", "piano", "fingerstyle", "bass only", "guitar only"]
    for tag in penalty_tags:
        if tag in rec_title and tag not in query_norm and tag not in title_norm:
            score -= 22.0

    # 4. Popularity tie-breaker
    if record.get("isPopular"):
        score += 4.0
    views = record.get("views") or 0
    if isinstance(views, (int, float)) and views > 0:
        score += min(6.0, math.log10(views + 1))

    return score, has_drums


def search_songsterr_candidates(song_query, artist="", title="", limit=6):
    """
    Queries Songsterr REST API with fallback queries and ranks candidates by
    drum track availability, artist/title similarity, and studio-version preference.
    """
    cleaned = clean_song_query(song_query)
    artist_clean = clean_song_query(artist) if artist else ""
    title_clean = clean_song_query(title) if title else ""

    # Build deduplicated query cascade
    queries_to_try = []
    for q in [
        f"{artist_clean} {title_clean}".strip() if (artist_clean and title_clean) else "",
        cleaned,
        title_clean,
    ]:
        q = " ".join(q.split())
        if q and q.lower() not in [x.lower() for x in queries_to_try]:
            queries_to_try.append(q)

    raw_records = []
    seen_ids = set()

    for q in queries_to_try:
        try:
            encoded = urllib.parse.quote(q)
            search_url = f"https://www.songsterr.com/api/search?pattern={encoded}"
            print(f"[*] Querying Songsterr search API: {search_url}")
            resp = requests.get(search_url, headers=DEFAULT_HEADERS, timeout=15)
            _check_songsterr_challenge(resp)
            if resp.status_code != 200:
                continue
            search_data = resp.json()
            records = search_data.get("records", []) if isinstance(search_data, dict) else search_data
            if isinstance(records, list):
                for rec in records:
                    sid = rec.get("songId")
                    if sid and sid not in seen_ids:
                        seen_ids.add(sid)
                        raw_records.append(rec)
            # If we already have strong drum-track candidates from the primary query, stop early
            if any(_has_drum_track_in_record(r) for r in raw_records[:5]):
                break
        except SongsterrBlockedError:
            raise
        except Exception as e:
            print(f"[!] Songsterr search warning for '{q}': {e}")

    query_norm = _normalize_text(cleaned or f"{artist_clean} {title_clean}")
    artist_norm = _normalize_text(artist_clean)
    title_norm = _normalize_text(title_clean)

    ranked = []
    for rec in raw_records:
        sc, has_drums = _score_songsterr_record(rec, query_norm, artist_norm, title_norm)
        sid = rec.get("songId")
        rec_title = rec.get("title", "Unknown")
        rec_artist = rec.get("artist", "Unknown")
        a_slug = re.sub(r"[\s-]+", "-", re.sub(r"[^a-z0-9\s-]", "", rec_artist.lower())).strip("-")
        t_slug = re.sub(r"[\s-]+", "-", re.sub(r"[^a-z0-9\s-]", "", rec_title.lower())).strip("-")
        ranked.append({
            "song_id": sid,
            "title": rec_title,
            "artist": rec_artist,
            "has_drums": has_drums,
            "rank_score": round(sc, 2),
            "url": f"https://www.songsterr.com/a/wsa/{a_slug}-{t_slug}-drum-tab-s{sid}",
        })

    ranked.sort(key=lambda x: -x["rank_score"])
    return ranked[:limit]


def _select_best_drum_track(tracks, preferred_track_idx=None):
    """Selects the primary acoustic/electronic drum kit track and lists all drum/percussion tracks."""
    available_tracks = []
    candidates = []

    for idx, track in enumerate(tracks):
        track_name = str(track.get("name", "")).lower()
        instrument = str(track.get("instrument", "")).lower()
        inst_id = track.get("instrumentId")

        is_drum_inst = (inst_id == 1024) or ("drum" in instrument) or ("drum" in track_name)
        is_perc = ("percussion" in track_name) or ("percussion" in instrument) or ("perc" in track_name)

        if is_drum_inst or is_perc:
            available_tracks.append({
                "index": idx,
                "name": track.get("name") or track.get("instrument") or f"Track {idx}",
            })
            exclude_keywords = [
                "turntable", "scratch", "sample", "synth", "programmed",
                "loop", "aux", "click", "effect", "sfx", "claps", "shaker",
            ]
            is_auxiliary = any(kw in track_name or kw in instrument for kw in exclude_keywords)

            score = 0
            if is_drum_inst and not is_auxiliary:
                if any(k in track_name for k in ("kit", "drumset", "set", "drums")):
                    score = 5
                else:
                    score = 4
            elif is_drum_inst and is_auxiliary:
                score = 2
            elif is_perc:
                score = 1
            candidates.append((score, idx, track))

    if preferred_track_idx is not None and 0 <= preferred_track_idx < len(tracks):
        return preferred_track_idx, available_tracks

    candidates.sort(key=lambda x: (-x[0], x[1]))
    if candidates:
        best_score, drum_track_idx, target_track = candidates[0]
        print(f"[✓] Drum track identified at index {drum_track_idx} (Score {best_score}): '{target_track.get('name')}'")
        return drum_track_idx, available_tracks

    fallback_idx = max(0, len(tracks) - 1)
    print(f"[!] Warning: No explicit drum track found. Using fallback index {fallback_idx}")
    return fallback_idx, available_tracks


def _validate_video_points(points, expected_measures):
    """Validates that a Songsterr video-points array is monotonic, numeric, and matches measure count."""
    if not isinstance(points, list) or len(points) < 4:
        return None
    try:
        pts = [float(p) for p in points]
    except (TypeError, ValueError):
        return None

    # Check strictly/non-decreasing monotonicity (allow tiny ties at boundaries, reject negative/inversions)
    if pts[0] < -0.5 or pts[-1] <= pts[0] + 5.0:
        return None
    inversions = sum(1 for i in range(1, len(pts)) if pts[i] < pts[i - 1] - 0.05)
    if inversions > 2:
        return None

    # Enforce monotonic cleanup
    cleaned = [max(0.0, pts[0])]
    for p in pts[1:]:
        cleaned.append(max(cleaned[-1] + 0.01, p))

    # Measure count should be close to expected playback measures (Songsterr typically stores N or N+1 points)
    if expected_measures > 0:
        ratio = len(cleaned) / float(expected_measures)
        if not (0.80 <= ratio <= 1.25):
            return None

    return cleaned


def fetch_songsterr_video_points(song_id, revision_id, meta_videos=None, target_video_id=None, expected_measures=0):
    """
    Attempts to fetch human-verified measure-by-measure YouTube sync points (`video-points`)
    from Songsterr's REST API.
    Returns: (points_list_or_None, match_type, matched_video_id, backing_videos)
    """
    backing_videos = []
    if isinstance(meta_videos, list):
        seen_bv = set()
        for v in meta_videos:
            vid = v.get("videoId")
            feat = v.get("feature")
            if vid and feat in ("backing", "solo") and vid not in seen_bv:
                seen_bv.add(vid)
                backing_videos.append({"video_id": vid, "feature": feat})

    endpoints = [
        f"https://www.songsterr.com/api/video-points/{song_id}/{revision_id}/list",
        f"https://www.songsterr.com/api/video-points/{song_id}/list",
    ]

    vp_entries = []
    for url in endpoints:
        try:
            resp = requests.get(url, headers=DEFAULT_HEADERS, timeout=10)
            if resp.status_code == 200:
                data = resp.json()
                if isinstance(data, list) and data:
                    vp_entries = data
                    break
                elif isinstance(data, dict) and isinstance(data.get("videos"), list):
                    vp_entries = data["videos"]
                    break
        except Exception as e:
            print(f"[!] Songsterr video-points fetch skipped ({url}): {e}")

    if not vp_entries:
        return None, None, None, backing_videos[:5]

    # Classify and validate entries
    exact_match = None
    studio_match = None
    alt_match = None

    for entry in vp_entries:
        if not isinstance(entry, dict):
            continue
        vid = entry.get("videoId")
        feat = entry.get("feature")
        status = str(entry.get("status", "done")).lower()
        pts = _validate_video_points(entry.get("points"), expected_measures)
        if not pts:
            continue

        if target_video_id and vid == target_video_id:
            exact_match = (pts, "exact_video", vid)
            break
        if feat in (None, "", "studio") and status == "done" and studio_match is None:
            studio_match = (pts, "studio_prior", vid)
        elif feat == "alternative" and status == "done" and alt_match is None:
            alt_match = (pts, "alt_prior", vid)

    chosen = exact_match or studio_match or alt_match
    if chosen:
        pts, match_type, vid = chosen
        print(f"[✓] Songsterr video-points loaded ({match_type}, video={vid}, {len(pts)} measure points)")
        return pts, match_type, vid, backing_videos[:5]

    return None, None, None, backing_videos[:5]


def _whole_note_duration_sec(bpm, beat_type=4, dots=0):
    """
    Computes duration of 1 whole note (in seconds) given BPM, Songsterr tempo `type`, and `dots`.
    Examples:
      - type=4 (quarter note):       240.0 / bpm
      - type=2 (half note):          120.0 / bpm
      - type=8 (eighth note):        480.0 / bpm
      - type=6 or (4, dots=1) (dotted quarter, e.g. 6/8): 160.0 / bpm
      - type=3 or (2, dots=1) (dotted half):               80.0 / bpm
      - type=12 or (8, dots=1) (dotted eighth):           320.0 / bpm
    """
    bpm = max(20.0, min(400.0, float(bpm or 120.0)))
    type_to_wholes = {
        1: 1.0,
        2: 0.5,
        3: 0.75,    # dotted half
        4: 0.25,    # quarter
        6: 0.375,   # dotted quarter
        8: 0.125,   # eighth
        12: 0.1875, # dotted eighth
        16: 0.0625, # sixteenth
    }
    bt = int(beat_type) if beat_type else 4
    beat_in_wholes = type_to_wholes.get(bt, 1.0 / bt if bt > 0 else 0.25)
    if dots and bt not in (3, 6, 12):
        if dots == 1:
            beat_in_wholes *= 1.5
        elif dots >= 2:
            beat_in_wholes *= 1.75
    return 60.0 / (bpm * beat_in_wholes)


def _integrate_segment_sec(seg_wholes, bpm_start, bpm_end, beat_type=4, dots=0, linear=False):
    """Integrates real time (seconds) over a musical span in whole notes, supporting linear ramps."""
    if seg_wholes <= 0.0:
        return 0.0
    if not linear or abs(bpm_end - bpm_start) < 1e-3:
        return seg_wholes * _whole_note_duration_sec(bpm_start, beat_type, dots)
    # Exact logarithmic integral of 1 / (b0 + (b1 - b0)*u) over u in [0, 1]
    s0 = _whole_note_duration_sec(bpm_start, beat_type, dots)
    s1 = _whole_note_duration_sec(bpm_end, beat_type, dots)
    # Since s(u) = c / bpm(u), average s = c * ln(b1/b0) / (b1 - b0)
    c = s0 * bpm_start
    avg_sec_per_whole = c * math.log(bpm_end / bpm_start) / (bpm_end - bpm_start)
    return seg_wholes * avg_sec_per_whole


def expand_songsterr_measures(measures, max_expanded=2000):
    """
    Expands Songsterr measure list into true playback order, resolving:
      - repeatStart: bool
      - repeat: int (number of total plays, e.g. 2 = play twice)
      - alternateEnding: list[int] or int (1-based volta endings)
    Returns list of (source_measure_index, measure_dict).
    """
    n = len(measures)
    if n == 0:
        return []

    expanded = []
    repeat_start = 0
    repeat_counts = {}  # close_measure_idx -> times played so far
    current_pass = 1
    in_repeat_region = False

    i = 0
    steps = 0
    while i < n and steps < max_expanded:
        steps += 1
        m = measures[i]

        if m.get("repeatStart"):
            if i != repeat_start:
                repeat_start = i
                current_pass = 1
            in_repeat_region = True

        # Check alternate endings (voltas)
        alt = m.get("alternateEnding")
        if alt:
            allowed = alt if isinstance(alt, list) else [alt]
            try:
                allowed_ints = [int(x) for x in allowed]
            except (TypeError, ValueError):
                allowed_ints = []
            if allowed_ints and current_pass not in allowed_ints:
                i += 1
                continue

        expanded.append((i, m))

        rep = m.get("repeat")
        rep_total = 0
        if isinstance(rep, bool):
            rep_total = 2 if rep else 0
        elif isinstance(rep, (int, float)) and rep >= 2:
            rep_total = int(rep)

        if rep_total >= 2:
            played = repeat_counts.get(i, 1)
            if played < rep_total:
                repeat_counts[i] = played + 1
                current_pass = played + 1
                i = repeat_start
                continue
            else:
                repeat_counts[i] = 1
                current_pass = 1
                in_repeat_region = False
                repeat_start = i + 1

        i += 1

    return expanded


def _map_midi_to_pad(midi_note):
    """Maps General MIDI / Guitar Pro drum note number to Alesis Nitro Mesh PAS pad info."""
    if midi_note in (91, 87):
        midi_note = 38
    elif midi_note in (93,):
        midi_note = 49

    pad_info = ALESIS_NITRO_MAP.get(midi_note)
    if pad_info:
        return midi_note, pad_info

    if midi_note in (35, 36):
        return 36, ALESIS_NITRO_MAP[36]
    if midi_note in (37,):
        return 37, ALESIS_NITRO_MAP[37]
    if midi_note in (38, 39, 40):
        return 38, ALESIS_NITRO_MAP[38]
    if midi_note in (42, 44, 46):
        return midi_note, ALESIS_NITRO_MAP[midi_note]
    if midi_note in (48, 50):
        return 48, ALESIS_NITRO_MAP[48]
    if midi_note in (45, 47):
        return 45, ALESIS_NITRO_MAP[45]
    if midi_note in (41, 43):
        return 43, ALESIS_NITRO_MAP[43]
    if midi_note in (49, 52, 55, 57):
        return 49, ALESIS_NITRO_MAP[49]
    if midi_note in (51, 53, 59):
        return 51, ALESIS_NITRO_MAP[51]
    return midi_note, None


def parse_songsterr_measures(track_data, initial_bpm=120.0):
    """
    Parses a Songsterr CDN drum track JSON into:
      - notes: list of note dicts with exact timing, PAS stave_line, dynamics, measure_index & measure_frac
      - song_bpm: initial BPM
      - measures_meta: list of playback measure dicts {index, source_index, start_sec, end_sec, bpm, signature, marker}
    Fixes repeats/voltas, grace notes (flams), tempo note-types (6/8 dotted quarter), linear tempo ramps,
    and ghost/accent dynamics.
    """
    raw_measures = track_data.get("measures", [])
    automations = list(track_data.get("automations", {}).get("tempo", []) or [])
    automations.sort(key=lambda x: (x.get("measure", 0), x.get("position", 0)))

    default_auto = {
        "bpm": float(automations[0]["bpm"]) if automations else float(initial_bpm or 120.0),
        "type": automations[0].get("type", 4) if automations else 4,
        "dots": automations[0].get("dots", 0) if automations else 0,
        "linear": False,
    }
    song_bpm = default_auto["bpm"]

    def get_tempo_state_at(src_m_idx, pos):
        active = dict(default_auto)
        for auto in automations:
            am = auto.get("measure", 0)
            ap = float(auto.get("position", 0) or 0)
            if am < src_m_idx or (am == src_m_idx and ap <= pos + 1e-6):
                active = {
                    "bpm": float(auto.get("bpm", active["bpm"])),
                    "type": auto.get("type", 4),
                    "dots": auto.get("dots", 0),
                    "linear": bool(auto.get("linear", False)),
                }
            else:
                break
        return active

    # Pre-resolve active time signature for each source measure (in case repeats jump back)
    sig_by_source = {}
    cur_sig = [4, 4]
    for idx, m in enumerate(raw_measures):
        if "signature" in m and isinstance(m["signature"], list) and len(m["signature"]) == 2:
            cur_sig = [int(m["signature"][0]), int(m["signature"][1])]
        sig_by_source[idx] = list(cur_sig)

    playback_measures = expand_songsterr_measures(raw_measures)

    notes = []
    measures_meta = []
    accumulated_time = 0.0
    seen_notes = set()

    for p_idx, (src_idx, measure) in enumerate(playback_measures):
        sig = sig_by_source.get(src_idx, [4, 4])
        measure_len_whole = float(sig[0]) / float(sig[1])

        # Mid-measure tempo automations
        measure_autos = [
            a for a in automations
            if a.get("measure") == src_idx and 0.0 < float(a.get("position", 0) or 0) < measure_len_whole
        ]
        measure_autos.sort(key=lambda x: float(x.get("position", 0) or 0))

        start_state = get_tempo_state_at(src_idx, 0.0)

        # Build piecewise tempo segments inside this measure: (pos_start, pos_end, bpm0, bpm1, type, dots, linear)
        segments = []
        curr_pos = 0.0
        curr_state = start_state
        for auto in measure_autos:
            apos = float(auto["position"])
            next_bpm = float(auto.get("bpm", curr_state["bpm"]))
            is_lin = bool(auto.get("linear", False))
            segments.append((
                curr_pos, apos, curr_state["bpm"], next_bpm if is_lin else curr_state["bpm"],
                curr_state["type"], curr_state["dots"], is_lin,
            ))
            curr_pos = apos
            curr_state = {
                "bpm": next_bpm,
                "type": auto.get("type", 4),
                "dots": auto.get("dots", 0),
                "linear": is_lin,
            }
        # Check if next measure starts with a linear ramp automation
        next_m_linear = next(
            (a for a in automations if a.get("measure") == src_idx + 1 and float(a.get("position", 0) or 0) == 0.0 and a.get("linear")),
            None,
        )
        end_bpm = float(next_m_linear["bpm"]) if next_m_linear else curr_state["bpm"]
        segments.append((
            curr_pos, measure_len_whole, curr_state["bpm"], end_bpm,
            curr_state["type"], curr_state["dots"], bool(next_m_linear),
        ))

        def offset_within_measure(pos_whole):
            pos_whole = max(0.0, min(measure_len_whole, pos_whole))
            elapsed = 0.0
            for s0, s1, b0, b1, bt, dts, is_lin in segments:
                if pos_whole <= s0:
                    break
                span = min(pos_whole, s1) - s0
                if span > 0:
                    frac_b1 = b0 + (b1 - b0) * (span / max(1e-9, s1 - s0)) if is_lin else b0
                    elapsed += _integrate_segment_sec(span, b0, frac_b1, bt, dts, is_lin)
            return elapsed

        measure_duration = max(0.05, offset_within_measure(measure_len_whole))
        measure_start_time = accumulated_time
        measure_end_time = measure_start_time + measure_duration

        marker_obj = measure.get("marker")
        marker_text = marker_obj.get("text", "").strip() if isinstance(marker_obj, dict) else ""

        measures_meta.append({
            "index": p_idx,
            "source_index": src_idx,
            "start_sec": round(measure_start_time, 4),
            "end_sec": round(measure_end_time, 4),
            "bpm": round(start_state["bpm"], 2),
            "signature": sig,
            "marker": marker_text,
        })

        # Extract notes from all voices
        for voice in measure.get("voices", []):
            beat_pos_whole = 0.0
            for beat in voice.get("beats", []):
                dur_arr = beat.get("duration") or [1, 4]
                beat_duration = float(dur_arr[0]) / float(dur_arr[1]) if len(dur_arr) == 2 and dur_arr[1] else 0.25

                grace_mode = beat.get("graceNote")
                is_grace = bool(grace_mode)

                beat_time_offset = offset_within_measure(beat_pos_whole)
                if is_grace and str(grace_mode).lower() != "onbeat":
                    beat_time_offset = max(0.0, beat_time_offset - 0.025)

                absolute_beat_time = measure_start_time + beat_time_offset
                measure_frac = max(0.0, min(0.9999, beat_time_offset / measure_duration))

                beat_vel_raw = beat.get("velocity")
                base_velocity = DYNAMIC_VELOCITY_MAP.get(str(beat_vel_raw).lower(), 95) if beat_vel_raw else 95

                if not beat.get("rest"):
                    for note in beat.get("notes", []):
                        if note.get("rest") or note.get("tie"):
                            continue
                        fret = note.get("fret")
                        if fret is None:
                            continue

                        midi_note, pad_info = _map_midi_to_pad(int(fret))
                        if not pad_info:
                            continue

                        is_ghost = bool(note.get("ghost"))
                        is_accent = bool(note.get("accentuated"))
                        velocity = base_velocity
                        if is_grace:
                            velocity = min(velocity, 55)
                        elif is_ghost:
                            velocity = min(velocity, 45)
                        elif is_accent:
                            velocity = min(127, max(velocity, 118))

                        # Deduplicate identical simultaneous hits in same measure across voices
                        note_key = (p_idx, round(absolute_beat_time, 3), midi_note)
                        if note_key in seen_notes:
                            continue
                        seen_notes.add(note_key)

                        notes.append({
                            "id": len(notes) + 1,
                            "timestamp_sec": round(absolute_beat_time, 4),
                            "timestamp_ms": round(absolute_beat_time * 1000.0, 2),
                            "midi_note": midi_note,
                            "pad_code": pad_info["code"],
                            "pad_name": pad_info["name"],
                            "velocity": int(velocity),
                            "stave_line": pad_info["line"],
                            "color": pad_info["color"],
                            "measure_index": p_idx,
                            "measure_frac": round(measure_frac, 5),
                            "ghost": is_ghost,
                            "accent": is_accent,
                            "grace": is_grace,
                        })

                # CRITICAL FIX: Grace notes (flams) have zero rhythmic advance!
                if not is_grace:
                    beat_pos_whole += beat_duration

        accumulated_time = measure_end_time

    notes.sort(key=lambda x: (x["timestamp_sec"], x["midi_note"]))
    for idx, n in enumerate(notes):
        n["id"] = idx + 1

    return notes, song_bpm, measures_meta


def fetch_songsterr_score_by_id(song_id, preferred_track_idx=None, target_video_id=None):
    """
    Fetches Songsterr metadata, selects the best drum track, downloads CDN JSON,
    parses notes + measures, and attempts to resolve Songsterr video-points.
    """
    meta_url = f"https://www.songsterr.com/api/meta/{song_id}"
    print(f"[*] Querying Songsterr meta API: {meta_url}")
    meta_resp = requests.get(meta_url, headers=DEFAULT_HEADERS, timeout=15)
    _check_songsterr_challenge(meta_resp)
    if meta_resp.status_code != 200:
        raise Exception(f"Songsterr meta API devolvió HTTP {meta_resp.status_code} para song_id={song_id}.")
    meta_data = meta_resp.json()

    revision_id = meta_data.get("revisionId")
    image_hash = meta_data.get("image")
    tracks = meta_data.get("tracks", [])
    song_title = meta_data.get("title", "Unknown")
    song_artist = meta_data.get("artist", "Unknown")
    meta_videos = meta_data.get("videos", [])

    if not revision_id or not image_hash or not tracks:
        raise Exception(
            f"Metadata incompleta de Songsterr para song_id={song_id}: "
            f"revisionId={revision_id}, image={image_hash}, tracks={len(tracks)}"
        )

    drum_track_idx, available_tracks = _select_best_drum_track(tracks, preferred_track_idx=preferred_track_idx)

    cdn_url = f"https://dqsljvtekg760.cloudfront.net/{song_id}/{revision_id}/{image_hash}/{drum_track_idx}.json"
    print(f"[*] Fetching drum track JSON from CDN: {cdn_url}")
    resp_cdn = requests.get(cdn_url, headers=DEFAULT_HEADERS, timeout=20)
    if resp_cdn.status_code != 200:
        raise Exception(f"Error al descargar track JSON desde CDN (HTTP {resp_cdn.status_code}).")
    track_data = resp_cdn.json()

    notes, song_bpm, measures_meta = parse_songsterr_measures(track_data, initial_bpm=120.0)

    video_points, vp_match_type, vp_video_id, backing_videos = fetch_songsterr_video_points(
        song_id=song_id,
        revision_id=revision_id,
        meta_videos=meta_videos,
        target_video_id=target_video_id,
        expected_measures=len(measures_meta),
    )

    print(f"[✓] Parsed {len(notes)} notes across {len(measures_meta)} measures for '{song_title}' by '{song_artist}'.")
    return {
        "success": True,
        "notes": notes,
        "measures": measures_meta,
        "bpm": song_bpm,
        "title": f"{song_title} by {song_artist}",
        "song_title": song_title,
        "song_artist": song_artist,
        "available_tracks": available_tracks,
        "selected_track_index": drum_track_idx,
        "song_id": song_id,
        "revision_id": revision_id,
        "image_hash": image_hash,
        "video_points": video_points,
        "video_points_match_type": vp_match_type,
        "video_points_video_id": vp_video_id,
        "backing_videos": backing_videos,
        "source": "Official Songsterr REST API + CDN",
    }


def scrape_songsterr_score(song_query, artist="", title="", target_video_id=None, song_id_override=None, track_idx_override=None):
    """
    High-level Songsterr retrieval:
      - Supports explicit song_id or direct Songsterr URL
      - Otherwise ranks Top candidates (filtering for drum tracks) and fetches the best match
      - Returns legacy-friendly rich dict via auto_find_and_parse_score or tuple here.
    """
    url_song_id, url_track_idx = parse_songsterr_url_id(song_query)
    chosen_song_id = song_id_override or url_song_id
    chosen_track_idx = track_idx_override if track_idx_override is not None else url_track_idx
    candidates = []

    if not chosen_song_id:
        candidates = search_songsterr_candidates(song_query, artist=artist, title=title, limit=6)
        if not candidates:
            raise Exception(f"No se encontraron canciones en Songsterr para '{song_query}'.")
        chosen_song_id = candidates[0]["song_id"]
        print(
            f"[✓] Best Songsterr candidate: '{candidates[0]['title']}' by '{candidates[0]['artist']}' "
            f"(ID: {chosen_song_id}, score={candidates[0]['rank_score']}, has_drums={candidates[0]['has_drums']})"
        )

    result = fetch_songsterr_score_by_id(
        chosen_song_id,
        preferred_track_idx=chosen_track_idx,
        target_video_id=target_video_id,
    )
    result["candidate_scores"] = candidates
    return result


def auto_find_and_parse_score(
    filename_or_title,
    dest_folder=None,
    artist="",
    title="",
    target_video_id=None,
    song_id_override=None,
    track_idx_override=None,
    audio_duration_sec=None,
):
    """
    Unified interface to search, rank, download, and parse the best Songsterr drum tab.
    If multiple strong candidates exist and audio_duration_sec is provided, verifies
    duration consistency and warns/reranks if the first candidate is wildly different in length.
    """
    result = scrape_songsterr_score(
        filename_or_title,
        artist=artist,
        title=title,
        target_video_id=target_video_id,
        song_id_override=song_id_override,
        track_idx_override=track_idx_override,
    )

    # Duration sanity check against top-2 candidate when no explicit override was requested
    if (
        audio_duration_sec
        and audio_duration_sec > 30.0
        and not song_id_override
        and result.get("measures")
        and len(result.get("candidate_scores", [])) > 1
    ):
        score_dur = result["measures"][-1]["end_sec"]
        diff_ratio = abs(score_dur - audio_duration_sec) / audio_duration_sec
        if diff_ratio > 0.25:
            alt = result["candidate_scores"][1]
            if alt.get("has_drums") and alt.get("rank_score", 0) >= result["candidate_scores"][0]["rank_score"] - 12.0:
                try:
                    alt_res = fetch_songsterr_score_by_id(alt["song_id"], target_video_id=target_video_id)
                    if alt_res.get("measures"):
                        alt_dur = alt_res["measures"][-1]["end_sec"]
                        alt_diff = abs(alt_dur - audio_duration_sec) / audio_duration_sec
                        if alt_diff + 0.10 < diff_ratio:
                            print(
                                f"[✓] Duration rerank: switched from ID {result['song_id']} ({score_dur:.1f}s) "
                                f"to ID {alt['song_id']} ({alt_dur:.1f}s vs audio {audio_duration_sec:.1f}s)"
                            )
                            alt_res["candidate_scores"] = result["candidate_scores"]
                            result = alt_res
                except Exception as e:
                    print(f"[!] Alternate candidate duration check skipped: {e}")

    return result
