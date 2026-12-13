#!/usr/bin/env python3
"""
DrumPlay - Audio Metadata & Acoustic Identification Engine
==========================================================
Identifies uploaded MP3/WAV/M4A/OGG tracks via a resilient 3-tier cascade:
  1. Embedded audio tags (Mutagen / FFprobe ID3/MP4/Vorbis metadata)
  2. Acoustic fingerprinting (pyacoustid / Chromaprint fpcalc) when tags & filename are generic
  3. Smart filename cleanup preserving numeric band/song names (e.g., Blink-182, 46 & 2)
Also extracts embedded YouTube video IDs (e.g., from SpotDL comments) and exact audio duration.
"""

import os
import re
import json
import subprocess

try:
    import mutagen
except ImportError:
    mutagen = None

try:
    import acoustid
except ImportError:
    acoustid = None

YOUTUBE_ID_RE = re.compile(
    r"(?:youtube\.com/(?:watch\?.*?v=|embed/|shorts/|live/)|youtu\.be/|music\.youtube\.com/watch\?.*?v=)([A-Za-z0-9_-]{11})"
)

GENERIC_NAME_RE = re.compile(
    r"^(?:track|audio|song|music|recording|whatsapp|voice|download|untitled|clip|sound|rec|aud|ptt|file)[\s_\-\d]*$",
    re.IGNORECASE,
)


def extract_youtube_id(text):
    if not text:
        return None
    m = YOUTUBE_ID_RE.search(str(text))
    return m.group(1) if m else None


def _clean_tag_value(val):
    if val is None:
        return ""
    if isinstance(val, (list, tuple)):
        val = val[0] if val else ""
    s = str(val).strip()
    if s.lower() in ("unknown", "unknown artist", "unknown title", "none", "n/a", "track"):
        return ""
    return s


def _probe_with_ffprobe(audio_path):
    """Extract duration and metadata tags using ffprobe (always available in Docker & Linux)."""
    result = {"artist": "", "title": "", "album": "", "duration_sec": 0.0, "youtube_video_id": None}
    try:
        cmd = [
            "ffprobe", "-v", "quiet",
            "-print_format", "json",
            "-show_format",
            audio_path,
        ]
        out = subprocess.check_output(cmd, timeout=10)
        info = json.loads(out.decode("utf-8", errors="ignore"))
        fmt = info.get("format", {})
        if fmt.get("duration"):
            result["duration_sec"] = float(fmt["duration"])
        tags = fmt.get("tags", {}) or {}
        # Normalize tag keys case-insensitively
        norm_tags = {k.lower(): v for k, v in tags.items()}
        result["artist"] = _clean_tag_value(norm_tags.get("artist") or norm_tags.get("album_artist"))
        result["title"] = _clean_tag_value(norm_tags.get("title"))
        result["album"] = _clean_tag_value(norm_tags.get("album"))
        for key in ("comment", "purl", "description", "website", "url"):
            yt = extract_youtube_id(norm_tags.get(key))
            if yt:
                result["youtube_video_id"] = yt
                break
    except Exception as e:
        print(f"[!] ffprobe metadata read warning: {e}")
    return result


def _probe_with_mutagen(audio_path):
    """Extract metadata tags using mutagen if installed."""
    result = {"artist": "", "title": "", "album": "", "duration_sec": 0.0, "youtube_video_id": None}
    if mutagen is None:
        return result
    try:
        mf = mutagen.File(audio_path, easy=True)
        if mf is not None:
            if getattr(mf, "info", None) and getattr(mf.info, "length", None):
                result["duration_sec"] = float(mf.info.length)
            result["artist"] = _clean_tag_value(mf.get("artist") or mf.get("albumartist"))
            result["title"] = _clean_tag_value(mf.get("title"))
            result["album"] = _clean_tag_value(mf.get("album"))
        # Check raw tags for YouTube URLs in comments
        raw_mf = mutagen.File(audio_path)
        if raw_mf is not None and raw_mf.tags:
            for k, v in raw_mf.tags.items():
                if "comm" in str(k).lower() or "url" in str(k).lower() or "desc" in str(k).lower():
                    yt = extract_youtube_id(str(v))
                    if yt:
                        result["youtube_video_id"] = yt
                        break
    except Exception as e:
        print(f"[!] mutagen metadata read warning: {e}")
    return result


def parse_filename_artist_title(filename):
    """
    Cleans filenames into (artist, title, cleaned_query) while preserving meaningful numbers
    like 'Blink-182', '46 & 2', '512', '311'.
    """
    base = os.path.splitext(os.path.basename(filename or ""))[0]
    # Strip leading 8-32 char hex UUIDs (possibly nested)
    while re.match(r"^[a-f0-9]{8,32}[_\-]", base, flags=re.IGNORECASE):
        base = re.sub(r"^[a-f0-9]{8,32}[_\-]", "", base, count=1, flags=re.IGNORECASE)

    # Strip leading track numbers like "01. ", "02 - ", "12_" only if followed by letters
    base = re.sub(r"^\d{1,3}[\s._\-]+(?=[A-Za-z])", "", base)

    # Strip bracketed/parenthesized noise unless it's "(live)" / "(acoustic)"
    def _filter_parens(match):
        inner = match.group(0).lower()
        if any(k in inner for k in ("live", "acoustic", "unplugged")):
            return " " + re.sub(r"[\[\]\(\)]", "", inner) + " "
        return " "

    cleaned = re.sub(r"\[.*?\]|\(.*?\)", _filter_parens, base)
    cleaned = re.sub(
        r"(?i)\b(official\s*music\s*video|official\s*video|official\s*audio|official\s*lyric\s*video|"
        r"official|music\s*video|lyric\s*video|lyrics?|audio|hd|hq|4k|320kbps|128kbps|remastered|"
        r"topic|vevo|visualizer|full\s*album|mp3|wav)\b",
        " ",
        cleaned,
    )
    cleaned = cleaned.replace("_", " ")
    cleaned = re.sub(r"\s+", " ", cleaned).strip(" -|•")

    artist = ""
    title = ""
    # Split on " - ", " – ", " — ", or " | "
    parts = re.split(r"\s+[-–—|]\s+", cleaned, maxsplit=1)
    if len(parts) == 2:
        artist, title = parts[0].strip(), parts[1].strip()
    else:
        title = cleaned

    # Build clean search string preserving apostrophes/ampersands slightly normalized
    query_raw = f"{artist} {title}".strip() if artist else title
    query = re.sub(r"[^a-zA-Z0-9\s'&]", " ", query_raw)
    query = " ".join(query.split())
    return artist, title, query


def _fingerprint_with_acoustid(audio_path):
    """Optional Tier-2 acoustic fingerprint identification via Chromaprint / AcoustID."""
    api_key = os.environ.get("ACOUSTID_API_KEY", "").strip()
    if acoustid is None or not api_key:
        return "", ""
    try:
        results = acoustid.match(api_key, audio_path)
        for score, recording_id, title, artist in results:
            if score >= 0.65 and title:
                print(f"[✓] AcoustID fingerprint match ({score:.2f}): '{artist} - {title}'")
                return _clean_tag_value(artist), _clean_tag_value(title)
    except Exception as e:
        print(f"[!] AcoustID fingerprint skipped/failed: {e}")
    return "", ""


def extract_audio_metadata(audio_path, raw_filename=None):
    """
    Unified metadata extraction cascade:
      1. Embedded tags (mutagen + ffprobe)
      2. Filename parsing
      3. Optional Chromaprint/AcoustID fingerprint if tags missing and filename is generic
    """
    probe_m = _probe_with_mutagen(audio_path)
    probe_f = _probe_with_ffprobe(audio_path)

    artist = probe_m["artist"] or probe_f["artist"]
    title = probe_m["title"] or probe_f["title"]
    album = probe_m["album"] or probe_f["album"]
    duration_sec = probe_f["duration_sec"] or probe_m["duration_sec"] or 0.0
    youtube_video_id = probe_m["youtube_video_id"] or probe_f["youtube_video_id"]

    source = "tags" if (artist and title) else None

    fn_artist, fn_title, fn_query = parse_filename_artist_title(raw_filename or audio_path)

    if not source:
        # Check if filename looks generic -> try acoustic fingerprint before falling back to filename
        bare_name = os.path.splitext(os.path.basename(raw_filename or audio_path))[0]
        is_generic = bool(GENERIC_NAME_RE.match(bare_name.strip())) or len(fn_query) < 3
        if is_generic:
            fp_artist, fp_title = _fingerprint_with_acoustid(audio_path)
            if fp_title:
                artist, title = fp_artist, fp_title
                source = "acoustid"

    if not source:
        # Merge partial tags with filename
        artist = artist or fn_artist
        title = title or fn_title
        source = "filename"

    if artist and title:
        # Avoid duplicating artist when title already starts with artist
        if title.lower().startswith(artist.lower() + " - "):
            query = title
        elif title.lower().startswith(artist.lower() + " "):
            query = title
        else:
            query = f"{artist} {title}"
    else:
        query = title or artist or fn_query

    query = re.sub(r"[^a-zA-Z0-9\s'&]", " ", query)
    query = " ".join(query.split())

    return {
        "artist": artist,
        "title": title,
        "album": album,
        "query": query,
        "duration_sec": round(float(duration_sec), 3),
        "youtube_video_id": youtube_video_id,
        "source": source,
    }
