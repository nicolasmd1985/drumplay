#!/usr/bin/env python3
"""
DrumPlay - Official Songsterr Tab Scraper & Downloader
======================================================
Uses Playwright to search for the official song tab on Songsterr, resolves its
Next.js/Redux pre-rendered JSON state, identifies the drum track, downloads the
parsed note events directly from the Songsterr CDN, and maps them to standard MIDI.
"""

import os
import re
import json
import urllib.parse
import requests
from bs4 import BeautifulSoup

try:
    from playwright.sync_api import sync_playwright
except ImportError:
    sync_playwright = None


# Alesis Nitro Mesh kit map
ALESIS_NITRO_MAP = {
    36: {"code": "KICK", "name": "Kick Drum", "line": 9, "color": "#06b6d4"},
    35: {"code": "KICK", "name": "Kick Drum 2", "line": 9, "color": "#06b6d4"},
    38: {"code": "SNARE", "name": "Snare Drum", "line": 5, "color": "#ec4899"},
    40: {"code": "SNARE_RIM", "name": "Snare Rim", "line": 5, "color": "#ec4899"},
    42: {"code": "HH_CLOSED", "name": "Closed Hi-Hat", "line": 1.5, "color": "#eab308"},
    46: {"code": "HH_OPEN", "name": "Open Hi-Hat", "line": 1.5, "color": "#eab308"},
    44: {"code": "HH_PEDAL", "name": "Pedal Hi-Hat", "line": 10, "color": "#a855f7"},
    48: {"code": "TOM1", "name": "High Tom", "line": 3.5, "color": "#10b981"},
    45: {"code": "TOM2", "name": "Mid Tom", "line": 4.5, "color": "#10b981"},
    43: {"code": "TOM3", "name": "Floor Tom", "line": 6.5, "color": "#10b981"},
    41: {"code": "TOM3", "name": "Floor Tom 2", "line": 6.5, "color": "#10b981"},
    49: {"code": "CRASH", "name": "Crash Cymbal", "line": -0.5, "color": "#f97316"},
    57: {"code": "CRASH", "name": "Crash Cymbal 2", "line": -0.5, "color": "#f97316"},
    51: {"code": "RIDE", "name": "Ride Cymbal", "line": 0, "color": "#3b82f6"},
    53: {"code": "RIDE", "name": "Ride Bell", "line": 0, "color": "#3b82f6"},
    52: {"code": "CRASH", "name": "China Cymbal", "line": -1.5, "color": "#f43f5e"},
    55: {"code": "CRASH", "name": "Splash Cymbal", "line": -1, "color": "#14b8a6"},
}

def clean_song_query(filename):
    """
    Cleans audio filenames to produce ideal search queries.
    Example: '01. Korn - Blind (Official Audio) [HQ].mp3' -> 'korn blind'
    """
    name = os.path.splitext(os.path.basename(filename))[0]
    name = re.sub(r'^[a-f0-9]{8,}[\_\-]', '', name, flags=re.IGNORECASE)
    name = re.sub(r'^\d+[\s\.\-_]+', '', name)
    name = re.sub(r'\[.*?\]|\(.*?\)', '', name)
    name = re.sub(r'(?i)\b(official|video|audio|lyrics?|remix|ft\.|feat\.|hd|hq|320kbps)\b', '', name)
    name = re.sub(r'[^a-zA-Z0-9\s]', ' ', name)
    return ' '.join(name.split())

def scrape_songsterr_score(song_query):
    """
    Searches Songsterr, resolves revision details, downloads and parses CDN JSON notes.
    """
    cleaned = clean_song_query(song_query)
    print(f"[*] Cleaned query for search: '{cleaned}'")
    
    headers = {
        "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36"
    }

    app_data_str = None
    song_id = None
    song_title = "Unknown"
    song_artist = "Unknown"

    try:
        playwright_success = False
        if sync_playwright is not None:
            try:
                with sync_playwright() as p:
                    browser = p.chromium.launch(headless=True)
                    context = browser.new_context(user_agent=headers["User-Agent"])
                    page = context.new_page()
                    try:
                        encoded_query = urllib.parse.quote(cleaned)
                        search_url = f"https://www.songsterr.com/api/search?pattern={encoded_query}"
                        print(f"[*] Querying Songsterr search (playwright): {search_url}")
                        page.goto(search_url, timeout=30000)
                        page.wait_for_load_state("networkidle")
                        
                        raw_text = page.evaluate("() => document.body.innerText")
                        search_data = json.loads(raw_text)
                        records = search_data.get("records", [])
                        
                        if not records or not isinstance(records, list):
                            raise Exception(f"No se encontraron canciones en Songsterr para '{cleaned}'.")
                            
                        song_meta = records[0]
                        song_id = song_meta["songId"]
                        song_title = song_meta.get("title", "Unknown")
                        song_artist = song_meta.get("artist", "Unknown")
                        print(f"[✓] Found Songsterr candidate: '{song_title}' by '{song_artist}' (ID: {song_id})")
                        
                        def slugify(text):
                            text = text.lower()
                            text = re.sub(r'[^a-z0-9\s-]', '', text)
                            text = re.sub(r'[\s-]+', '-', text)
                            return text.strip('-')
                            
                        artist_slug = slugify(song_artist)
                        title_slug = slugify(song_title)
                        song_url = f"https://www.songsterr.com/a/wsa/{artist_slug}-{title_slug}-drum-tab-s{song_id}"
                        
                        print(f"[*] Loading tab page with slug URL: {song_url}")
                        page.goto(song_url, timeout=40000)
                        page.wait_for_load_state("networkidle")
                        
                        scripts = page.query_selector_all("script")
                        for s in scripts:
                            t = s.get_attribute("type") or ""
                            inner = s.inner_html() or ""
                            if t == "application/json" and "revisionId" in inner:
                                app_data_str = inner
                                break
                        playwright_success = True
                    finally:
                        browser.close()
            except Exception as pw_err:
                print(f"[!] Playwright launch failed ({pw_err}). Falling back to lightweight requests scraper...")
                playwright_success = False

        if not playwright_success:
            encoded_query = urllib.parse.quote(cleaned)
            search_url = f"https://www.songsterr.com/api/search?pattern={encoded_query}"
            print(f"[*] Querying Songsterr search (requests): {search_url}")
            resp = requests.get(search_url, headers=headers, timeout=15)
            records = resp.json()
            if not records or not isinstance(records, list):
                raise Exception(f"No se encontraron canciones en Songsterr para '{cleaned}'.")
                
            song_meta = records[0]
            song_id = song_meta["songId"]
            song_title = song_meta.get("title", "Unknown")
            song_artist = song_meta.get("artist", "Unknown")
            print(f"[✓] Found Songsterr candidate: '{song_title}' by '{song_artist}' (ID: {song_id})")
            
            def slugify(text):
                text = text.lower()
                text = re.sub(r'[^a-z0-9\s-]', '', text)
                text = re.sub(r'[\s-]+', '-', text)
                return text.strip('-')
                
            artist_slug = slugify(song_artist)
            title_slug = slugify(song_title)
            song_url = f"https://www.songsterr.com/a/wsa/{artist_slug}-{title_slug}-drum-tab-s{song_id}"
            print(f"[*] Loading tab page (requests): {song_url}")
            page_resp = requests.get(song_url, headers=headers, timeout=15)
            soup = BeautifulSoup(page_resp.text, "html.parser")
            for s in soup.find_all("script"):
                t = s.get("type") or ""
                inner = s.string or ""
                if t == "application/json" and "revisionId" in inner:
                    app_data_str = inner
                    break

        if not app_data_str:
            raise Exception("No se pudo extraer la metadata de la revisión de la página de Songsterr.")
            
        app_data = json.loads(app_data_str)
        
        # Direct traversal of pre-rendered state keys
        song_id = app_data.get("stack", {}).get("songId", song_id)
        revision_id = app_data.get("stack", {}).get("revisionId")
        meta_current = app_data.get("meta", {}).get("current", {})
        if meta_current is None:
            meta_current = {}
        image_hash = meta_current.get("image")
        tracks = meta_current.get("tracks", [])
        
        if not revision_id or not image_hash or not tracks:
            raise Exception(f"Metadata de revisión incompleta en el JSON de Songsterr. revisionId={revision_id}, image={image_hash}, tracksCount={len(tracks)}")
            
        print(f"[✓] Extracted: revisionId={revision_id}, image={image_hash}, tracksCount={len(tracks)}")
        
        # 3. Find target drum track index using smart ranking
        candidates = []
        for idx, track in enumerate(tracks):
            track_name = str(track.get("name", "")).lower()
            instrument = str(track.get("instrument", "")).lower()
            
            is_drum_inst = "drum" in instrument or "drum" in track_name
            is_perc = "percussion" in track_name or "percussion" in instrument or "perc" in track_name
            
            if is_drum_inst or is_perc:
                exclude_keywords = ["turntable", "scratch", "sample", "synth", "programmed", "loop", "aux", "click", "effect", "sfx"]
                is_auxiliary = any(kw in track_name or kw in instrument for kw in exclude_keywords)
                
                score = 0
                if is_drum_inst and not is_auxiliary:
                    if "kit" in track_name or "drumset" in track_name or "set" in track_name:
                        score = 4
                    else:
                        score = 3
                elif is_drum_inst and is_auxiliary:
                    score = 2
                elif is_perc:
                    score = 1
                    
                candidates.append((score, idx, track))
        
        candidates.sort(key=lambda x: (-x[0], x[1]))
        
        if candidates:
            best_score, drum_track_idx, target_track = candidates[0]
            print(f"[✓] Drum track identified at index {drum_track_idx} (Score {best_score}): '{target_track.get('name')}'")
        else:
            drum_track_idx = len(tracks) - 1
            print(f"[!] Warning: No drum track found explicitly. Using fallback track index {drum_track_idx}")
            
        # 4. Construct CDN JSON URL and fetch
        cdn_url = f"https://dqsljvtekg760.cloudfront.net/{song_id}/{revision_id}/{image_hash}/{drum_track_idx}.json"
        print(f"[*] Fetching drum track JSON: {cdn_url}")
        
        resp_cdn = requests.get(cdn_url, headers=headers, timeout=20)
        track_data = resp_cdn.json()
        
        # 5. Parse measures, automations, and generate notes
        notes, song_bpm = parse_songsterr_measures(track_data, initial_bpm=120.0)
        
        # Extract list of available drum tracks
        available_tracks = []
        for idx, track in enumerate(tracks):
            track_name = str(track.get("name", "")).lower()
            instrument = str(track.get("instrument", "")).lower()
            if "drum" in track_name or "drum" in instrument or "percussion" in track_name:
                available_tracks.append({
                    "index": idx,
                    "name": track.get("name") or track.get("instrument") or f"Track {idx}"
                })
                
        print(f"[✓] Successfully parsed {len(notes)} drum notes from Songsterr CDN.")
        return notes, song_bpm, f"{song_title} by {song_artist}", available_tracks, drum_track_idx, song_id, revision_id, image_hash
        
    except Exception as e:
        print("[!] Error in Songsterr pipeline:", e)
        raise e

def parse_songsterr_measures(track_data, initial_bpm=120.0):
    measures = track_data.get("measures", [])
    automations = track_data.get("automations", {}).get("tempo", [])
    automations.sort(key=lambda x: (x["measure"], x["position"]))
    
    song_bpm = initial_bpm
    if len(automations) > 0:
        song_bpm = float(automations[0]["bpm"])
        
    def get_tempo_at(m_idx, pos):
        active_bpm = song_bpm
        for auto in automations:
            if auto["measure"] < m_idx:
                active_bpm = float(auto["bpm"])
            elif auto["measure"] == m_idx and auto["position"] <= pos:
                active_bpm = float(auto["bpm"])
            else:
                break
        return active_bpm
        
    notes = []
    accumulated_time = 0.0
    current_sig = [4, 4]
    seen_notes = set()
    
    for m_idx, measure in enumerate(measures):
        if "signature" in measure:
            current_sig = measure["signature"]
            
        measure_len_whole = current_sig[0] / current_sig[1]
        
        # Check dynamic tempo changes inside the measure
        measure_autos = [a for a in automations if a["measure"] == m_idx and 0 < a["position"] < measure_len_whole]
        measure_autos.sort(key=lambda x: x["position"])
        
        measure_duration = 0.0
        curr_pos = 0.0
        curr_bpm = get_tempo_at(m_idx, 0.0)
        
        for auto in measure_autos:
            segment_len = auto["position"] - curr_pos
            measure_duration += segment_len * (240.0 / curr_bpm)
            curr_pos = auto["position"]
            curr_bpm = float(auto["bpm"])
            
        segment_len = measure_len_whole - curr_pos
        measure_duration += segment_len * (240.0 / curr_bpm)
        
        measure_start_time = accumulated_time
        
        for voice_idx, voice in enumerate(measure.get("voices", [])):
            beat_pos_whole = 0.0
            for beat_idx, beat in enumerate(voice.get("beats", [])):
                beat_duration = beat["duration"][0] / beat["duration"][1]
                
                # Integrate time offset
                beat_time_offset = 0.0
                curr_p = 0.0
                curr_b = get_tempo_at(m_idx, 0.0)
                
                for auto in measure_autos:
                    if auto["position"] < beat_pos_whole:
                        seg = auto["position"] - curr_p
                        beat_time_offset += seg * (240.0 / curr_b)
                        curr_p = auto["position"]
                        curr_b = float(auto["bpm"])
                    else:
                        break
                        
                seg = beat_pos_whole - curr_p
                beat_time_offset += seg * (240.0 / curr_b)
                
                absolute_beat_time = measure_start_time + beat_time_offset
                
                for note in beat.get("notes", []):
                    fret = note.get("fret")
                    if fret is not None:
                        midi_note = fret
                        if fret in [91, 87]:
                            midi_note = 38
                            
                        pad_info = ALESIS_NITRO_MAP.get(midi_note, None)
                        if not pad_info:
                            # Basic fallbacks
                            if midi_note in [35, 36]: pad_info = ALESIS_NITRO_MAP[36]
                            elif midi_note in [37, 38, 40]: pad_info = ALESIS_NITRO_MAP[38]
                            elif midi_note in [42, 44, 46]: pad_info = ALESIS_NITRO_MAP[42]
                            elif midi_note in [47, 48]: pad_info = ALESIS_NITRO_MAP[48]
                            elif midi_note in [45]: pad_info = ALESIS_NITRO_MAP[45]
                            elif midi_note in [41, 43]: pad_info = ALESIS_NITRO_MAP[43]
                            elif midi_note in [49, 52, 55, 57]: pad_info = ALESIS_NITRO_MAP[49]
                            elif midi_note in [51, 53, 59]: pad_info = ALESIS_NITRO_MAP[51]
                            
                        if pad_info:
                            # Prevent duplicate notes at same timestamp and midi note
                            note_key = (round(absolute_beat_time, 3), midi_note)
                            if note_key in seen_notes:
                                continue
                            seen_notes.add(note_key)
                            
                            notes.append({
                                "id": len(notes) + 1,
                                "timestamp_sec": round(absolute_beat_time, 3),
                                "timestamp_ms": round(absolute_beat_time * 1000.0, 2),
                                "midi_note": midi_note,
                                "pad_code": pad_info["code"],
                                "pad_name": pad_info["name"],
                                "velocity": 95,
                                "stave_line": pad_info["line"],
                                "color": pad_info["color"]
                            })
                            
                beat_pos_whole += beat_duration
        accumulated_time += measure_duration
        
    notes.sort(key=lambda x: x["timestamp_sec"])
    for i, n in enumerate(notes):
        n["id"] = i + 1
        
    return notes, song_bpm

def auto_find_and_parse_score(filename_or_title, dest_folder):
    """
    Exposes a unified interface to search, download and parse Songsterr tab directly.
    """
    raw_notes, song_bpm, song_title, available_tracks, selected_track_idx, song_id, revision_id, image_hash = scrape_songsterr_score(filename_or_title)
    
    return {
        "success": True,
        "notes": raw_notes,
        "bpm": song_bpm,
        "title": song_title,
        "available_tracks": available_tracks,
        "selected_track_index": selected_track_idx,
        "song_id": song_id,
        "revision_id": revision_id,
        "image_hash": image_hash,
        "source": "Official Songsterr Tab (Playwright CDN)"
    }
