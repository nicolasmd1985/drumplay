#!/usr/bin/env python3
"""
DrumPlay - Secure YouTube Audio-Only Downloader & Metadata Extractor
=====================================================================
Downloads audio-only streams from YouTube / YouTube Music URLs via `yt-dlp` for
low-latency Web Audio playback and non-linear DSP synchronization.

Security & DevOps guards (GCP 1 vCPU / 958 MB RAM):
  - Strictly validates YouTube URLs and extracts exact 11-char video_id (blocks SSRF)
  - Enforces max duration limit (default 12 min, configurable via MAX_YOUTUBE_DURATION_SEC)
  - Reuses cached audio by `video_id` (zero redundant downloads)
  - Supports optional cookies file (`YOUTUBE_COOKIES_FILE` or `/app/cookies.txt`) for GCP anti-bot mitigation
  - Classifies anti-bot challenges cleanly so UI can provide clear user guidance
"""

import os
import re
import glob
import json
import subprocess

from audio_metadata import extract_youtube_id, parse_filename_artist_title

try:
    import yt_dlp
except ImportError:
    yt_dlp = None


ALLOWED_YOUTUBE_DOMAINS = (
    "youtube.com",
    "www.youtube.com",
    "m.youtube.com",
    "music.youtube.com",
    "youtu.be",
)

MAX_DURATION_SEC = int(os.environ.get("MAX_YOUTUBE_DURATION_SEC", "720"))


def validate_youtube_url(url):
    """
    Validates that `url` points strictly to YouTube / YouTube Music and returns
    (canonical_url, video_id). Raises ValueError on invalid or non-YouTube input.
    """
    if not url or not isinstance(url, str):
        raise ValueError("Debes proporcionar un enlace válido de YouTube.")

    url = url.strip()
    # Allow bare 11-char video IDs too
    if re.fullmatch(r"[A-Za-z0-9_-]{11}", url):
        vid = url
        return f"https://www.youtube.com/watch?v={vid}", vid

    # Verify domain if full URL
    m_host = re.match(r"^https?://([^/?#]+)", url, flags=re.IGNORECASE)
    if not m_host:
        raise ValueError("El enlace debe comenzar con https:// (ej. https://www.youtube.com/watch?v=...).")

    host = m_host.group(1).lower().split(":")[0]
    if host not in ALLOWED_YOUTUBE_DOMAINS:
        raise ValueError(f"Dominio no permitido: '{host}'. Solo se aceptan enlaces de YouTube o YouTube Music.")

    vid = extract_youtube_id(url)
    if not vid:
        raise ValueError("No se pudo extraer el ID de video de YouTube de ese enlace.")

    return f"https://www.youtube.com/watch?v={vid}", vid


def _resolve_cookies_file():
    env_path = os.environ.get("YOUTUBE_COOKIES_FILE", "").strip()
    if env_path and os.path.exists(env_path):
        return env_path
    root_cookies = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", "cookies.txt"))
    if os.path.exists(root_cookies):
        return root_cookies
    return None


def _clean_youtube_artist_title(info):
    """Extracts clean (artist, title, search_query) from yt-dlp info dict."""
    raw_artist = (info.get("artist") or info.get("creator") or "").strip()
    raw_track = (info.get("track") or "").strip()
    raw_title = (info.get("title") or "").strip()
    uploader = (info.get("uploader") or info.get("channel") or "").strip()

    # Strip " - Topic" suffix from YouTube Music auto-generated channels
    uploader_clean = re.sub(r"\s*-\s*Topic$", "", uploader, flags=re.IGNORECASE).strip()
    uploader_clean = re.sub(r"VEVO$", "", uploader_clean, flags=re.IGNORECASE).strip()

    if raw_artist and raw_track:
        # Handle comma-separated artists from YouTube Music ("Korn, Artist 2")
        primary_artist = raw_artist.split(",")[0].strip()
        _, _, q = parse_filename_artist_title(f"{primary_artist} - {raw_track}")
        return primary_artist, raw_track, q

    # Parse "Artist - Song (Official Video)" from video title
    parsed_artist, parsed_title, parsed_query = parse_filename_artist_title(raw_title)
    if parsed_artist and parsed_title:
        return parsed_artist, parsed_title, parsed_query

    # Fallback: combine channel name (if not a generic lyric/reupload channel) + title
    generic_channels = ("lyrics", "music", "audio", "records", "vevo", "official", "hd", "hq", "metal", "rock")
    if uploader_clean and not any(g in uploader_clean.lower() for g in generic_channels) and len(uploader_clean) <= 35:
        _, _, q = parse_filename_artist_title(f"{uploader_clean} - {parsed_title}")
        return uploader_clean, parsed_title, q

    return "", parsed_title or raw_title, parsed_query or raw_title


def _find_cached_youtube_audio(video_id, upload_folder):
    """Returns existing audio file path and cached metadata if already downloaded."""
    pattern = os.path.join(upload_folder, f"yt_{video_id}.*")
    audio_path = None
    meta_path = os.path.join(upload_folder, f"yt_{video_id}_meta.json")
    for p in sorted(glob.glob(pattern)):
        ext = os.path.splitext(p)[1].lower()
        if ext in (".m4a", ".mp3", ".webm", ".opus", ".ogg", ".wav"):
            audio_path = p
            break
    meta = None
    if os.path.exists(meta_path):
        try:
            with open(meta_path, "r", encoding="utf-8") as f:
                meta = json.load(f)
        except Exception:
            meta = None
    return audio_path, meta


def _ensure_browser_friendly_audio(downloaded_path, upload_folder, video_id):
    """
    Ensures the downloaded file is browser-friendly for Web Audio & HTMLAudioElement.
    `.m4a` and `.mp3` work across all browsers natively; `.mp4` audio-only HLS streams
    are fast-remuxed (`-c:a copy`, ~30ms, zero re-encoding CPU) to `.m4a` with `+faststart`.
    """
    ext = os.path.splitext(downloaded_path)[1].lower()
    if ext in (".m4a", ".mp3", ".wav", ".ogg", ".webm"):
        return downloaded_path

    target_m4a = os.path.join(upload_folder, f"yt_{video_id}.m4a")
    # Fast zero-CPU stream copy first for MP4/AAC containers (e.g. HLS format 234/233)
    if ext in (".mp4", ".ts", ".aac"):
        try:
            subprocess.run(
                [
                    "ffmpeg", "-y", "-v", "quiet",
                    "-i", downloaded_path,
                    "-vn", "-c:a", "copy", "-movflags", "+faststart",
                    target_m4a,
                ],
                check=True,
                timeout=45,
            )
            if os.path.exists(target_m4a) and os.path.getsize(target_m4a) > 1000:
                try:
                    os.remove(downloaded_path)
                except OSError:
                    pass
                return target_m4a
        except Exception:
            pass

    try:
        subprocess.run(
            [
                "ffmpeg", "-y", "-v", "quiet",
                "-i", downloaded_path,
                "-vn", "-c:a", "aac", "-b:a", "128k", "-movflags", "+faststart",
                target_m4a,
            ],
            check=True,
            timeout=60,
        )
        if os.path.exists(target_m4a) and os.path.getsize(target_m4a) > 1000:
            try:
                os.remove(downloaded_path)
            except OSError:
                pass
            return target_m4a
    except Exception as e:
        print(f"[!] ffmpeg transcode warning: {e}")
    return downloaded_path


def download_youtube_audio(url, upload_folder, force_redownload=False):
    """
    Downloads audio-only stream + metadata for a YouTube URL into `upload_folder`.
    Returns dict:
      {
        "audio_path": str,
        "audio_filename": str,
        "video_id": str,
        "canonical_url": str,
        "raw_title": str,
        "artist": str,
        "title": str,
        "query": str,
        "duration_sec": float,
        "thumbnail": str,
        "cached": bool,
      }
    """
    canonical_url, video_id = validate_youtube_url(url)
    os.makedirs(upload_folder, exist_ok=True)

    if not force_redownload:
        cached_audio, cached_meta = _find_cached_youtube_audio(video_id, upload_folder)
        if cached_audio and os.path.exists(cached_audio) and cached_meta:
            print(f"[✓] YouTube audio cache hit for {video_id}: {cached_audio}")
            cached_meta["audio_path"] = cached_audio
            cached_meta["audio_filename"] = os.path.basename(cached_audio)
            cached_meta["cached"] = True
            return cached_meta

    if yt_dlp is None:
        raise RuntimeError(
            "La librería 'yt-dlp' no está instalada en este servidor. "
            "Instálala con: pip install yt-dlp"
        )

    cookies_file = _resolve_cookies_file()
    out_tmpl = os.path.join(upload_folder, f"yt_{video_id}.%(ext)s")

    ydl_opts = {
        "format": "bestaudio[ext=m4a]/bestaudio[ext=webm]/bestaudio/best[acodec!=none]/best",
        "outtmpl": out_tmpl,
        "noplaylist": True,
        "quiet": True,
        "no_warnings": True,
        "socket_timeout": 25,
        "retries": 3,
        "geo_bypass": True,
    }
    if cookies_file:
        ydl_opts["cookiefile"] = cookies_file
        print(f"[*] Using YouTube cookies file: {cookies_file}")

    try:
        # Step 1: Probe metadata first (fast, enforces duration limit before downloading!)
        with yt_dlp.YoutubeDL(ydl_opts) as ydl:
            info = ydl.extract_info(canonical_url, download=False)
            if not info:
                raise RuntimeError("No se pudo obtener información del video de YouTube.")

            duration = float(info.get("duration") or 0.0)
            if info.get("is_live"):
                raise ValueError("No se soportan transmisiones en vivo (Live) de YouTube.")
            if duration > MAX_DURATION_SEC:
                raise ValueError(
                    f"El video dura {int(duration // 60)}m {int(duration % 60)}s, "
                    f"superando el límite de {MAX_DURATION_SEC // 60} minutos."
                )

            # Step 2: Download audio-only stream (with automatic HLS/m3u8 audio fallback if DASH itag 140 returns CDN 403)
            print(f"[*] Downloading YouTube audio-only for {video_id}: '{info.get('title')}' ({duration:.1f}s)...")
            try:
                info = ydl.extract_info(canonical_url, download=True)
                downloaded_path = ydl.prepare_filename(info)
            except Exception as dl_err:
                dl_msg = str(dl_err).lower()
                is_cdn_stream_403 = ("403" in dl_msg or "forbidden" in dl_msg) and not any(
                    k in dl_msg for k in ("sign in to confirm", "not a bot", "confirm your age")
                )
                if not is_cdn_stream_403:
                    raise
                # Clean any partial file from the 403 DASH attempt and retry standard HLS audio format
                for part_p in glob.glob(os.path.join(upload_folder, f"yt_{video_id}.*.part")):
                    try:
                        os.remove(part_p)
                    except OSError:
                        pass
                print(f"[*] Direct DASH stream returned HTTP 403 for {video_id}; retrying standard HLS (m3u8) audio stream...")
                fallback_opts = dict(ydl_opts)
                fallback_opts["format"] = "bestaudio[protocol^=m3u8]/bestaudio[ext=webm]/bestaudio[ext=mp4]/best[acodec!=none]"
                with yt_dlp.YoutubeDL(fallback_opts) as ydl_fb:
                    info = ydl_fb.extract_info(canonical_url, download=True)
                    downloaded_path = ydl_fb.prepare_filename(info)

    except ValueError:
        raise
    except Exception as e:
        err_msg = str(e)
        low_err = err_msg.lower()
        if "confirm your age" in low_err:
            err = RuntimeError(
                "Este video de YouTube tiene restricción de edad. "
                "Prueba con la versión oficial de audio (Topic/Lyrics) o sube el MP3 directamente."
            )
            err.bot_blocked = False
            raise err from e
        if any(k in low_err for k in ("sign in to confirm", "not a bot", "cookies", "403", "forbidden")):
            err = RuntimeError(
                "YouTube bloqueó la descarga temporalmente desde la IP del servidor (verificación anti-bot). "
                "En servidor GCP configura cookies.txt / PO Token, o sube el archivo MP3 directamente."
            )
            err.bot_blocked = True
            raise err from e
        raise RuntimeError(f"Error al descargar audio de YouTube: {err_msg}") from e

    if not os.path.exists(downloaded_path):
        # Fallback glob in case yt-dlp adjusted extension
        found_audio, _ = _find_cached_youtube_audio(video_id, upload_folder)
        if not found_audio:
            raise RuntimeError("La descarga de YouTube finalizó pero no se encontró el archivo de audio.")
        downloaded_path = found_audio

    final_audio_path = _ensure_browser_friendly_audio(downloaded_path, upload_folder, video_id)
    artist, title, query = _clean_youtube_artist_title(info)

    meta = {
        "audio_path": final_audio_path,
        "audio_filename": os.path.basename(final_audio_path),
        "video_id": video_id,
        "canonical_url": canonical_url,
        "raw_title": info.get("title") or "",
        "artist": artist,
        "title": title,
        "query": query,
        "duration_sec": round(float(info.get("duration") or 0.0), 3),
        "thumbnail": info.get("thumbnail") or "",
        "cached": False,
    }

    meta_path = os.path.join(upload_folder, f"yt_{video_id}_meta.json")
    try:
        with open(meta_path, "w", encoding="utf-8") as f:
            json.dump(meta, f, indent=2, ensure_ascii=False)
    except Exception as e:
        print(f"[!] Warning caching YouTube metadata: {e}")

    print(f"[✓] YouTube audio ready: {final_audio_path} | Query: '{query}'")
    return meta
