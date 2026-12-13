#!/usr/bin/env python3
"""
DrumPlay - Intelligent REST API Server (Warped Drift-Free Sync + YouTube + Local/Uploaded MIDI & GP)
====================================================================================================
Endpoints:
  GET  /api/health                  - Service health & capability flags
  POST /api/process-song            - Upload MP3/WAV/M4A/OGG (+ optional .mid/.gp5/.json score) or standalone MIDI
  POST /api/process-youtube         - Paste YouTube URL (+ optional .mid/.gp5/.json score) -> yt-dlp -> Warped Sync
  GET  /api/search-scores?q=...     - Live Songsterr drum tab search (transparently reports HTTP 429 anti-bot gate)
  POST /api/switch-score            - Swap Songsterr song_id / URL / query on an already loaded audio track
  POST /api/reprocess-track         - Force-reprocess current MP3/YouTube track ignoring cache & local scores
  POST /api/upload-score-for-track  - Attach a .mid/.gp3/.gp4/.gp5/.json score file to an already loaded audio track
  POST /api/switch-track            - Switch between multiple drum/percussion tracks inside the same Songsterr tab
  GET  /api/tracks/<song_key>       - Fetch a cached dataset cleanly by its safe song_key
  GET  /api/audio/<filename>        - Stream uploaded/YouTube backing audio with HTTP Range support
"""

import os
import re
import gc
import json
import time
import ctypes
import hashlib
import argparse
import threading
import requests
from flask import Flask, request, jsonify, send_from_directory
from flask_cors import CORS

from process_song import parse_midi_file_with_measures, ALESIS_NITRO_MAP
from songsterr_score_extractor import (
    parse_guitarpro_file_with_measures,
    parse_guitarpro_variants,
    parse_guitarpro_variants_detailed,
    guitarpro,
)
from gp7_parser import parse_gp7_file_with_measures, parse_gp7_file_detailed
from audio_metadata import extract_audio_metadata
from midi_search import (
    auto_find_and_parse_score,
    fetch_songsterr_score_by_id,
    search_songsterr_candidates,
    parse_songsterr_measures,
    parse_songsterr_url_id,
    SongsterrBlockedError,
    DEFAULT_HEADERS,
)
from warped_sync import warped_multiband_sync
from percussion_dsp_transcriber import direct_audio_dsp_transcribe
from hybrid_ensemble import hybrid_ensemble_snap
from open_score_sources import search_free_open_scores, download_free_score_candidate
from hybrid_score_validator import (
    precompute_audio_features,
    run_hybrid_candidate_tournament,
    validate_and_enhance_with_audio,
)
from youtube_loader import download_youtube_audio, yt_dlp

try:
    import mutagen
except ImportError:
    mutagen = None

try:
    import acoustid
except ImportError:
    acoustid = None


ROOT_DIR = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
app = Flask(__name__, static_folder=ROOT_DIR, static_url_path="")
CORS(app)

UPLOAD_FOLDER = os.path.join(ROOT_DIR, "uploads")
OUTPUT_FOLDER = os.path.join(ROOT_DIR, "output")
DEMO_FOLDER = os.path.join(ROOT_DIR, "demo")
SCORES_FOLDER = os.path.join(ROOT_DIR, "scores")
os.makedirs(UPLOAD_FOLDER, exist_ok=True)
os.makedirs(OUTPUT_FOLDER, exist_ok=True)
os.makedirs(DEMO_FOLDER, exist_ok=True)
os.makedirs(SCORES_FOLDER, exist_ok=True)

ALLOWED_AUDIO_EXTS = {".mp3", ".wav", ".m4a", ".ogg", ".flac", ".webm", ".opus"}
ALLOWED_SCORE_EXTS = {".gp", ".gp3", ".gp4", ".gp5", ".mid", ".midi", ".json"}
MAX_UPLOAD_CACHE_MB = int(os.environ.get("MAX_UPLOAD_CACHE_MB", "250"))
MAX_TOURNAMENT_CANDIDATES = int(os.environ.get("MAX_TOURNAMENT_CANDIDATES", "6"))
SYNC_ENGINE_VER = "v6_macro_regime_hough"

# Serialize heavy STFT + Viterbi sync jobs so concurrent requests never double peak RAM on a 1 vCPU / 958 MB GCP VM,
# while Gunicorn's remaining threads keep serving static assets, cached tracks, /api/health, and /api/audio/ instantly!
_HEAVY_JOB_LOCK = threading.Semaphore(1)

try:
    _LIBC = ctypes.CDLL("libc.so.6")
except Exception:
    _LIBC = None


def _reclaim_memory():
    """Runs Python GC + glibc malloc_trim(0) so idle worker RSS returns to ~130 MB on 958 MB GCP VMs."""
    try:
        gc.collect()
        if _LIBC is not None and hasattr(_LIBC, "malloc_trim"):
            _LIBC.malloc_trim(0)
    except Exception:
        pass


def _chart_content_fingerprint(parsed_variant):
    """Hashes parsed musical drum note sequence so cross-site .gp3/.gp4/.gp5 mirrors aren't synced twice."""
    notes = parsed_variant.get("notes") or []
    measures = parsed_variant.get("measures") or []
    n = len(notes)
    if n == 0:
        return "empty"
    step = max(1, n // 48)
    sample = [(round(float(notes[i]["timestamp_sec"]), 2), notes[i].get("pad_code", "")) for i in range(0, n, step)]
    key_str = f"{n}|{len(measures)}|{round(float(parsed_variant.get('bpm', 120.0)), 1)}|{sample}"
    return hashlib.sha256(key_str.encode("utf-8")).hexdigest()[:16]


def _safe_key(raw_key):
    cleaned = re.sub(r"[^a-zA-Z0-9_\-]", "_", str(raw_key or "")).strip("_")
    return cleaned[:96] or "unknown"


def _dataset_path_for_key(song_key):
    return os.path.join(UPLOAD_FOLDER, f"dataset_{_safe_key(song_key)}.json")


def _find_dataset_path(song_key=None, legacy_name=None):
    if song_key:
        p = _dataset_path_for_key(song_key)
        if os.path.exists(p):
            return p
    if legacy_name:
        safe_legacy = os.path.basename(str(legacy_name))
        if safe_legacy and ".." not in safe_legacy:
            p_legacy = os.path.join(UPLOAD_FOLDER, f"{safe_legacy}.json")
            if os.path.exists(p_legacy):
                return p_legacy
            p_new = _dataset_path_for_key(safe_legacy)
            if os.path.exists(p_new):
                return p_new
    return None


def _get_protected_files():
    protected = set()
    demo_path = os.path.join(DEMO_FOLDER, "tracks.json")
    if os.path.exists(demo_path):
        try:
            with open(demo_path, "r", encoding="utf-8") as f:
                d = json.load(f)
            audio_url = d.get("tracks", {}).get("backing_track_audio", "")
            if audio_url:
                protected.add(os.path.basename(audio_url))
            if d.get("song_key"):
                protected.add(f"dataset_{_safe_key(d['song_key'])}.json")
        except Exception:
            pass
    return protected


def cleanup_uploads_lru(max_mb=MAX_UPLOAD_CACHE_MB, protected_filenames=None):
    try:
        protected = set(protected_filenames or ()) | _get_protected_files() | {".gitkeep"}
        entries = []
        total_bytes = 0
        for fname in os.listdir(UPLOAD_FOLDER):
            fpath = os.path.join(UPLOAD_FOLDER, fname)
            if not os.path.isfile(fpath):
                continue
            st = os.stat(fpath)
            total_bytes += st.st_size
            entries.append((st.st_mtime, st.st_size, fname, fpath))

        limit_bytes = max_mb * 1024 * 1024
        if total_bytes <= limit_bytes:
            return

        target_bytes = int(limit_bytes * 0.85)
        entries.sort(key=lambda x: x[0])
        removed = 0
        for _, size, fname, fpath in entries:
            if total_bytes <= target_bytes:
                break
            if fname in protected:
                continue
            try:
                os.remove(fpath)
                total_bytes -= size
                removed += 1
            except OSError:
                pass
        if removed:
            print(f"[*] LRU cache cleanup evicted {removed} old file(s) from uploads/.")
    except Exception as e:
        print(f"[!] LRU cleanup warning: {e}")


def _write_json_atomic(path, data):
    tmp_path = f"{path}.{os.getpid()}.{int(time.time() * 1000)}.tmp"
    with open(tmp_path, "w", encoding="utf-8") as f:
        json.dump(data, f, indent=2, ensure_ascii=False)
    os.replace(tmp_path, path)


def _save_uploaded_score_file(score_file):
    """Saves an uploaded .gp/.gp3/.gp4/.gp5/.mid/.json score file deduplicated by SHA-256."""
    raw_name = os.path.basename(score_file.filename or "")
    ext = os.path.splitext(raw_name)[1].lower()
    if ext == ".gpx":
        raise ValueError(
            "El formato antiguo Guitar Pro 6 (.gpx) no se soporta directamente. "
            "En Songsterr o Guitar Pro expórtalo como .gp (GP7/8), .gp5 o .mid."
        )
    if ext not in ALLOWED_SCORE_EXTS:
        raise ValueError(f"Formato de partitura no soportado '{ext}'. Usa .gp, .gp3, .gp4, .gp5, .mid o .json.")
    data = score_file.read()
    if not data:
        raise ValueError("El archivo de partitura subido está vacío.")
    sha12 = hashlib.sha256(data).hexdigest()[:12]
    fname = f"score_{sha12}{ext}"
    fpath = os.path.join(UPLOAD_FOLDER, fname)
    if not os.path.exists(fpath):
        with open(fpath, "wb") as f:
            f.write(data)
    return fpath, raw_name


def _persist_score_to_library(score_path, display_name):
    """
    Saves a clean named copy of a user-attached score file into `scores/` so future
    MP3 or YouTube loads of the same song automatically find and sync it with 0 extra clicks!
    """
    try:
        if not score_path or not os.path.exists(score_path):
            return None
        ext = os.path.splitext(score_path)[1].lower()
        if ext not in ALLOWED_SCORE_EXTS:
            return None
        safe_stem = _safe_key(display_name or os.path.splitext(os.path.basename(score_path))[0])
        if not safe_stem or safe_stem == "unknown":
            return None
        dest_name = f"{safe_stem}{ext}"
        dest_path = os.path.join(SCORES_FOLDER, dest_name)
        if os.path.abspath(score_path) != os.path.abspath(dest_path):
            with open(score_path, "rb") as src, open(dest_path, "wb") as dst:
                dst.write(src.read())
            print(f"[✓] Saved reusable score into local library: scores/{dest_name}")
        return dest_name
    except Exception as e:
        print(f"[!] Warning persisting score to scores/: {e}")
        return None


def _make_safe_score_ref(score_path):
    """Encodes a score file path into a safe folder/filename ref inside scores/, uploads/, or demo/."""
    if not score_path:
        return None
    abs_p = os.path.abspath(score_path)
    for tag, folder in (("scores", SCORES_FOLDER), ("uploads", UPLOAD_FOLDER), ("demo", DEMO_FOLDER)):
        abs_f = os.path.abspath(folder)
        if os.path.dirname(abs_p) == abs_f:
            return f"{tag}/{os.path.basename(abs_p)}"
    return None


def _resolve_safe_score_ref(score_ref):
    """Safely resolves a `folder/filename` ref back to an absolute path (no path traversal)."""
    if not score_ref or "/" not in str(score_ref):
        return None
    parts = str(score_ref).split("/", 1)
    if len(parts) != 2 or ".." in parts[1]:
        return None
    folder_map = {"scores": SCORES_FOLDER, "uploads": UPLOAD_FOLDER, "demo": DEMO_FOLDER}
    base_dir = folder_map.get(parts[0])
    if not base_dir:
        return None
    fpath = os.path.join(base_dir, os.path.basename(parts[1]))
    return fpath if os.path.isfile(fpath) else None


def _parse_local_score_file(score_path, display_fallback="", track_idx_override=None):
    """
    Parses a local/uploaded `.gp` (GP7/8), `.gp3/.gp4/.gp5`, `.mid`, or Songsterr/DrumPlay `.json` drum score
    into a unified dict ready for `warped_multiband_sync`.
    """
    ext = os.path.splitext(score_path)[1].lower()
    base_title = display_fallback or os.path.splitext(os.path.basename(score_path))[0].replace("_", " ").title()

    if ext == ".gp":
        notes, bpm, measures, gp_title, gp_artist, avail_tracks, sel_idx = parse_gp7_file_detailed(
            score_path, track_idx_override=track_idx_override
        )
        if not notes:
            raise ValueError("El archivo Guitar Pro (.gp) no contiene notas de batería.")
        full_title = f"{gp_title} by {gp_artist}" if gp_artist else (gp_title or base_title)
        return {
            "notes": notes,
            "measures": measures,
            "bpm": bpm,
            "title": full_title,
            "source_label": f"Guitar Pro 7/8 ({os.path.basename(score_path)})",
            "file_path": score_path,
            "available_tracks": avail_tracks,
            "selected_track_index": sel_idx,
            "song_id": None,
            "revision_id": None,
            "image_hash": None,
            "video_points": None,
            "video_points_match_type": None,
            "candidate_scores": [],
            "backing_videos": [],
        }

    if ext in (".mid", ".midi"):
        notes, bpm, measures = parse_midi_file_with_measures(score_path)
        if not notes:
            raise ValueError("El archivo MIDI no contiene notas de batería válidas.")
        return {
            "notes": notes,
            "measures": measures,
            "bpm": bpm,
            "title": base_title,
            "source_label": f"Partitura MIDI ({os.path.basename(score_path)})",
            "file_path": score_path,
            "available_tracks": [],
            "selected_track_index": 0,
            "song_id": None,
            "revision_id": None,
            "image_hash": None,
            "video_points": None,
            "video_points_match_type": None,
            "candidate_scores": [],
            "backing_videos": [],
        }

    if ext in (".gp3", ".gp4", ".gp5"):
        raw_variants, avail_tracks, sel_idx = parse_guitarpro_variants_detailed(
            score_path, track_idx_override=track_idx_override
        )
        if not raw_variants or not raw_variants[0][1]:
            raise ValueError("El archivo Guitar Pro no contiene notas de batería.")
        _, notes, bpm, measures, gp_title, gp_artist = raw_variants[0]
        full_title = f"{gp_title} by {gp_artist}" if gp_artist else (gp_title or base_title)
        return {
            "notes": notes,
            "measures": measures,
            "bpm": bpm,
            "title": full_title,
            "source_label": f"Partitura Guitar Pro ({os.path.basename(score_path)})",
            "file_path": score_path,
            "available_tracks": avail_tracks,
            "selected_track_index": sel_idx,
            "song_id": None,
            "revision_id": None,
            "image_hash": None,
            "video_points": None,
            "video_points_match_type": None,
            "candidate_scores": [],
            "backing_videos": [],
        }

    if ext == ".json":
        with open(score_path, "r", encoding="utf-8") as f:
            raw = json.load(f)
        # Raw Songsterr CDN track JSON (has `measures` with `voices`)
        if isinstance(raw, dict) and isinstance(raw.get("measures"), list) and raw["measures"] and "voices" in raw["measures"][0]:
            notes, bpm, measures = parse_songsterr_measures(raw, initial_bpm=120.0)
            return {
                "notes": notes,
                "measures": measures,
                "bpm": bpm,
                "title": base_title,
                "source_label": f"Partitura JSON ({os.path.basename(score_path)})",
                "available_tracks": [],
                "selected_track_index": 0,
                "song_id": raw.get("songId"),
                "revision_id": raw.get("revisionId"),
                "image_hash": None,
                "video_points": None,
                "video_points_match_type": None,
                "candidate_scores": [],
                "backing_videos": [],
            }
        # DrumPlay exported dataset JSON (has `notes`)
        if isinstance(raw, dict) and isinstance(raw.get("notes"), list) and raw["notes"]:
            # Undo any previously applied rigid lag so warped sync aligns cleanly from raw score timing
            old_lag = float(raw.get("applied_lag_ms") or 0.0) / 1000.0
            clean_notes = []
            for n in raw["notes"]:
                nn = dict(n)
                t_raw = max(0.0, float(nn.get("timestamp_sec", 0.0)) - old_lag)
                nn["timestamp_sec"] = round(t_raw, 4)
                nn["timestamp_ms"] = round(t_raw * 1000.0, 2)
                clean_notes.append(nn)
            return {
                "notes": clean_notes,
                "measures": raw.get("measures") or [],
                "bpm": float(raw.get("bpm") or 120.0),
                "title": raw.get("title") or base_title,
                "source_label": f"Partitura Guardada ({os.path.basename(score_path)})",
                "available_tracks": raw.get("available_tracks") or [],
                "selected_track_index": raw.get("selected_track_index") or 0,
                "song_id": raw.get("song_id"),
                "revision_id": raw.get("revision_id"),
                "image_hash": raw.get("image_hash"),
                "video_points": None,
                "video_points_match_type": None,
                "candidate_scores": raw.get("candidate_scores") or [],
                "backing_videos": raw.get("backing_videos") or [],
            }
        raise ValueError("El archivo JSON no tiene un formato de partitura válido.")

    raise ValueError(f"Extensión de partitura no soportada: {ext}")


def _parse_local_score_variants(score_path, display_fallback="", track_idx_override=None):
    """
    Returns 1 (or 2 when a GP3/GP4/GP5 file contains a redundant repeat followed by
    a verbatim unrolled copy) candidate dicts for audio-validated tournament selection.
    """
    ext = os.path.splitext(score_path)[1].lower()
    if ext in (".gp3", ".gp4", ".gp5"):
        base_title = display_fallback or os.path.splitext(os.path.basename(score_path))[0].replace("_", " ").title()
        raw_variants, avail_tracks, sel_idx = parse_guitarpro_variants_detailed(
            score_path, track_idx_override=track_idx_override
        )
        out = []
        for vtag, notes, bpm, measures, gp_title, gp_artist in raw_variants:
            if not notes:
                continue
            full_title = f"{gp_title} by {gp_artist}" if gp_artist else (gp_title or base_title)
            out.append({
                "notes": notes,
                "measures": measures,
                "bpm": bpm,
                "title": full_title,
                "source_label": f"Partitura Guitar Pro ({os.path.basename(score_path)})",
                "variant_tag": vtag,
                "file_path": score_path,
                "available_tracks": avail_tracks,
                "selected_track_index": sel_idx,
                "song_id": None,
                "revision_id": None,
                "image_hash": None,
                "video_points": None,
                "video_points_match_type": None,
                "candidate_scores": [],
                "backing_videos": [],
            })
        if not out:
            raise ValueError("El archivo Guitar Pro no contiene notas de batería.")
        return out
    parsed = _parse_local_score_file(
        score_path, display_fallback=display_fallback, track_idx_override=track_idx_override
    )
    parsed["file_path"] = score_path
    return [parsed]


def _find_matching_local_score(query, artist="", title=""):
    """
    Searches the user's local `scores/` folder (and `demo/` .mid/.gp files) for a matching
    local drum score file by normalized artist/title tokens.
    """
    raw_tokens = set(re.findall(r"[a-z0-9]{2,}", f"{artist} {title} {query}".lower()))
    if not raw_tokens:
        return None

    best_path = None
    best_overlap = 0.0
    for folder in (SCORES_FOLDER, DEMO_FOLDER):
        if not os.path.isdir(folder):
            continue
        for fname in sorted(os.listdir(folder)):
            if fname == "tracks.json":
                continue
            ext = os.path.splitext(fname)[1].lower()
            allowed_exts = (".gp", ".gp3", ".gp4", ".gp5", ".mid", ".midi", ".json") if folder == SCORES_FOLDER else (".gp", ".gp3", ".gp4", ".gp5", ".mid", ".midi")
            if ext not in allowed_exts:
                continue
            ftokens = set(re.findall(r"[a-z0-9]{2,}", os.path.splitext(fname)[0].lower()))
            if not ftokens:
                continue
            inter = raw_tokens & ftokens
            # Require at least 2 matching tokens (or full filename match for 1-word titles)
            if len(inter) >= 2 or (len(ftokens) == 1 and ftokens <= raw_tokens):
                score = len(inter) / float(max(len(ftokens), len(raw_tokens)))
                if ext == ".gp":
                    score += 0.16
                elif ext == ".gp5":
                    score += 0.13
                elif ext == ".gp4":
                    score += 0.12
                elif ext == ".gp3":
                    score += 0.10
                if folder == SCORES_FOLDER:
                    score += 0.05
                if score > best_overlap:
                    best_overlap = score
                    best_path = os.path.join(folder, fname)

    if best_path and best_overlap >= 0.45:
        print(f"[✓] Found matching local score library file ({best_overlap:.2f}): {best_path}")
        return best_path
    return None


def _build_synced_track_dataset(*args, **kwargs):
    """Serialized, memory-reclaiming entry point protecting 1 vCPU / 958 MB GCP VMs from concurrent OOM storms."""
    with _HEAVY_JOB_LOCK:
        try:
            return _build_synced_track_dataset_impl(*args, **kwargs)
        finally:
            _reclaim_memory()


def _build_synced_track_dataset_impl(
    audio_path,
    audio_filename,
    song_key,
    display_name,
    query,
    artist="",
    title="",
    audio_duration_sec=0.0,
    target_video_id=None,
    song_id_override=None,
    track_idx_override=None,
    source_type="upload",
    youtube_url=None,
    include_dsp_stave=False,
    uploaded_score_path=None,
    free_candidate_override=None,
    force_fresh_search=False,
):
    """
    Zero-Paywall Hybrid Audio + Multi-Source Drum Score Pipeline:
      1. Resolve drum score candidates:
           a) Explicit user-attached `.gp/.gp3-.gp5/.mid/.json` OR chosen free candidate
           b) Local `scores/` / `demo/` library match (unless `force_fresh_search=True`)
           c) Free multi-source open archives (GuitarProTabs + GProTab + BitMidi — $0, zero CAPTCHA!)
              evaluated via Hybrid Audio Tournament against the real MP3/YouTube audio
           d) Songsterr REST API only when explicitly requested via `song_id_override`
           e) Graceful HPSS Multi-Band DSP fallback if no free tab exists anywhere
      2. Non-linear drift-free alignment (`warped_multiband_sync`, reusing precomputed HPSS audio)
      3. Hybrid Audio Validation & Refinement (`validate_and_enhance_with_audio`):
           - Physical onset confirmation per note (`audio_confirmed`)
           - Conservative ±25 ms micro-alignment
           - Smart missing-drum gap augmentation (`hybrid_inferred`)
      4. Persist winning free score automatically into `scores/` for instant reuse
    """
    score_verified = False
    songsterr_blocked = False
    fallback_notice = None
    score_result = None
    score_source_label = "Partitura Oficial"
    saved_library_name = None
    tournament_summary = []
    free_candidates_catalog = []
    winning_sync_res = None

    # Precompute audio HPSS / isolated Demucs features ONCE for tournament + sync + validation!
    precomputed_audio, is_demucs_stem = precompute_audio_features(audio_path)

    # 1a. Explicit user-attached score file
    if uploaded_score_path and os.path.exists(uploaded_score_path):
        variants = _parse_local_score_variants(uploaded_score_path, display_fallback=display_name or query)
        if len(variants) > 1:
            score_result, winning_sync_res, tournament_summary, precomputed_audio = run_hybrid_candidate_tournament(
                variants, audio_path, precomputed=precomputed_audio
            )
        else:
            score_result = variants[0]
        score_verified = True
        score_source_label = score_result.get("source_label", "Partitura Adjunta")
        saved_library_name = _persist_score_to_library(uploaded_score_path, display_name or query)

    # 1b. Explicit user-selected free candidate (from "Cambiar Partitura" modal!)
    elif free_candidate_override and isinstance(free_candidate_override, dict):
        dl_path, _ = download_free_score_candidate(free_candidate_override, UPLOAD_FOLDER)
        if not dl_path:
            raise RuntimeError("No se pudo descargar esa versión gratuita. Prueba otra opción de la lista.")
        variants = _parse_local_score_variants(dl_path, display_fallback=display_name or query)
        if len(variants) > 1:
            score_result, winning_sync_res, tournament_summary, precomputed_audio = run_hybrid_candidate_tournament(
                variants, audio_path, precomputed=precomputed_audio
            )
        else:
            score_result = variants[0]
        score_verified = True
        score_source_label = free_candidate_override.get("source_label") or score_result.get("source_label")
        saved_library_name = _persist_score_to_library(dl_path, display_name or query)

    # 1c. Explicit Songsterr song_id override (if user specifically pasted a Songsterr URL)
    elif song_id_override:
        try:
            score_result = auto_find_and_parse_score(
                query,
                dest_folder=UPLOAD_FOLDER,
                artist=artist,
                title=title,
                target_video_id=target_video_id,
                song_id_override=song_id_override,
                track_idx_override=track_idx_override,
                audio_duration_sec=audio_duration_sec,
            )
            score_verified = True
            score_source_label = "Songsterr Oficial"
        except SongsterrBlockedError as sb_err:
            songsterr_blocked = True
            fallback_notice = str(sb_err)
        except Exception as e:
            fallback_notice = str(e)

    else:
        # 1d. Check local `scores/` library first (instant reuse of previously validated scores!)
        if not force_fresh_search:
            local_score_path = _find_matching_local_score(query, artist=artist, title=title)
            if local_score_path:
                try:
                    variants = _parse_local_score_variants(local_score_path, display_fallback=display_name or query)
                    if len(variants) > 1:
                        score_result, winning_sync_res, tournament_summary, precomputed_audio = run_hybrid_candidate_tournament(
                            variants, audio_path, precomputed=precomputed_audio
                        )
                    else:
                        score_result = variants[0]
                    score_verified = True
                    score_source_label = f"Biblioteca Local ({os.path.basename(local_score_path)})"
                except Exception as lse:
                    print(f"[!] Local score parse warning ({local_score_path}): {lse}")

        # 1e. ZERO-PAYWALL MULTI-SOURCE FREE TOURNAMENT (GuitarProTabs + GProTab + BitMidi)
        if not score_verified:
            print(f"[*] Running Free Multi-Source Hybrid Search for '{query}' (artist='{artist}', title='{title}')...")
            free_candidates_catalog = search_free_open_scores(query, artist=artist, title=title, limit=15)
            print(f"[*] Found {len(free_candidates_catalog)} free open tab candidate(s).")

            # Download & parse up to MAX_TOURNAMENT_CANDIDATES UNIQUE (SHA-256 + parsed-chart deduplicated!)
            # valid drum tab files across GuitarProTabs, GProTab, TheGuitarLesson, and BitMidi so cross-site
            # mirror copies never waste CPU on a 1 vCPU GCP VM!
            to_test = []
            temp_dl_paths = []
            per_src_counts = {}
            seen_content_hashes = set()
            seen_chart_fps = set()
            tested_files = 0
            max_files = max(2, MAX_TOURNAMENT_CANDIDATES)
            for cand in free_candidates_catalog:
                src = cand["source"]
                src_cap = 2 if src == "bitmidi" else 3
                if per_src_counts.get(src, 0) >= src_cap:
                    continue
                if tested_files >= max_files:
                    break
                dl_path, _ = download_free_score_candidate(cand, UPLOAD_FOLDER)
                if not dl_path:
                    continue
                temp_dl_paths.append(dl_path)
                try:
                    with open(dl_path, "rb") as _fh:
                        content_sha = hashlib.sha256(_fh.read()).hexdigest()[:16]
                except OSError:
                    continue
                if content_sha in seen_content_hashes:
                    continue
                seen_content_hashes.add(content_sha)
                try:
                    variants = _parse_local_score_variants(dl_path, display_fallback=display_name or query)
                    added_any = False
                    for v in variants:
                        if len(v.get("notes") or []) >= 35:
                            cfp = _chart_content_fingerprint(v)
                            if cfp in seen_chart_fps:
                                continue
                            seen_chart_fps.add(cfp)
                            ext_lbl = os.path.splitext(dl_path)[1]
                            v_suffix = f" [{v['variant_tag']}]" if len(variants) > 1 else ""
                            v["file_path"] = dl_path
                            v["source_label"] = f"{cand['source_label']} ({ext_lbl}){v_suffix}"
                            v["candidate_meta"] = cand
                            to_test.append(v)
                            added_any = True
                    if added_any:
                        tested_files += 1
                        per_src_counts[src] = per_src_counts.get(src, 0) + 1
                except Exception as pe:
                    print(f"[!] Candidate skipped ({cand.get('source')} {cand.get('title')}): {pe}")

            if to_test:
                winner_cand, winning_sync_res, tournament_summary, precomputed_audio = run_hybrid_candidate_tournament(
                    to_test, audio_path, precomputed=precomputed_audio
                )
                if winner_cand and winning_sync_res:
                    score_result = winner_cand
                    score_verified = True
                    # Strip internal variant tag from user-facing label
                    score_source_label = re.sub(r"\s*\[[^\]]+\]$", "", winner_cand.get("source_label", "Partitura Gratuita"))
                    saved_library_name = _persist_score_to_library(
                        winner_cand.get("file_path"), display_name or query
                    )

            # Clean up temporary downloaded candidate tabs from uploads/ (winner is already persisted in scores/)
            for tmp_p in set(temp_dl_paths):
                if saved_library_name or (score_result and tmp_p != score_result.get("file_path")):
                    try:
                        if os.path.exists(tmp_p) and os.path.basename(tmp_p).startswith("free_"):
                            os.remove(tmp_p)
                    except OSError:
                        pass

        # 1f. Last-resort Songsterr REST check ONLY if free archives returned 0 valid drum tabs
        if not score_verified:
            try:
                score_result = auto_find_and_parse_score(
                    query,
                    dest_folder=UPLOAD_FOLDER,
                    artist=artist,
                    title=title,
                    target_video_id=target_video_id,
                    audio_duration_sec=audio_duration_sec,
                )
                score_verified = True
                score_source_label = "Songsterr Oficial"
            except SongsterrBlockedError as sb_err:
                songsterr_blocked = True
                fallback_notice = str(sb_err)
            except Exception as e:
                fallback_notice = (
                    f"No se encontró partitura de batería gratuita para '{query}' ({e}). "
                    "Se generó una transcripción automática directa del audio."
                )

    audio_dsp_notes = []
    hybrid_stats = {
        "confirmed_count": 0,
        "confirmed_pct": 0.0,
        "snapped_count": 0,
        "hybrid_added_notes": 0,
        "gaps_filled": 0,
    }

    score_file_ref = None
    if score_verified and score_result:
        raw_notes = score_result["notes"]
        raw_measures = score_result.get("measures", [])
        gp_bpm = score_result["bpm"]
        song_title = score_result.get("title") or display_name or query
        available_tracks = score_result.get("available_tracks", [])
        selected_track_idx = score_result.get("selected_track_index", 0)
        if saved_library_name:
            score_file_ref = f"scores/{saved_library_name}"
        elif score_result.get("file_path"):
            score_file_ref = _make_safe_score_ref(score_result.get("file_path"))
        song_id = score_result.get("song_id")
        revision_id = score_result.get("revision_id")
        image_hash = score_result.get("image_hash")
        video_points = score_result.get("video_points")
        vp_match_type = score_result.get("video_points_match_type")
        candidate_scores = free_candidates_catalog or score_result.get("candidate_scores", [])
        backing_videos = score_result.get("backing_videos", [])

        if winning_sync_res is not None:
            sync_res = winning_sync_res
        else:
            sync_res = warped_multiband_sync(
                notes=raw_notes,
                audio_path=audio_path,
                bpm=gp_bpm,
                measures=raw_measures,
                video_points=video_points,
                video_points_match_type=vp_match_type,
                precomputed_audio=precomputed_audio,
            )

        synced_notes = sync_res["notes"]
        warped_measures = sync_res["measures"]
        match_score_pct = sync_res["match_score_pct"]
        mean_pearson_corr = sync_res.get("mean_pearson_corr", 0.0)
        tempo_scale_pct = sync_res.get("tempo_scale_pct", 0.0)
        lag_ms = sync_res["applied_lag_ms"]
        drift_comp_ms = sync_res["drift_compensated_ms"]
        sync_method = sync_res["sync_method"]
        measured_audio_dur = sync_res["audio_duration_sec"] or audio_duration_sec

        # Hybrid Audio Validation, Conservative ±25ms Micro-Alignment & Missing-Gap Augmentation!
        snap_win = 0.0 if sync_method == "songsterr_video_points" else 0.025
        synced_notes, hybrid_stats = validate_and_enhance_with_audio(
            synced_notes,
            warped_measures,
            audio_path,
            precomputed_audio=precomputed_audio,
            snap_window_sec=snap_win,
            confirm_window_sec=0.045,
            enable_gap_fill=True,
        )

        if include_dsp_stave:
            audio_dsp_notes, _, _ = direct_audio_dsp_transcribe(audio_path)

        gap_note_str = (
            f" | +{hybrid_stats['hybrid_added_notes']} notas IA"
            if hybrid_stats["hybrid_added_notes"] > 0
            else ""
        )
        artist_subtitle = (
            f"{score_source_label} • {round(gp_bpm)} BPM • Híbrido DTW Viterbi "
            f"(Validado Audio: {hybrid_stats['confirmed_pct']}% | Deriva corregida: {int(round(drift_comp_ms))}ms{gap_note_str})"
        )
    else:
        dsp_notes, dsp_bpm, dsp_dur = direct_audio_dsp_transcribe(audio_path)
        synced_notes = dsp_notes
        audio_dsp_notes = dsp_notes
        gp_bpm = dsp_bpm
        measured_audio_dur = dsp_dur or audio_duration_sec
        song_title = display_name or query or "Pista de Audio"
        available_tracks = []
        selected_track_idx = 0
        song_id = None
        revision_id = None
        image_hash = None
        candidate_scores = free_candidates_catalog
        backing_videos = []
        match_score_pct = 100.0
        mean_pearson_corr = 0.0
        tempo_scale_pct = 0.0
        lag_ms = 0.0
        drift_comp_ms = 0.0
        sync_method = "direct_audio_dsp_fallback"

        sec_per_m = (60.0 / max(40.0, gp_bpm)) * 4.0
        n_m = max(1, int(measured_audio_dur / sec_per_m) + 1)
        warped_measures = [
            {
                "index": i,
                "source_index": i,
                "start_sec": round(i * sec_per_m, 4),
                "end_sec": round((i + 1) * sec_per_m, 4),
                "bpm": round(gp_bpm, 2),
                "signature": [4, 4],
                "marker": "Intro" if i == 0 else "",
            }
            for i in range(n_m)
        ]
        artist_subtitle = f"Transcripción Directa DSP ({'Demucs' if is_demucs_stem else 'HPSS'}) • {round(gp_bpm)} BPM"

    final_duration_sec = max(
        measured_audio_dur or 0.0,
        synced_notes[-1]["timestamp_sec"] if synced_notes else 0.0,
        warped_measures[-1]["end_sec"] if warped_measures else 0.0,
    )

    sync_signature = hashlib.sha256(
        f"{SYNC_ENGINE_VER}|{score_source_label}|{len(synced_notes)}|{len(warped_measures)}|{round(lag_ms)}|{round(drift_comp_ms)}".encode("utf-8")
    ).hexdigest()[:10]

    resp_data = {
        "song_key": _safe_key(song_key),
        "sync_engine_ver": SYNC_ENGINE_VER,
        "sync_signature": sync_signature,
        "clean_name": display_name,
        "title": song_title,
        "artist": artist_subtitle,
        "query_used": query,
        "bpm": gp_bpm,
        "duration_sec": round(float(final_duration_sec), 3),
        "total_notes": len(synced_notes),
        "match_score_pct": hybrid_stats["confirmed_pct"] if score_verified else match_score_pct,
        "mean_pearson_corr": mean_pearson_corr,
        "low_sync_confidence": bool(
            score_verified
            and (
                mean_pearson_corr < 0.08
                or hybrid_stats["hybrid_added_notes"] > max(40, len(score_result["notes"]))
            )
        ),
        "tempo_scale_pct": tempo_scale_pct,
        "applied_lag_ms": lag_ms,
        "drift_compensated_ms": drift_comp_ms,
        "sync_method": sync_method,
        "songsterr_verified": score_verified,
        "songsterr_blocked": songsterr_blocked,
        "score_source": score_source_label if score_verified else "DSP Directo",
        "score_file_ref": score_file_ref,
        "saved_to_library": saved_library_name,
        "hybrid_validation": hybrid_stats,
        "tournament_summary": tournament_summary,
        "fallback_notice": fallback_notice,
        "source_type": source_type,
        "youtube_video_id": target_video_id,
        "youtube_url": youtube_url,
        "alesis_nitro_map": ALESIS_NITRO_MAP,
        "tracks": {
            "backing_track_audio": f"/api/audio/{audio_filename}",
        },
        "notes": synced_notes,
        "measures": warped_measures,
        "audio_transients": audio_dsp_notes,
        "available_tracks": available_tracks,
        "selected_track_index": selected_track_idx,
        "candidate_scores": candidate_scores,
        "backing_videos": backing_videos,
        "song_id": song_id,
        "revision_id": revision_id,
        "image_hash": image_hash,
    }

    dataset_path = _dataset_path_for_key(song_key)
    try:
        _write_json_atomic(dataset_path, resp_data)
        print(f"[✓] Saved dataset cache: {os.path.basename(dataset_path)}")
    except Exception as we:
        print(f"[!] Warning saving dataset cache: {we}")

    try:
        _write_json_atomic(os.path.join(DEMO_FOLDER, "tracks.json"), resp_data)
    except Exception as we:
        print(f"[!] Warning updating demo/tracks.json: {we}")

    cleanup_uploads_lru(protected_filenames={audio_filename, os.path.basename(dataset_path)})
    return resp_data


@app.route("/")
def serve_index():
    return send_from_directory(ROOT_DIR, "index.html")


@app.route("/api/health", methods=["GET"])
def health_check():
    return jsonify({
        "status": "ok",
        "service": "DrumPlay Warped Sync & YouTube API Server",
        "capabilities": {
            "warped_viterbi_sync": True,
            "songsterr_video_points": True,
            "youtube_download": yt_dlp is not None,
            "gp7_native_parser": True,
            "guitarpro_parser": guitarpro is not None,
            "id3_mutagen": mutagen is not None,
            "acoustid_fingerprint": acoustid is not None and bool(os.environ.get("ACOUSTID_API_KEY")),
        },
    })


@app.route("/api/local-scores", methods=["GET"])
def list_local_scores_endpoint():
    """Lists all user-saved drum scores in `scores/` and `demo/` for 1-click pairing."""
    items = []
    for label, folder in (("scores", SCORES_FOLDER), ("demo", DEMO_FOLDER)):
        if not os.path.isdir(folder):
            continue
        for fname in sorted(os.listdir(folder)):
            if fname in ("tracks.json", ".gitkeep"):
                continue
            ext = os.path.splitext(fname)[1].lower()
            allowed = ALLOWED_SCORE_EXTS if label == "scores" else {".gp", ".gp3", ".gp4", ".gp5", ".mid", ".midi"}
            if ext not in allowed:
                continue
            fpath = os.path.join(folder, fname)
            if os.path.isfile(fpath):
                items.append({
                    "id": f"{label}/{fname}",
                    "folder": label,
                    "filename": fname,
                    "ext": ext,
                    "size_kb": round(os.path.getsize(fpath) / 1024.0, 1),
                })
    return jsonify({"scores": items})


@app.route("/api/search-scores", methods=["GET"])
def search_scores_endpoint():
    """
    Searches 100% free open repositories (GuitarProTabs + GProTab + BitMidi) with zero CAPTCHA/paywall.
    If the user pasted a direct Songsterr URL, checks Songsterr directly as well.
    """
    q = (request.args.get("q") or "").strip()
    if not q:
        return jsonify({"candidates": []})

    url_sid, _ = parse_songsterr_url_id(q)
    if url_sid:
        try:
            res = fetch_songsterr_score_by_id(url_sid)
            return jsonify({
                "candidates": [{
                    "source": "songsterr",
                    "source_label": "Songsterr",
                    "song_id": url_sid,
                    "title": res["song_title"],
                    "artist": res["song_artist"],
                    "has_drums": len(res.get("available_tracks", [])) > 0,
                    "rank_score": 100.0,
                    "page_url": q,
                }]
            })
        except SongsterrBlockedError as sb_err:
            return jsonify({"error": str(sb_err), "songsterr_blocked": True, "candidates": []}), 429
        except Exception as e:
            return jsonify({"error": str(e), "candidates": []}), 500

    # Parse "Artist - Title" if dash present for better ranking
    artist_q, title_q = "", ""
    if " - " in q:
        artist_q, title_q = [p.strip() for p in q.split(" - ", 1)]

    free_cands = search_free_open_scores(q, artist=artist_q, title=title_q, limit=12)
    return jsonify({"candidates": free_cands})


@app.route("/api/process-song", methods=["POST"])
def process_song_endpoint():
    # Standalone MIDI / GP file upload (no backing audio)
    if "midi_file" in request.files and "audio_file" not in request.files:
        score_file = request.files["midi_file"]
        try:
            score_path, raw_name = _save_uploaded_score_file(score_file)
            parsed = _parse_local_score_file(score_path, display_fallback=os.path.splitext(raw_name)[0])
        except Exception as e:
            return jsonify({"error": str(e)}), 400

        notes = parsed["notes"]
        measures = parsed["measures"]
        bpm = parsed["bpm"]
        dur = max(notes[-1]["timestamp_sec"] if notes else 60.0, measures[-1]["end_sec"] if measures else 60.0)
        return jsonify({
            "song_key": f"score_{hashlib.sha256(raw_name.encode()).hexdigest()[:10]}",
            "title": parsed["title"],
            "artist": f"{parsed['source_label']} • {round(bpm)} BPM",
            "bpm": bpm,
            "duration_sec": dur,
            "total_notes": len(notes),
            "songsterr_verified": True,
            "alesis_nitro_map": ALESIS_NITRO_MAP,
            "notes": notes,
            "measures": measures,
            "audio_transients": [],
        })

    if "audio_file" not in request.files:
        return jsonify({"error": "Debe proporcionar el archivo de audio (MP3/WAV/M4A/OGG)."}), 400

    audio_file = request.files["audio_file"]
    if not audio_file.filename:
        return jsonify({"error": "El nombre del archivo de audio no puede estar vacío."}), 400

    raw_audio_name = os.path.basename(audio_file.filename)
    ext = os.path.splitext(raw_audio_name)[1].lower()
    if ext not in ALLOWED_AUDIO_EXTS:
        ext = ".mp3"

    audio_bytes = audio_file.read()
    if not audio_bytes:
        return jsonify({"error": "El archivo de audio está vacío."}), 400

    sha12 = hashlib.sha256(audio_bytes).hexdigest()[:12]
    audio_filename = f"audio_{sha12}{ext}"
    audio_path = os.path.join(UPLOAD_FOLDER, audio_filename)
    if not os.path.exists(audio_path):
        with open(audio_path, "wb") as f:
            f.write(audio_bytes)

    uploaded_score_path = None
    if "score_file" in request.files and request.files["score_file"].filename:
        try:
            uploaded_score_path, _ = _save_uploaded_score_file(request.files["score_file"])
        except Exception as se:
            return jsonify({"error": str(se)}), 400

    force_reprocess = request.form.get("force_reprocess", "false").lower() == "true"
    manual_query = (request.form.get("score_query") or "").strip()
    song_id_raw = (request.form.get("song_id") or "").strip()
    song_id_override = int(song_id_raw) if song_id_raw.isdigit() else None
    include_dsp_stave = request.form.get("include_dsp_stave", "false").lower() == "true"

    song_key = f"file_{sha12}"
    dataset_path = _dataset_path_for_key(song_key)

    if (
        not force_reprocess
        and not manual_query
        and not song_id_override
        and not uploaded_score_path
        and os.path.exists(dataset_path)
    ):
        try:
            with open(dataset_path, "r", encoding="utf-8") as f:
                cached_data = json.load(f)
            if (
                cached_data.get("measures")
                and cached_data.get("songsterr_verified")
                and cached_data.get("sync_engine_ver") == SYNC_ENGINE_VER
            ):
                print(f"[✓] SHA-256 CACHE HIT for '{raw_audio_name}' ({song_key}). Serving instantly.")
                return jsonify(cached_data)
        except Exception:
            pass

    meta = extract_audio_metadata(audio_path, raw_filename=raw_audio_name)
    print(f"[*] Identified uploaded audio ({meta['source']}): artist='{meta['artist']}', title='{meta['title']}', query='{meta['query']}', dur={meta['duration_sec']}s")

    query = manual_query or meta["query"] or os.path.splitext(raw_audio_name)[0]
    display_name = (
        f"{meta['artist']} - {meta['title']}"
        if (meta["artist"] and meta["title"])
        else os.path.splitext(raw_audio_name)[0]
    )

    try:
        resp_data = _build_synced_track_dataset(
            audio_path=audio_path,
            audio_filename=audio_filename,
            song_key=song_key,
            display_name=display_name,
            query=query,
            artist="" if manual_query else meta["artist"],
            title="" if manual_query else meta["title"],
            audio_duration_sec=meta["duration_sec"],
            target_video_id=meta.get("youtube_video_id"),
            song_id_override=song_id_override,
            source_type="upload",
            include_dsp_stave=include_dsp_stave,
            uploaded_score_path=uploaded_score_path,
            force_fresh_search=force_reprocess,
        )
        return jsonify(resp_data)
    except Exception as e:
        print(f"[!] Critical Error in process-song pipeline: {e}")
        return jsonify({"error": f"Error al procesar la canción: {str(e)}"}), 500


@app.route("/api/process-youtube", methods=["POST"])
def process_youtube_endpoint():
    # Supports both JSON and multipart/form-data (when user attaches a .mid/.gp5/.json score file!)
    if request.content_type and "multipart/form-data" in request.content_type:
        url = (request.form.get("url") or "").strip()
        manual_query = (request.form.get("score_query") or "").strip()
        song_id_raw = (request.form.get("song_id") or "").strip()
        force_reprocess = request.form.get("force_reprocess", "false").lower() == "true"
        include_dsp_stave = request.form.get("include_dsp_stave", "false").lower() == "true"
        uploaded_score_path = None
        if "score_file" in request.files and request.files["score_file"].filename:
            try:
                uploaded_score_path, _ = _save_uploaded_score_file(request.files["score_file"])
            except Exception as se:
                return jsonify({"error": str(se)}), 400
    else:
        data = request.get_json(silent=True) or {}
        url = (data.get("url") or "").strip()
        manual_query = (data.get("score_query") or "").strip()
        song_id_raw = str(data.get("song_id") or "")
        force_reprocess = bool(data.get("force_reprocess", False))
        include_dsp_stave = bool(data.get("include_dsp_stave", False))
        uploaded_score_path = None

    song_id_override = int(song_id_raw) if song_id_raw.isdigit() else None

    if not url:
        return jsonify({"error": "Debes pegar un enlace de YouTube válido."}), 400

    try:
        # Reuse cached YouTube .m4a when already on disk; `force_reprocess` refreshes score & sync without wasting 5s re-downloading audio!
        yt_meta = download_youtube_audio(url, UPLOAD_FOLDER, force_redownload=False)
    except ValueError as ve:
        return jsonify({"error": str(ve)}), 400
    except RuntimeError as re_err:
        status = 429 if getattr(re_err, "bot_blocked", False) else 502
        return jsonify({
            "error": str(re_err),
            "bot_blocked": bool(getattr(re_err, "bot_blocked", False)),
        }), status

    video_id = yt_meta["video_id"]
    song_key = f"yt_{video_id}"
    dataset_path = _dataset_path_for_key(song_key)

    if (
        not force_reprocess
        and not manual_query
        and not song_id_override
        and not uploaded_score_path
        and os.path.exists(dataset_path)
    ):
        try:
            with open(dataset_path, "r", encoding="utf-8") as f:
                cached_data = json.load(f)
            if (
                cached_data.get("measures")
                and cached_data.get("songsterr_verified")
                and cached_data.get("sync_engine_ver") == SYNC_ENGINE_VER
            ):
                print(f"[✓] YouTube dataset CACHE HIT for {video_id}. Serving instantly.")
                return jsonify(cached_data)
        except Exception:
            pass

    query = manual_query or yt_meta["query"] or yt_meta["raw_title"]
    display_name = (
        f"{yt_meta['artist']} - {yt_meta['title']}"
        if (yt_meta["artist"] and yt_meta["title"])
        else yt_meta["raw_title"]
    )

    try:
        resp_data = _build_synced_track_dataset(
            audio_path=yt_meta["audio_path"],
            audio_filename=yt_meta["audio_filename"],
            song_key=song_key,
            display_name=display_name,
            query=query,
            artist="" if manual_query else yt_meta["artist"],
            title="" if manual_query else yt_meta["title"],
            audio_duration_sec=yt_meta["duration_sec"],
            target_video_id=video_id,
            song_id_override=song_id_override,
            source_type="youtube",
            youtube_url=yt_meta["canonical_url"],
            include_dsp_stave=include_dsp_stave,
            uploaded_score_path=uploaded_score_path,
            force_fresh_search=force_reprocess,
        )
        return jsonify(resp_data)
    except Exception as e:
        print(f"[!] Critical Error in process-youtube pipeline: {e}")
        return jsonify({"error": f"Error al procesar enlace de YouTube: {str(e)}"}), 500


@app.route("/api/upload-score-for-track", methods=["POST"])
def upload_score_for_track_endpoint():
    """
    Attaches either a freshly uploaded `.gp/.gp3/.gp4/.gp5/.mid/.json` score file OR
    an existing local score (`local_score_id` = 'scores/foo.gp' or 'demo/korn_blind.mid')
    to an ALREADY loaded audio track and re-syncs via DTW Viterbi.
    """
    if request.content_type and "multipart/form-data" in request.content_type:
        song_key = (request.form.get("song_key") or "").strip()
        legacy_name = (request.form.get("song_name") or "").strip()
        local_score_id = (request.form.get("local_score_id") or "").strip()
    else:
        data = request.get_json(silent=True) or {}
        song_key = (data.get("song_key") or "").strip()
        legacy_name = (data.get("song_name") or "").strip()
        local_score_id = (data.get("local_score_id") or "").strip()

    has_upload = ("score_file" in request.files and bool(request.files["score_file"].filename))
    if not has_upload and not local_score_id:
        return jsonify({"error": "Debes seleccionar un archivo de partitura (.gp, .gp3, .gp4, .gp5, .mid o .json)."}), 400

    json_path = _find_dataset_path(song_key=song_key, legacy_name=legacy_name)
    if not json_path:
        return jsonify({"error": "No se encontró el audio cargado en caché."}), 404

    try:
        if has_upload:
            score_path, _ = _save_uploaded_score_file(request.files["score_file"])
        else:
            # Resolve strictly inside SCORES_FOLDER or DEMO_FOLDER (prevents path traversal!)
            parts = local_score_id.split("/", 1)
            if len(parts) != 2 or parts[0] not in ("scores", "demo") or ".." in parts[1]:
                return jsonify({"error": "Identificador de partitura local inválido."}), 400
            base_dir = SCORES_FOLDER if parts[0] == "scores" else DEMO_FOLDER
            safe_fname = os.path.basename(parts[1])
            score_path = os.path.join(base_dir, safe_fname)
            if not os.path.exists(score_path):
                return jsonify({"error": f"No se encontró la partitura local '{local_score_id}'."}), 404

        with open(json_path, "r", encoding="utf-8") as f:
            cached = json.load(f)

        audio_url = cached.get("tracks", {}).get("backing_track_audio", "")
        audio_filename = os.path.basename(audio_url) if audio_url else ""
        audio_path = os.path.join(UPLOAD_FOLDER, audio_filename)
        if not audio_filename or not os.path.exists(audio_path):
            return jsonify({"error": "El archivo de audio asociado ya no existe en disco."}), 404

        resp_data = _build_synced_track_dataset(
            audio_path=audio_path,
            audio_filename=audio_filename,
            song_key=cached.get("song_key") or song_key,
            display_name=cached.get("clean_name") or cached.get("title") or "",
            query=cached.get("query_used") or cached.get("title") or "",
            audio_duration_sec=cached.get("duration_sec") or 0.0,
            target_video_id=cached.get("youtube_video_id"),
            source_type=cached.get("source_type", "upload"),
            youtube_url=cached.get("youtube_url"),
            uploaded_score_path=score_path,
        )
        return jsonify(resp_data)
    except ValueError as ve:
        return jsonify({"error": str(ve)}), 400
    except Exception as e:
        print(f"[!] Error pairing uploaded score: {e}")
        return jsonify({"error": f"Error al sincronizar la partitura adjunta: {str(e)}"}), 500


@app.route("/api/switch-score", methods=["POST"])
def switch_score_endpoint():
    data = request.get_json(silent=True) or {}
    song_key = data.get("song_key") or data.get("song_name")
    new_song_id = data.get("song_id")
    new_query = (data.get("score_query") or "").strip()
    free_candidate = data.get("candidate")

    if not song_key or (not new_song_id and not new_query and not free_candidate):
        return jsonify({"error": "Faltan parámetros: song_key y (candidate, song_id o score_query)."}), 400

    json_path = _find_dataset_path(song_key=data.get("song_key"), legacy_name=data.get("song_name"))
    if not json_path:
        return jsonify({"error": "No se encontró el audio cargado en caché para cambiar de partitura."}), 404

    try:
        with open(json_path, "r", encoding="utf-8") as f:
            cached = json.load(f)

        audio_url = cached.get("tracks", {}).get("backing_track_audio", "")
        audio_filename = os.path.basename(audio_url) if audio_url else ""
        audio_path = os.path.join(UPLOAD_FOLDER, audio_filename)
        if not audio_filename or not os.path.exists(audio_path):
            return jsonify({"error": "El archivo de audio asociado ya no existe en disco."}), 404

        sid_int = int(new_song_id) if str(new_song_id or "").isdigit() else None
        resp_data = _build_synced_track_dataset(
            audio_path=audio_path,
            audio_filename=audio_filename,
            song_key=cached.get("song_key") or song_key,
            display_name=cached.get("clean_name") or cached.get("title") or "",
            query=new_query or cached.get("query_used") or cached.get("title") or "",
            audio_duration_sec=cached.get("duration_sec") or 0.0,
            target_video_id=cached.get("youtube_video_id"),
            song_id_override=sid_int,
            source_type=cached.get("source_type", "upload"),
            youtube_url=cached.get("youtube_url"),
            free_candidate_override=free_candidate,
            force_fresh_search=True,
        )
        return jsonify(resp_data)
    except Exception as e:
        print(f"[!] Error switching score: {e}")
        return jsonify({"error": f"Error al cambiar de partitura: {str(e)}"}), 500


@app.route("/api/reprocess-track", methods=["POST"])
def reprocess_track_endpoint():
    """
    Force-reprocesses an already loaded MP3/WAV or YouTube audio track from scratch,
    bypassing BOTH the cached dataset JSON and previously saved `scores/` files so the
    4-source free Hybrid Audio Tournament + latest v6 sync engine runs freshly.
    """
    data = request.get_json(silent=True) or {}
    song_key = (data.get("song_key") or "").strip()
    legacy_name = (data.get("song_name") or "").strip()
    manual_query = (data.get("score_query") or "").strip()

    if not song_key and not legacy_name:
        return jsonify({"error": "Falta el identificador de la canción actual (song_key)."}), 400

    json_path = _find_dataset_path(song_key=song_key, legacy_name=legacy_name)
    if not json_path:
        return jsonify({"error": "No se encontró el audio cargado en caché para reprocesar."}), 404

    try:
        with open(json_path, "r", encoding="utf-8") as f:
            cached = json.load(f)

        audio_url = cached.get("tracks", {}).get("backing_track_audio", "")
        audio_filename = os.path.basename(audio_url) if audio_url else ""
        audio_path = os.path.join(UPLOAD_FOLDER, audio_filename)
        if not audio_filename or not os.path.exists(audio_path):
            return jsonify({"error": "El archivo de audio asociado ya no existe en disco."}), 404

        source_type = cached.get("source_type", "upload")
        display_name = cached.get("clean_name") or cached.get("title") or os.path.splitext(audio_filename)[0]
        audio_dur = float(cached.get("duration_sec") or 0.0)
        artist = ""
        title = ""

        if source_type == "upload" and not manual_query:
            meta = extract_audio_metadata(audio_path, raw_filename=display_name)
            artist = meta.get("artist") or ""
            title = meta.get("title") or ""
            audio_dur = meta.get("duration_sec") or audio_dur
            query = meta.get("query") or cached.get("query_used") or display_name
            if artist and title:
                display_name = f"{artist} - {title}"
        else:
            query = manual_query or cached.get("query_used") or display_name
            if not manual_query and " - " in display_name:
                parts = display_name.split(" - ", 1)
                artist = parts[0].strip()
                title = parts[1].strip()

        print(f"[*] Force-reprocessing loaded track ({source_type}): key='{cached.get('song_key') or song_key}', query='{query}'")
        resp_data = _build_synced_track_dataset(
            audio_path=audio_path,
            audio_filename=audio_filename,
            song_key=cached.get("song_key") or song_key,
            display_name=display_name,
            query=query,
            artist=artist,
            title=title,
            audio_duration_sec=audio_dur,
            target_video_id=cached.get("youtube_video_id"),
            source_type=source_type,
            youtube_url=cached.get("youtube_url"),
            force_fresh_search=True,
        )
        return jsonify(resp_data)
    except Exception as e:
        print(f"[!] Error force-reprocessing track: {e}")
        return jsonify({"error": f"Error al reprocesar la canción: {str(e)}"}), 500


@app.route("/api/switch-track", methods=["POST"])
def switch_track_endpoint():
    data = request.get_json(silent=True) or {}
    song_key = data.get("song_key")
    clean_name = data.get("song_name")
    track_index = data.get("track_index")

    if (not song_key and not clean_name) or track_index is None:
        return jsonify({"error": "Faltan parámetros obligatorios: song_key/song_name y track_index."}), 400

    json_path = _find_dataset_path(song_key=song_key, legacy_name=clean_name)
    if not json_path:
        return jsonify({"error": f"No se encontró el dataset procesado para '{song_key or clean_name}'."}), 404

    try:
        with open(json_path, "r", encoding="utf-8") as f:
            cached_data = json.load(f)

        song_id = cached_data.get("song_id")
        revision_id = cached_data.get("revision_id")
        image_hash = cached_data.get("image_hash")
        score_file_ref = cached_data.get("score_file_ref")
        gp_bpm = cached_data.get("bpm", 120.0)
        audio_url = cached_data.get("tracks", {}).get("backing_track_audio", "")
        audio_filename = os.path.basename(audio_url) if audio_url else ""
        audio_path = os.path.join(UPLOAD_FOLDER, audio_filename)

        if not audio_filename or not os.path.exists(audio_path):
            return jsonify({"error": "El archivo de audio asociado ya no existe en disco."}), 404

        local_score_path = _resolve_safe_score_ref(score_file_ref)
        if local_score_path:
            # Switch percussion track directly inside local/free Guitar Pro (.gp/.gp3/.gp4/.gp5) file!
            parsed = _parse_local_score_file(
                local_score_path,
                display_fallback=cached_data.get("clean_name") or cached_data.get("title") or "",
                track_idx_override=int(track_index),
            )
            raw_notes = parsed["notes"]
            song_bpm = parsed["bpm"]
            raw_measures = parsed["measures"]
            if parsed.get("available_tracks"):
                cached_data["available_tracks"] = parsed["available_tracks"]
        elif song_id and revision_id and image_hash:
            cdn_url = f"https://dqsljvtekg760.cloudfront.net/{song_id}/{revision_id}/{image_hash}/{int(track_index)}.json"
            resp = requests.get(cdn_url, headers=DEFAULT_HEADERS, timeout=15)
            if resp.status_code != 200:
                return jsonify({"error": f"Error al descargar la pista desde la CDN (HTTP {resp.status_code})."}), 502

            track_data = resp.json()
            raw_notes, song_bpm, raw_measures = parse_songsterr_measures(track_data, initial_bpm=gp_bpm)
        else:
            return jsonify({"error": "El archivo de caché no contiene los metadatos o la partitura necesarios."}), 400

        with _HEAVY_JOB_LOCK:
            try:
                precomputed_audio, _ = precompute_audio_features(audio_path)
                sync_res = warped_multiband_sync(
                    notes=raw_notes,
                    audio_path=audio_path,
                    bpm=song_bpm,
                    measures=raw_measures,
                    precomputed_audio=precomputed_audio,
                )
                synced_notes, hybrid_stats = validate_and_enhance_with_audio(
                    sync_res["notes"],
                    sync_res["measures"],
                    audio_path,
                    precomputed_audio=precomputed_audio,
                    snap_window_sec=0.025,
                    confirm_window_sec=0.045,
                    enable_gap_fill=True,
                )
            finally:
                _reclaim_memory()

        cached_data["notes"] = synced_notes
        cached_data["measures"] = sync_res["measures"]
        cached_data["bpm"] = song_bpm
        cached_data["total_notes"] = len(synced_notes)
        cached_data["match_score_pct"] = hybrid_stats["confirmed_pct"]
        cached_data["mean_pearson_corr"] = sync_res.get("mean_pearson_corr", 0.0)
        cached_data["hybrid_validation"] = hybrid_stats
        cached_data["applied_lag_ms"] = sync_res["applied_lag_ms"]
        cached_data["drift_compensated_ms"] = sync_res["drift_compensated_ms"]
        cached_data["sync_method"] = sync_res["sync_method"]
        cached_data["selected_track_index"] = int(track_index)
        cached_data["sync_signature"] = hashlib.sha256(
            f"{SYNC_ENGINE_VER}|{cached_data.get('score_source')}|tr{track_index}|{len(synced_notes)}|{round(sync_res['applied_lag_ms'])}".encode("utf-8")
        ).hexdigest()[:10]

        _write_json_atomic(json_path, cached_data)
        try:
            _write_json_atomic(os.path.join(DEMO_FOLDER, "tracks.json"), cached_data)
        except Exception:
            pass

        return jsonify(cached_data)

    except Exception as e:
        print(f"[!] Error switching track: {e}")
        return jsonify({"error": f"Error al cambiar de pista: {str(e)}"}), 500


@app.route("/api/tracks/<song_key>", methods=["GET"])
def get_track_dataset(song_key):
    json_path = _find_dataset_path(song_key=song_key)
    if not json_path:
        return jsonify({"error": "Canción no encontrada en caché."}), 404
    return send_from_directory(UPLOAD_FOLDER, os.path.basename(json_path))


@app.route("/api/audio/<filename>", methods=["GET"])
def serve_audio(filename):
    safe_name = os.path.basename(filename)
    if safe_name != filename or ".." in filename:
        return jsonify({"error": "Nombre de archivo inválido."}), 400
    return send_from_directory(UPLOAD_FOLDER, safe_name, conditional=True)


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--port", type=int, default=5000, help="Port to run REST API server on")
    args = parser.parse_args()

    print(f"[✓] Starting DrumPlay Warped Sync API Server on http://localhost:{args.port}")
    app.run(host="0.0.0.0", port=args.port, debug=False)
