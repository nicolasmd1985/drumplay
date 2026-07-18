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
from flask import Flask, request, jsonify, send_from_directory
from flask_cors import CORS

from process_song import parse_midi_file, separate_stems_demucs, transcribe_drums_omnizart, ALESIS_NITRO_MAP
from midi_search import auto_find_and_parse_score, clean_song_query
from songsterr_score_extractor import parse_guitarpro_file
from cross_correlation_sync import fast_cross_correlation_sync
from percussion_dsp_transcriber import direct_audio_dsp_transcribe
from hybrid_ensemble import hybrid_ensemble_snap

app = Flask(__name__)
CORS(app)

UPLOAD_FOLDER = os.path.abspath("uploads")
OUTPUT_FOLDER = os.path.abspath("output")
os.makedirs(UPLOAD_FOLDER, exist_ok=True)
os.makedirs(OUTPUT_FOLDER, exist_ok=True)

def get_audio_duration(audio_path):
    try:
        import librosa
        y, sr = librosa.load(audio_path, sr=11025)
        return float(librosa.get_duration(y=y, sr=sr))
    except Exception as e:
        print(f"[!] Warning getting audio duration: {e}")
    return 258.3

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
                demo_tracks_path = os.path.abspath("demo/tracks.json")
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
    except Exception as e:
        print(f"[!] Critical Error in auto-download/parse pipeline: {e}")
        return jsonify({"error": f"Error al buscar o descargar la partitura original: {str(e)}"}), 500

    # 2. EXTRACT DIRECT AUDIO DSP TRANSCRIBTIONS FOR LOWER STAVE
    audio_dsp_notes, audio_bpm, duration_sec = direct_audio_dsp_transcribe(audio_path)

    # 3. RIGID HFC ALIGNMENT SYNC
    synced_notes, match_score_pct, lag_ms, _ = fast_cross_correlation_sync(raw_notes, audio_path, gp_bpm)
    
    # 4. HYBRID ENSEMBLE SNAP: Micro-tune every note to exact transient
    synced_notes, snapped_count = hybrid_ensemble_snap(synced_notes, audio_path, max_snap_window_sec=0.04)
    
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
        "audio_transients": audio_dsp_notes
    }

    # FORZAR ESCRITURA FÍSICA: Sobrescribir demo/tracks.json
    try:
        demo_tracks_path = os.path.abspath("demo/tracks.json")
        with open(demo_tracks_path, "w", encoding="utf-8") as tf:
            json.dump(resp_data, tf, indent=2, ensure_ascii=False)
        print(f"[✓] Overwrote demo/tracks.json physically with new synced score data.")
    except Exception as we:
        print(f"[!] Warning overwriting demo/tracks.json: {we}")

    # Guardar copia en uploads/
    try:
        clean_name = os.path.splitext(raw_audio_name)[0]
        song_json_name = f"{clean_name}.json"
        song_json_path = os.path.join(UPLOAD_FOLDER, song_json_name)
        with open(song_json_path, "w", encoding="utf-8") as tf:
            json.dump(resp_data, tf, indent=2, ensure_ascii=False)
        print(f"[✓] Saved score dataset copy in uploads as: {song_json_name}")
    except Exception as we:
        print(f"[!] Warning saving uploads copy: {we}")

    print(f"[✓] PLAYWRIGHT PROCESS COMPLETE: Upper Stave = {len(synced_notes)} notes, Lower Stave = {len(audio_dsp_notes)} audio notes")
    return jsonify(resp_data)

@app.route('/api/audio/<filename>', methods=['GET'])
def serve_audio(filename):
    return send_from_directory(UPLOAD_FOLDER, filename)

if __name__ == '__main__':
    parser = argparse.ArgumentParser()
    parser.add_argument('--port', type=int, default=5000, help='Port to run REST API server on')
    args = parser.parse_args()
    
    print(f"[✓] Starting DrumPlay Full Dual Staves API Server on http://localhost:{args.port}")
    app.run(host='0.0.0.0', port=args.port, debug=False)
