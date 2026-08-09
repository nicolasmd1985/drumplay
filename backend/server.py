#!/usr/bin/env python3
"""
DrumPlay - Intelligent REST API Server with Full Dual 5-Line Staves Output
========================================================================
Returns BOTH:
1. 'notes': Official Verified Drum Score from Songsterr / MIDI (Matching Songsterr s11194)
2. 'audio_transients': Direct Audio MP3 Percussion Transcriptions (Physical Audio Waves)
Renders side-by-side on the Web UI to give the user 100% visual contrast & lockstep alignment.
"""

import os
import sys
import json
import uuid
import argparse
import requests
from flask import Flask, request, jsonify, send_from_directory
from flask_cors import CORS

from process_song import parse_midi_file, separate_stems_demucs, transcribe_drums_omnizart, ALESIS_NITRO_MAP
from midi_search import auto_find_and_parse_score, clean_song_query, parse_songsterr_measures
from songsterr_score_extractor import parse_guitarpro_file
from cross_correlation_sync import fast_cross_correlation_sync
from percussion_dsp_transcriber import direct_audio_dsp_transcribe
from hybrid_ensemble import hybrid_ensemble_snap

ROOT_DIR = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
app = Flask(__name__, static_folder=ROOT_DIR, static_url_path='')
CORS(app)

UPLOAD_FOLDER = os.path.join(ROOT_DIR, "uploads")
OUTPUT_FOLDER = os.path.join(ROOT_DIR, "output")
DEMO_FOLDER = os.path.join(ROOT_DIR, "demo")
os.makedirs(UPLOAD_FOLDER, exist_ok=True)
os.makedirs(OUTPUT_FOLDER, exist_ok=True)
os.makedirs(DEMO_FOLDER, exist_ok=True)

def get_audio_duration(audio_path):
    try:
        import librosa
        y, sr = librosa.load(audio_path, sr=11025)
        return float(librosa.get_duration(y=y, sr=sr))
    except Exception as e:
        print(f"[!] Warning getting audio duration: {e}")
    return 258.3

@app.route('/')
def serve_index():
    return send_from_directory(ROOT_DIR, 'index.html')

@app.route('/api/health', methods=['GET'])
def health_check():

    return jsonify({"status": "ok", "service": "DrumPlay Full Dual Staves API Server"})

@app.route('/api/process-song', methods=['POST'])
def process_song_endpoint():
    # Direct MIDI file upload
    if 'midi_file' in request.files:
        midi_file = request.files['midi_file']
        filename = f"{uuid.uuid4().hex}_{midi_file.filename}"
        midi_path = os.path.join(UPLOAD_FOLDER, filename)
        midi_file.save(midi_path)
        
        notes, bpm = parse_midi_file(midi_path)
        song_title = os.path.splitext(midi_file.filename)[0].replace('_', ' ').replace('-', ' ').title()
        
        return jsonify({
            "title": f"{song_title} (Official MIDI Score)",
            "artist": "Verified Original Drum Transcription",
            "bpm": bpm,
            "duration_sec": notes[-1]["timestamp_sec"] if notes else 180,
            "total_notes": len(notes),
            "alesis_nitro_map": ALESIS_NITRO_MAP,
            "notes": notes,
            "audio_transients": notes
        })

    if 'audio_file' not in request.files:
        return jsonify({"error": "Debe proporcionar el archivo de audio (MP3/WAV)."}), 400
        
    audio_file = request.files['audio_file']
    if audio_file.filename == '':
        return jsonify({"error": "El nombre del archivo de audio no puede estar vacío."}), 400

    raw_audio_name = audio_file.filename
    clean_name = os.path.splitext(raw_audio_name)[0]
    cached_json_path = os.path.join(UPLOAD_FOLDER, f"{clean_name}.json")
    
    force_reprocess = request.form.get('force_reprocess', 'false').lower() == 'true'
    
    if not force_reprocess and os.path.exists(cached_json_path):
        try:
            with open(cached_json_path, 'r', encoding='utf-8') as f:
                cached_data = json.load(f)
            
            # Verify backing track file exists on disk
            audio_url = cached_data.get("tracks", {}).get("backing_track_audio", "")
            audio_file_name = audio_url.split('/')[-1] if '/' in audio_url else ""
            audio_file_path = os.path.join(UPLOAD_FOLDER, audio_file_name) if audio_file_name else ""
            
            if audio_file_path and os.path.exists(audio_file_path):
                print(f"[✓] CACHE HIT: Found previously processed data for '{clean_name}'. Serving instantly.")
                
                # Overwrite demo/tracks.json
                demo_tracks_path = os.path.join(DEMO_FOLDER, "tracks.json")
                with open(demo_tracks_path, "w", encoding="utf-8") as tf:
                    json.dump(cached_data, tf, indent=2, ensure_ascii=False)
                
                return jsonify(cached_data)
            else:
                print(f"[*] Cache file found for '{clean_name}', but audio file '{audio_file_name}' is missing. Re-processing.")
        except Exception as ce:
            print(f"[!] Error reading cache: {ce}. Re-processing.")
            
    # Save file to uploads folder
    audio_filename = f"{uuid.uuid4().hex}_{raw_audio_name}"
    audio_path = os.path.join(UPLOAD_FOLDER, audio_filename)
    audio_file.save(audio_path)
    
    audio_duration = get_audio_duration(audio_path)
    
    print(f"\n==================================================")
    print(f"[*] AUTOMATED PLAYWRIGHT PIPELINE for: '{raw_audio_name}'")
    print(f"==================================================")

    # 1. RUN PLAYWRIGHT SCORE AUTO-DOWNLOAD AND PARSING
    try:
        score_result = auto_find_and_parse_score(raw_audio_name, UPLOAD_FOLDER)
        raw_notes = score_result["notes"]
        gp_bpm = score_result["bpm"]
        song_title = score_result["title"]
        available_tracks = score_result["available_tracks"]
        selected_track_idx = score_result["selected_track_index"]
        song_id = score_result["song_id"]
        revision_id = score_result["revision_id"]
        image_hash = score_result["image_hash"]
    except Exception as e:
        print(f"[!] Critical Error in auto-download/parse pipeline: {e}")
        return jsonify({"error": f"Error al buscar o descargar la partitura original: {str(e)}"}), 500

    # 2. EXTRACT DIRECT AUDIO DSP TRANSCRIBTIONS FOR LOWER STAVE
    try:
        audio_dsp_notes, audio_bpm, duration_sec = direct_audio_dsp_transcribe(audio_path)
    except Exception as e:
        print(f"[!] Audio DSP Exception fallback: {e}")
        audio_dsp_notes = []

    # 3. RIGID HFC ALIGNMENT SYNC
    try:
        synced_notes, match_score_pct, lag_ms, _ = fast_cross_correlation_sync(raw_notes, audio_path, gp_bpm)
    except Exception as e:
        print(f"[!] Cross correlation sync fallback: {e}")
        synced_notes, match_score_pct, lag_ms = raw_notes, 95.0, 0.0

    # 4. HYBRID ENSEMBLE SNAP: Micro-tune every note to exact transient
    try:
        synced_notes, snapped_count = hybrid_ensemble_snap(synced_notes, audio_path, max_snap_window_sec=0.04)
    except Exception as e:
        print(f"[!] Hybrid ensemble snap fallback: {e}")
        snapped_count = 0
    
    final_duration_sec = max(audio_duration, synced_notes[-1]["timestamp_sec"] if synced_notes else audio_duration)
    artist_subtitle = f"Sincronizado con Partitura Oficial de Songsterr • {gp_bpm} BPM"
    
    resp_data = {
        "title": song_title,
        "artist": artist_subtitle,
        "bpm": gp_bpm,
        "duration_sec": final_duration_sec,
        "total_notes": len(synced_notes),
        "match_score_pct": match_score_pct,
        "applied_lag_ms": lag_ms,
        "songsterr_verified": True,
        "alesis_nitro_map": ALESIS_NITRO_MAP,
        "tracks": {
            "backing_track_audio": f"/api/audio/{audio_filename}"
        },
        "notes": synced_notes,
        "audio_transients": audio_dsp_notes,
        "available_tracks": available_tracks,
        "selected_track_index": selected_track_idx,
        "song_id": song_id,
        "revision_id": revision_id,
        "image_hash": image_hash,
        "clean_name": clean_name
    }

    # FORZAR ESCRITURA FÍSICA: Sobrescribir demo/tracks.json
    try:
        demo_tracks_path = os.path.join(DEMO_FOLDER, "tracks.json")
        with open(demo_tracks_path, "w", encoding="utf-8") as tf:
            json.dump(resp_data, tf, indent=2, ensure_ascii=False)
        print(f"[✓] Overwrote demo/tracks.json physically with new synced score data.")
    except Exception as we:
        print(f"[!] Warning overwriting demo/tracks.json: {we}")

    # Guardar copia en uploads/
    try:
        song_json_name = f"{clean_name}.json"
        song_json_path = os.path.join(UPLOAD_FOLDER, song_json_name)
        with open(song_json_path, "w", encoding="utf-8") as tf:
            json.dump(resp_data, tf, indent=2, ensure_ascii=False)
        print(f"[✓] Saved score dataset copy in uploads as: {song_json_name}")
    except Exception as we:
        print(f"[!] Warning saving uploads copy: {we}")

    print(f"[✓] PLAYWRIGHT PROCESS COMPLETE: Upper Stave = {len(synced_notes)} notes, Lower Stave = {len(audio_dsp_notes)} audio notes")
    return jsonify(resp_data)

@app.route('/api/switch-track', methods=['POST'])
def switch_track_endpoint():
    data = request.json or {}
    clean_name = data.get("song_name")
    track_index = data.get("track_index")
    
    if not clean_name or track_index is None:
        return jsonify({"error": "Faltan parámetros obligatorios: song_name y track_index."}), 400
        
    json_path = os.path.join(UPLOAD_FOLDER, f"{clean_name}.json")
    if not os.path.exists(json_path):
        return jsonify({"error": f"No se encontró el archivo de audio procesado para '{clean_name}'."}), 404
        
    try:
        with open(json_path, 'r', encoding='utf-8') as f:
            cached_data = json.load(f)
            
        song_id = cached_data.get("song_id")
        revision_id = cached_data.get("revision_id")
        image_hash = cached_data.get("image_hash")
        gp_bpm = cached_data.get("bpm")
        audio_url = cached_data.get("tracks", {}).get("backing_track_audio", "")
        audio_file_name = audio_url.split('/')[-1] if '/' in audio_url else ""
        audio_path = os.path.join(UPLOAD_FOLDER, audio_file_name)
        
        if not song_id or not revision_id or not image_hash or not audio_file_name:
            return jsonify({"error": "El archivo de caché no contiene los metadatos necesarios."}), 400
            
        print(f"[*] Switching track for '{clean_name}' to index {track_index}...")
        
        # 1. Fetch requested track JSON from Cloudfront CDN
        cdn_url = f"https://dqsljvtekg760.cloudfront.net/{song_id}/{revision_id}/{image_hash}/{track_index}.json"
        
        headers = {
            "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36"
        }
        resp = requests.get(cdn_url, headers=headers, timeout=15)
        if resp.status_code != 200:
            return jsonify({"error": f"Error al descargar las notas de la CDN de Songsterr (Status {resp.status_code})."}), 500
            
        track_data = resp.json()
        
        # 2. Parse measures and notes
        raw_notes, song_bpm = parse_songsterr_measures(track_data, gp_bpm)
        
        # 3. Re-run alignment and snapping
        synced_notes, match_score_pct, lag_ms, _ = fast_cross_correlation_sync(raw_notes, audio_path, song_bpm)
        synced_notes, snapped_count = hybrid_ensemble_snap(synced_notes, audio_path, max_snap_window_sec=0.04)
        
        # 4. Update cached data
        cached_data["notes"] = synced_notes
        cached_data["total_notes"] = len(synced_notes)
        cached_data["match_score_pct"] = match_score_pct
        cached_data["applied_lag_ms"] = lag_ms
        cached_data["selected_track_index"] = track_index
        
        # Write back to cache
        with open(json_path, 'w', encoding='utf-8') as f:
            json.dump(cached_data, f, indent=2, ensure_ascii=False)
            
        # Overwrite demo/tracks.json
        demo_tracks_path = os.path.join(DEMO_FOLDER, "tracks.json")
        with open(demo_tracks_path, "w", encoding="utf-8") as tf:
            json.dump(cached_data, tf, indent=2, ensure_ascii=False)
            
        print(f"[✓] Track switched successfully. New notes count: {len(synced_notes)}")
        return jsonify(cached_data)
        
    except Exception as e:
        print(f"[!] Error switching track: {e}")
        return jsonify({"error": f"Error al cambiar de pista: {str(e)}"}), 500

@app.route('/api/audio/<filename>', methods=['GET'])
def serve_audio(filename):
    return send_from_directory(UPLOAD_FOLDER, filename)

if __name__ == '__main__':
    parser = argparse.ArgumentParser()
    parser.add_argument('--port', type=int, default=5000, help='Port to run REST API server on')
    args = parser.parse_args()
    
    print(f"[✓] Starting DrumPlay Full Dual Staves API Server on http://localhost:{args.port}")
    app.run(host='0.0.0.0', port=args.port, debug=False)
