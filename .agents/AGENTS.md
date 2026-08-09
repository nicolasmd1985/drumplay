# DrumPlay - Instructions, Architecture & Context for AI Agents 🥁

This document contains key technical context, architectural rules, and operational guidelines for AI coding assistants working on the **DrumPlay** repository.

---

## 1. Project Overview & Core Mission
**DrumPlay** is an interactive web platform for electronic drums (specifically mapped for Alesis Nitro Mesh).
It features a **Dual 5-Line Staves** score display:
1. **Upper Stave**: Official drum score parsed directly from Songsterr REST API / MIDI.
2. **Lower Stave**: Direct Audio DSP percussion transients extracted from audio files (MP3/WAV).

The system aligns the official score to physical audio waves using HFC cross-correlation alignment and hybrid ensemble snapping (40ms micro-tune window).

---

## 2. Directory Structure & Key Components

```
DrumPlay/
├── .agents/
│   └── AGENTS.md                  # AI agent memory & guidelines (this file)
├── .github/workflows/
│   └── deploy.yml                 # GitHub Actions CI/CD (GHCR build + GCP deployment)
├── backend/
│   ├── server.py                  # Flask + Gunicorn REST API server & static file host
│   ├── midi_search.py            # Songsterr REST API scraper & CDN score downloader
│   ├── cross_correlation_sync.py # Rigid HFC audio-to-score alignment engine
│   ├── hybrid_ensemble.py        # Micro-tune transient snap engine (40ms window)
│   ├── percussion_dsp_transcriber.py # Audio DSP transient extraction engine
│   ├── process_song.py            # MIDI parsing & Demucs/Omnizart integrations
│   └── requirements.txt           # Python dependencies (PyTorch CPU optimized)
├── demo/
│   └── tracks.json                # Pre-rendered dataset cache for instant load
├── js/
│   ├── app.js                     # Master frontend orchestrator & dynamic API client
│   ├── audio.js                   # Web Audio API engine
│   ├── score_canvas.js            # HTML5 Canvas scrolling drum stave renderer
│   ├── traditional_score.js       # Traditional score renderer
│   └── drumkit.js                 # Interactive SVG Drumkit visualizer
├── Dockerfile                     # CPU-optimized Python 3.10 deployment container
├── docker-compose.yml             # Local & production container orchestration
├── index.html                     # Main application entry point
└── README.md                      # General documentation
```

---

## 3. Architecture Rules & Key Decisions

### Backend Path Resolution (`server.py`)
- All folder paths (`UPLOAD_FOLDER`, `OUTPUT_FOLDER`, `DEMO_FOLDER`, `demo/tracks.json`) **must** be constructed relative to `ROOT_DIR` (`os.path.join(ROOT_DIR, ...)`).
- **Reason**: `server.py` runs inside Docker with `WORKDIR /app/backend`. Using relative paths like `os.path.abspath("uploads")` causes files to be written inside `/app/backend/uploads` instead of `/app/uploads`, breaking host volume mounts (`./uploads:/app/uploads`).

### Backend Volume Mounting (`docker-compose.yml`)
- The host `./backend` directory is mounted to `/app/backend` in `docker-compose.yml`:
  ```yaml
  volumes:
    - ./backend:/app/backend
    - ./uploads:/app/uploads
    - ./output:/app/output
    - ./demo:/app/demo
  ```
- **Reason**: Ensures code edits on the host OS take effect immediately inside the running container without requiring time-consuming Docker image rebuilds.

### Songsterr Tab Extraction (`midi_search.py`)
- Direct REST API queries are used for tab metadata:
  - Search: `https://www.songsterr.com/api/search?pattern={query}` (Returns `{"records": [...]}`).
  - Metadata: `https://www.songsterr.com/api/meta/{song_id}` (Returns `revisionId`, `image` hash, `tracks`).
  - CDN JSON: `https://dqsljvtekg760.cloudfront.net/{song_id}/{revision_id}/{image_hash}/{track_idx}.json`.
- **Reason**: Playwright/headless Chromium and HTML web scraping are blocked or slow in headless Docker slim containers. Direct REST API calls fetch tab JSONs in <1s with 100% reliability.

### Demucs CPU Separation Bypass (`cross_correlation_sync.py`)
- Live Demucs PyTorch stem separation is disabled by default (`ENABLE_DEMUCS` env var defaults to `false`) for web API endpoints.
- **Reason**: Running Demucs PyTorch CPU neural network on low-resource single-vCPU servers (e.g. 958MB GCP VM) causes 950% CPU lockups, 18-minute timeouts, and OOM `SIGKILL 9` crashes. Audio DSP spectral analysis is used directly for instant 1.2s response time.

### Frontend API URL Binding (`js/app.js`)
- `backendBase` is bound dynamically with path prefix awareness:
  ```javascript
  const pathPrefix = window.location.pathname.startsWith('/drumplay') ? '/drumplay' : '';
  const backendBase = (window.location.origin && window.location.origin.startsWith('http')) 
    ? `${window.location.origin}${pathPrefix}` 
    : 'http://' + window.location.hostname + ':5000';
  ```
- **Reason**: Supports local execution (`:5000`), reverse proxy paths (`https://nicolasmahecha.com/drumplay/`), and subdomains (`drumplay.nicolasmahecha.com`) without hardcoding host, port, or path.

### Nginx Reverse Proxy Upload Limits
- Nginx configuration on GCP (`/etc/nginx/sites-available/nicolasmahecha`) includes `client_max_body_size 100M;` inside `location /drumplay/`.
- **Reason**: Prevents Nginx HTTP 413 (Request Entity Too Large) errors on audio file uploads over 1MB.

---

## 4. Production & CI/CD Pipeline

- **Container Registry**: Images are pre-built on GitHub Actions and pushed to GHCR: `ghcr.io/nicolasmd1985/drumplay:latest`.
- **GCP Server**: `35.255.35.187`
- **Deployment Strategy**:
  - The SSH deployment step logs in to GHCR on GCP (`docker login ghcr.io`).
  - Runs `docker compose pull` & `docker compose up -d --remove-orphans --no-build`.
  - Runs post-deploy cleanup: `docker container prune -f` and `docker image prune -f`.
- **Nginx Reverse Proxy**:
  - `https://nicolasmahecha.com/drumplay/` -> `http://localhost:5000/`
  - `http://drumplay.nicolasmahecha.com` -> `http://localhost:5000/`

---

## 5. Verification Commands

```bash
# Test local Python syntax
python3 -m py_compile backend/*.py

# Run local Docker container
docker-compose down --volumes --remove-orphans && docker-compose up -d --build

# Verify container health endpoint
curl -i http://localhost:5000/api/health

# Verify score scraper in running container
docker exec drumplay-app python3 -c '
from midi_search import scrape_songsterr_score
res = scrape_songsterr_score("Korn - Blind")
print("Notes count:", len(res[0]))
'
```
