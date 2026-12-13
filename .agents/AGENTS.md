# DrumPlay - Instructions, Architecture & Context for AI Agents 🥁

This document contains key technical context, architectural rules, verified decisions, and operational guidelines for AI coding assistants working on the **DrumPlay** repository.

---

## 1. Project Overview & Core Mission
**DrumPlay** is an interactive web platform for practicing electronic drums (specifically mapped for **Alesis Nitro Mesh** via Web MIDI API).
Users can load **local audio files** (`MP3`, `WAV`, `M4A`, `OGG`, `FLAC`), standalone drum scores (`.gp`, `.gp3`, `.gp4`, `.gp5`, `.mid`, `.json`), or **YouTube / YouTube Music links**.

The platform runs a **100% Free ($0/month), Zero-Paywall Hybrid Engine**:
1. Automatically discovers drum scores across local `scores/` library + 4 free open repositories (**GuitarProTabs**, **GProTab**, **TheGuitarLesson**, **BitMidi**) searched concurrently, with optional manual score attachment or direct Songsterr URL support.
2. Evaluates multiple candidate tabs (and GP repeat variants) in a fast **Hybrid Audio Tournament** against the real audio waveform, with smart multi-percussion track selection (automatically picking the main Drum Kit over auxiliary percussion tracks).
3. Eliminates both initial sync offset, bar-level section shifts, and progressive multi-minute drift using a **Macro-Structural Tempo-Regime Zero-Smear Scale-Stretched 2D Hough Pre-Fit + High-Stiffness Boundary-Aware Viterbi Sync Engine (`v6_macro_regime_hough`)** + conservative `±25ms` physical transient confirmation.
4. Displays the synced drum chart on a **True PAS 5-Line Scrolling Stave** (`js/score.js`), an interactive **SVG Alesis Drumkit** (`js/drumkit.js`), and an engraved **Traditional PAS Sheet Music view with live cursor** (`js/traditional_score.js`).

---

## 2. Directory Structure & Key Components

```
DrumPlay/
├── .agents/
│   └── AGENTS.md                        # AI agent memory & architecture rules (this file)
├── .github/workflows/
│   └── deploy.yml                       # GitHub Actions CI/CD (GHCR build + GCP SSH deploy)
├── backend/
│   ├── server.py                        # Flask + Gunicorn REST API server, cache & static host
│   ├── warped_sync.py                   # v6_macro_regime_hough macro-structural Hough + stiff regime Viterbi engine
│   ├── cross_correlation_sync.py        # Compatibility facade delegating to warped_multiband_sync
│   ├── hybrid_score_validator.py        # Multi-candidate audio tournament + honest validator/gap-fill
│   ├── open_score_sources.py            # Concurrent free tab search (GuitarProTabs, GProTab, TheGuitarLesson, BitMidi)
│   ├── songsterr_score_extractor.py     # PyGuitarPro (.gp3/.gp4/.gp5) parser (multi-percussion selector, repeats, voltas)
│   ├── gp7_parser.py                    # Pure-Python Guitar Pro 7/8 (.gp ZIP/GPIF XML) parser (multi-percussion selector)
│   ├── process_song.py                  # Type 0/1 MIDI drum parser (Ch 9) + unified ALESIS_NITRO_MAP
│   ├── midi_search.py                   # Songsterr REST API + video-points + SongsterrBlockedError
│   ├── youtube_loader.py                # Secure yt-dlp audio-only downloader + video_id cache
│   ├── audio_metadata.py                # 3-tier MP3 ID (ID3/Mutagen -> AcoustID -> smart filename)
│   ├── hybrid_ensemble.py               # Band peak detection + conservative ±25ms micro-snap
│   ├── percussion_dsp_transcriber.py    # Direct HPSS multi-band DSP fallback transcriber
│   ├── requirements.txt                 # Lightweight CPU production deps (no PyTorch/Demucs)
│   └── requirements-ml.txt              # Optional heavy ML deps (PyTorch/Demucs, local-only)
├── css/
│   └── styles.css                       # Responsive dark UI, modals, telemetry & PAS sheet styles
├── demo/
│   └── tracks.json                      # Last-processed / default track cache for instant startup
├── js/
│   ├── app.js                           # Master frontend orchestrator, modals, switcher & API client
│   ├── audio.js                         # Pitch-preserved HTMLAudioElement, latency & measure metronome
│   ├── midi.js                          # Web MIDI API controller (full Alesis Nitro Mesh + CC#4)
│   ├── score.js                         # PAS 5-line scrolling canvas, chord Wait Mode & measure loop
│   ├── traditional_score.js             # Engraved PAS sheet music renderer (up to 160 bars + cursor)
│   └── drumkit.js                       # Interactive SVG Alesis Nitro Mesh visualizer
├── scores/                              # Auto-saved reusable local library (.gp/.gp3-.gp5/.mid/.json)
├── uploads/                             # SHA-256 cached audio + dataset JSONs (LRU managed, gitignored)
├── output/                              # Optional cached Demucs drums.wav stems (gitignored)
├── Dockerfile                           # Lightweight Python 3.11-slim + ffmpeg + chromaprint container
├── docker-compose.yml                   # Local & production container orchestration
├── index.html                           # Main SPA entry point (cache-busted scripts `?v=5`)
└── README.md                            # General documentation
```

---

## 3. Architecture Rules & Key Decisions

### Backend Path Resolution & Cache Management (`server.py`)
- All folder paths (`UPLOAD_FOLDER`, `OUTPUT_FOLDER`, `DEMO_FOLDER`, `SCORES_FOLDER`, `demo/tracks.json`) **must** be constructed relative to `ROOT_DIR` (`os.path.join(ROOT_DIR, ...)`).
  - **Reason**: `server.py` runs inside Docker with `WORKDIR /app/backend`. Relative paths write inside `/app/backend/...`, breaking host volume mounts.
- Uploaded audio files are deduplicated by SHA-256 (`audio_<sha12>.<ext>`); YouTube audio is cached by `yt_<video_id>.<ext>`. LRU cleanup enforces `MAX_UPLOAD_CACHE_MB=250`, and temporary non-winning `free_*` candidate tabs are deleted right after each tournament.
- **GCP 1 vCPU / 958 MB RAM Protection (`server.py`, `warped_sync.py`, `Dockerfile`, `docker-compose.yml`)**:
  - `extract_multiband_percussive_onsets` processes STFT + harmonic-floor + spectral flux in bounded `2048`-frame (`~24s`) `float32/complex64` chunks via `scipy.fft.rfft(workers=1)` — slashing peak RAM from `536 MB` to **`~130 MB`** (`4.1×` reduction) even on long songs.
  - Unused `librosa` removed from `backend/requirements.txt` and `warped_sync.py`.
  - Heavy DSP/sync jobs serialize through `_HEAVY_JOB_LOCK = threading.Semaphore(1)` + `_reclaim_memory()` (`gc.collect()` + glibc `malloc_trim(0)`), keeping idle container RAM at **`~70–118 MiB`** while Gunicorn's other 3 threads continue serving static assets, cached tracks, `/api/health`, and `/api/audio/` streams without blocking.
  - `Dockerfile` and `docker-compose.yml` pin `OMP_NUM_THREADS=1`, `OPENBLAS_NUM_THREADS=1`, `MKL_NUM_THREADS=1`, `NUMEXPR_NUM_THREADS=1`, `MALLOC_ARENA_MAX=2`, `MAX_TOURNAMENT_CANDIDATES=6`, and `mem_limit: 550m` / `memswap_limit: 1024m`.
  - Tournament deduplicates parsed charts by musical fingerprint (`_chart_content_fingerprint`), filters tiny `<45%` stubs, and triggers early-stop on A+ winners (`quality >= 93.0, pearson >= 0.30, dur >= 92%, kit >= 90%`) after `>= 2` candidates (cutting tournament time from `65–81s` down to **`~5–6s`**!).
- Dataset cache files (`uploads/dataset_<song_key>.json`) include `sync_engine_ver` (currently `"v6_macro_regime_hough"`), `sync_signature`, `score_file_ref`, and `low_sync_confidence`. Cached datasets from older engine versions are automatically invalidated and upgraded on load.
- `force_reprocess` refreshes score search & sync without re-downloading an already-cached YouTube `.m4a` file. For already-loaded MP3 or YouTube tracks, `POST /api/reprocess-track` (1-click `⚡ Reprocesar (sin caché)` button) ignores both dataset cache and `scores/` to run a fresh 4-source Hybrid Tournament + `v6` sync.

### Docker Volume Mounting (`docker-compose.yml`)
- Host folders are mounted directly into `/app`:
  ```yaml
  volumes:
    - ./backend:/app/backend
    - ./uploads:/app/uploads
    - ./output:/app/output
    - ./demo:/app/demo
    - ./scores:/app/scores
    - ./js:/app/js
    - ./css:/app/css
    - ./index.html:/app/index.html
  ```
- **Reason**: Frontend (HTML/JS/CSS) edits apply immediately on browser refresh; Python backend edits apply after `docker restart drumplay-app` without rebuilding the image.

### Zero-Paywall Multi-Source Score Discovery & Songsterr Policy (`open_score_sources.py`, `midi_search.py`, `server.py`)
- **Primary automatic discovery**:
  1. Local `scores/` library match (instant reuse of previously validated or user-attached scores, preferring `.gp > .gp5 > .gp4 > .gp3`).
  2. Four free open repositories searched concurrently via `ThreadPoolExecutor` (**GuitarProTabs**, **GProTab**, **TheGuitarLesson** 50k+ WP-JSON archive, **BitMidi**) — $0/month, zero CAPTCHA, direct binary downloads verified via magic bytes (`MThd`, `PK\x03\x04`, `FICHIER GUITAR PRO v3/v4/v5`). Unsupported `.gpx` (GP6) files are cleanly rejected.
  3. Strict artist verification in `_score_candidate_title` rejects different bands sharing the same song title when `artist` is known (e.g., prevents *Katatonia - Last Resort* from entering *Papa Roach - Last Resort*'s tournament), and punctuation-cleaned fallback search terms prevent premature break on unrelated matches.
  4. Winning or user-attached scores are automatically persisted into `scores/` for instant reuse.
- **Songsterr Anti-Bot Gate (`HTTP 429 challenge_required`)**:
  - Songsterr `/api/search`, `/api/meta`, and `/api/video-points` frequently return `HTTP 429 {"error":"challenge_required"}`.
  - Detected explicitly via `SongsterrBlockedError` and surfaced cleanly in the UI. **NEVER attempt to solve, spoof, or bypass Songsterr's anti-bot challenge.**
  - Songsterr REST API is only queried when the user explicitly pastes a Songsterr URL/ID or as a last fallback when free archives return 0 valid drum tabs.

### Guitar Pro & MIDI Parsing Conventions (`songsterr_score_extractor.py`, `gp7_parser.py`, `process_song.py`)
- **Multi-Percussion Track Selection (CRITICAL for bands like Slipknot / Tool / Santana)**:
  - NEVER break on the first `isPercussionTrack`! Both `songsterr_score_extractor.py` (`_select_gp_drum_track`) and `gp7_parser.py` (`_find_drum_track_and_stave_offset`) inspect ALL percussion tracks, count mapped drum notes & unique pads (Kick +360, Snare +360, HH/Ride +240, Crash +90, Toms +80, plus density & name scoring), pick the complete main drum kit (e.g., Joey Jordison `#1` with 1,531 notes instead of Clown's auxiliary percussion track with 28 notes), and expose `available_tracks` + `selected_track_index` + `score_file_ref` so `#drumTrackSelector` and `/api/switch-track` work on local/free GP tabs too.
- **PyGuitarPro `repeatClose` convention (CRITICAL)**:
  - `h.repeatClose == -1` -> no repeat close.
  - `h.repeatClose == N (> 0)` -> repeat `N` times = **`N + 1` total plays** (`guitarpro/gp5.py` normalizes GP5 to match GP3/GP4).
- **Multi-bar Voltas (`repeatAlternative`)**: Guitar Pro sets the `repeatAlternative` bitmask only on the first measure of an alternate ending; the parser maintains `active_alt_mask` across all bars of that ending until the next ending or repeat boundary.
- **Redundant-Repeat Variant Detection (`parse_guitarpro_variants`)**: Old community GP3 tabs sometimes leave `repeatClose == 1` on a block that is immediately followed verbatim by an already-unrolled copy (e.g., *Papa Roach - Last Resort* `M5-6 == M7-8`). When detected, both `dedup_repeat` and `std_repeat` variants are entered into the Hybrid Audio Tournament so physical audio selects the true studio arrangement.
- **Clean Accent Detection**: Uses explicit GP accent effects (`accentuatedNote` / `heavyAccentuatedNote`) plus median-velocity gating (`vel >= 122 and median_vel <= 105`) so rock tabs written uniformly at `fff=127` don't clutter every normal hit with `>`.
- **Guitar Pro 7/8 (`.gp`)**: Parsed natively in pure Python (`gp7_parser.py`) from ZIP `Content/score.gpif` XML.
- **MIDI (`.mid`)**: `parse_midi_file_with_measures()` merges all tracks for a global tempo & time-signature timeline and strictly filters for GM Channel 9 percussion (`ch9_only=True`) when present.

### Drift-Free Sync Engine `v6_macro_regime_hough` & Hybrid Audio Tournament (`warped_sync.py`, `hybrid_score_validator.py`)
- **Fast Multi-Band Percussive Extraction**:
  - Decodes mono audio via `ffmpeg` at `sr=22050`, `n_fft=1024`, `hop_length=256` (`86.13 fps` = `11.6 ms/frame`).
  - Uses O(N) vectorized spectrogram harmonic-floor subtraction (`~0.15s` on 1 vCPU vs `~38s` for 2D `median_filter`) + log-compressed spectral flux across 3 drum bands: **Low/Kick** (`30–145 Hz`, NO preemphasis), **Mid/Snare+Toms** (`180–2600 Hz`), **High/Hi-Hat+Cymbals** (`4.2–10.5 kHz`).
  - Global robust normalization without destructive local AGC (preserves macro contrast between guitar intros and drum entrances).
  - Reuses precomputed audio features once across the entire tournament, sync, and note validator (`precompute_audio_features`).
- **3-Tier Sync Waterfall**:
  - Tier 1: Exact Songsterr `video-points` (when matching `video_id` is available).
  - Tier 2: Studio `video-points` curve prior + fine Viterbi.
  - Tier 3 (**Primary — `v6_macro_regime_hough`**):
    - **Stage A — Piecewise Tempo-Regime Macro-Structural Zero-Smear Scale-Stretched 2D Hough Pre-Fit**:
      - `_detect_tempo_regimes()` automatically splits multi-tempo scores at explicit BPM jumps `>= 12%` (merging `<14s` or drum-less fragments into the BPM-closest neighbor) so multi-tempo songs like *Run to the Hills* (`120 -> 170/180 BPM`) fit each regime independently and absorb ±1–2 bar community-tab discrepancies cleanly across the final 1–2 boundary bars via `_stitch_regime_boundary()` without distorting adjacent verses or choruses.
      - `_fit_hough_segment()` linearly resamples the 3-band score envelope across `±7.5%` (`0.5%` steps, 31 scales) to eliminate intra-window BPM smear completely, blends `80%` dilated `tanh(c / 0.35)` transient correlation with `20%` whole-regime `0.40s`-smoothed macro structural correlation (`_macro_downsample_bands` + `_macro_corr_for_lags`, `~0.4ms` FFT) to break ±1/±2-bar periodic groove ties, adds a regime-median break-quietness bonus (`reg_med_en`) at tempo boundaries preceded by a rest, adds a gentle trailing-silence overshoot guard (`audio_active_end_sec`), re-scores top-3 distinct coarse seeds (+ `0%` anchor) on undilated correlation with interpolated per-lag causal bounds (`entry_t >= -0.12s`), and blocks dead-silence starts or bar-1 skips (`short_win` max check).
    - **Stage B — High-Stiffness Anti-Alias Tempo-Boundary-Aware Viterbi (`6s/3s` + `4.5s/2.25s`)**:
      - Pass 1 runs `6.0s` windows / `3.0s` step over a `±2.2s` corridor with **high in-regime quadratic stiffness (`stiffness = 24.0`, `max_rubato = ±6.5%`)** that tracks genuine analog human rubato (`±2–3%`) smoothly while blocking 1-beat alias hops. Windows are partitioned strictly per regime with relaxed transitions across explicit tempo boundaries & silent breaks and zero cross-boundary smoothing.
      - Pass 2 runs a fine `4.5s/2.25s`, `±0.22s`, `stiffness = 26.0` micro-drift polish pass to eliminate residual 20–60ms rubato drift without hopping a beat, accepted only if un-snapped `mean_pearson_corr` strictly improves.
- **Sync Verification Rule (CRITICAL)**: Always audit sync accuracy on **UN-SNAPPED** warped notes (`_reposition_notes_from_measures`) AND verify bar-level macro section landmarks (choruses, tom fills, breaks, endings) — auditing post-`±25ms`-micro-snapped notes masks real drift, and `±300ms` beat-phase checks alone can miss ±1/±2-bar repetitive groove shifts!
- **Hybrid Tournament Scoring (`run_hybrid_candidate_tournament`)**:
  - Deduplicates downloaded files by **SHA-256 content hash** (not filename, so cross-site mirror copies never waste tournament slots), testing up to **9 unique valid drum files** (up to 4 GP per source, 2 BitMidi, plus GP repeat variants).
  - Weighted score: `35%` post-warp multi-band Pearson correlation (`mean_pearson_corr * 300`) + `30%` honest onset match (`±45ms`) + `20%` symmetric duration match + `15%` drum kit richness, minus end-overshoot, extreme-tempo, and sparse-stub-track (`<55 notes/min`) penalties.
  - Exposes `low_sync_confidence` (`mean_pearson_corr < 0.08` or IA gap-fill notes exceed original notes).
- **Post-Warp Hybrid Validation (`validate_and_enhance_with_audio`)**:
  - Marks every note `audio_confirmed`, weights `confirmed_pct` by `orig_total / total_notes` so sparse stub tracks augmented with IA gap-fill never falsely show `100%`, applies conservative `±25ms` micro-snap (updating `measure_frac`), and conservatively fills only unmistakable missing-drum gaps (`>= 7.5s` internal / `>= 8.0s` outro where Kick+Snare+Cymbals all fire strongly).
- **Demucs CPU Bypass**: Live Demucs PyTorch separation remains disabled by default (`ENABLE_DEMUCS=false`) to stay within GCP `1 vCPU / 958 MB RAM` limits. Cached `output/htdemucs/<track>/drums.wav` stems are automatically used if present locally.

### YouTube Audio Extraction (`youtube_loader.py`)
- Strict YouTube / YouTube Music domain & 11-character `video_id` validation, `MAX_YOUTUBE_DURATION_SEC=720` cap, audio-only download (`bestaudio[ext=m4a]/bestaudio/best`) with automatic fallback to standard HLS (`bestaudio[protocol^=m3u8]`) + zero-CPU `-c:a copy` remux to `.m4a` when a CDN DASH stream (`itag 140`) returns HTTP 403 (e.g. *Nirvana - Lithium*).
- Do **not** hardcode outdated `extractor_args: {"youtube": {"player_client": [...]}}` overrides — let `yt-dlp` use its built-in working client selection. Supports optional `YOUTUBE_COOKIES_FILE` env var if YouTube rate-limits a cloud IP.

### Unified PAS 5-Line Notation, Pad Colors & Alesis Nitro Mesh Mapping
- Unified across `process_song.py`, `midi_search.py`, `js/score.js`, `js/traditional_score.js`, `js/midi.js`, and `js/drumkit.js`:
  - `CRASH` (`49, 52, 55, 57`): line `-1.0` | `#06B6D4` (Cyan) | label `CR`
  - `HH_CLOSED` (`42`) / `HH_OPEN` (`46, 23`): line `-0.5` | `#3B82F6` / `#60A5FA` (Blue) | labels `HH` / `O`
  - `RIDE` (`51, 53, 59`): line `0.0` | `#EC4899` (Pink/Magenta) | label `RD`
  - `TOM1` (`48, 50`): line `0.5` | `#F59E0B` (Amber Orange) | label `T1`
  - `TOM2` (`45, 47`): line `1.0` | `#EAB308` (Yellow) | label `T2`
  - `SNARE` (`38`) / `SNARE_RIM` (`40`) / `SNARE_XSTICK` (`37`): line `1.5` | `#EF4444` / `#F87171` / `#FB7185` (Red) | labels `S` / `X`
  - `TOM3` (`43, 41`): line `2.5` | `#A855F7` (Vibrant Purple) | label `T3`
  - `KICK` (`36, 35`): line `3.5` | `#10B981` (Emerald Green) | label `K`
  - `HH_PEDAL` (`44, 21`): line `4.5` | `#2563EB` (Deep Blue) | label `HP`
- `js/midi.js` tracks `CC#4` continuous Hi-Hat pedal state and guards keyboard shortcuts against focused inputs/selects/modals.

### Frontend Audio, 60FPS Performance, Sync Offset Hygiene & API Binding (`js/audio.js`, `js/app.js`, `js/score.js`, `js/traditional_score.js`, `js/drumkit.js`)
- `js/audio.js`: Uses `HTMLAudioElement` with `preservesPitch = true` (50%/75%/90%/125% speed without pitch shift or seek jump), 60FPS sub-frame clock interpolation, `outputLatency` + persistent `drumplay_hw_latency_ms` compensation, dynamic measure-aware metronome, and 4-beat count-in.
- **Low-CPU 60FPS Rendering Rules (CRITICAL on Linux Chrome)**:
  - `js/traditional_score.js`: Static engraved `<svg>` (`contain: layout style paint`) is NEVER mutated at 60 FPS; the live playhead cursor & active measure highlight are GPU-composited HTML overlay `<div>`s positioned via `transform: translate3d(...)` and gated by `IntersectionObserver` when scrolled off-screen.
  - `js/score.js`: Binary search (`_findFirstNoteIndex`) limits per-frame drawing & approaching-note lookup to `O(log N + K)` visible notes; avoids software Canvas2D `ctx.shadowBlur` (uses cheap translucent halo strokes) and caches `impactGradient` on resize.
  - `js/drumkit.js`: Diff-checks `lastGuideKey` so SVG `.classList` is mutated only when the approaching pad set actually changes.
  - `js/app.js`: `gameLoop()` is idle-gated via `needsRender` (`markDirty()`) so paused tabs use ~0% CPU, and throttles HUD text/progress DOM writes.
- **Per-song sync offset scoping (`js/app.js`)**: Stored under `drumplay_song_offset_<song_key>__<sync_signature>` so newly re-synced or switched scores automatically start at `0 ms` instead of inheriting stale manual offsets from previous versions.
- **Dynamic `backendBase` (`js/app.js`)**:
  ```javascript
  const pathPrefix = window.location.pathname.startsWith('/drumplay') ? '/drumplay' : '';
  const backendBase = (window.location.origin && window.location.origin.startsWith('http'))
    ? `${window.location.origin}${pathPrefix}`
    : `http://${window.location.hostname}:5000`;
  ```
  Supports local `:5000`, reverse proxy `/drumplay/`, and subdomain `drumplay.nicolasmahecha.com`.
- **Nginx Reverse Proxy (`/etc/nginx/sites-available/nicolasmahecha`)**: Requires `client_max_body_size 100M;` and `proxy_read_timeout 300s;` inside `location /drumplay/`.

---

## 4. REST API Endpoints (`backend/server.py`)
- `GET  /api/health` — Service health & capability flags (`warped_viterbi_sync`, `youtube_download`, `gp7_native_parser`, `guitarpro_parser`, `id3_mutagen`, `acoustid_fingerprint`).
- `POST /api/process-song` — Upload MP3/WAV/M4A/OGG (+ optional `score_file`, `score_query`, `force_reprocess`) or standalone MIDI/GP.
- `POST /api/process-youtube` — JSON or multipart (`url`, optional `score_file`, `score_query`, `force_reprocess`) -> `yt-dlp` -> Hybrid Tournament -> `v6_macro_regime_hough` Sync.
- `GET  /api/local-scores` — Lists reusable scores saved in `scores/` and `demo/`.
- `GET  /api/search-scores?q=...` — Searches 4 free open repositories concurrently (or direct Songsterr URL if pasted).
- `POST /api/switch-score` — Swaps to a selected free candidate, local library score, or Songsterr ID on the currently loaded audio track.
- `POST /api/reprocess-track` — Force-reprocesses the currently loaded MP3 or YouTube track from scratch (ignoring both dataset cache and saved `scores/`).
- `POST /api/upload-score-for-track` — Attaches a local `.gp/.gp3/.gp4/.gp5/.mid/.json` file to the currently loaded audio track.
- `POST /api/switch-track` — Switches between multiple drum/percussion tracks inside either a local/free Guitar Pro tab (`score_file_ref`) or a Songsterr tab.
- `GET  /api/tracks/<song_key>` — Fetches cached dataset JSON by `song_key`.
- `GET  /api/audio/<filename>` — Streams cached/uploaded backing audio (with HTTP Range support).

---

## 5. Production & CI/CD Pipeline
- **Container Image**: `Dockerfile` based on `python:3.11-slim` with `ffmpeg`, `libsndfile1`, `libchromaprint-tools`, Gunicorn (1 worker, 4 threads, 300s timeout).
- **Container Registry**: `ghcr.io/nicolasmd1985/drumplay:latest` (built & pushed by `.github/workflows/deploy.yml` on push to `master`/`main`).
- **GCP Server**: `35.255.35.187` (single vCPU / ~958 MB RAM; SSH helper script at `connect_gcp.sh`).
- **Deployment Strategy**: SSH logs into GHCR -> `docker compose pull` -> `docker compose up -d --remove-orphans --no-build` -> verifies `/api/health` -> prunes unused containers/images.
- **Nginx Reverse Proxy**:
  - `https://nicolasmahecha.com/drumplay/` -> `http://localhost:5000/`
  - `http://drumplay.nicolasmahecha.com` -> `http://localhost:5000/`

---

## 6. Verified Benchmarks & Pending Next Steps

### Verified Live Performance (`v6_macro_regime_hough` on local `drumplay-app` with `550m` cap, manual offset = `0 ms`, STRICTLY UN-SNAPPED 5s/10s-window audit)
- **Nirvana - Lithium** (YouTube `pkcJEvMcnEg`, HLS fallback): `GuitarProTabs (.gp3)`, `1,424` notes (`0` IA), **`98.0%` audio-confirmed**, **`Pearson = +0.474`**, tournament `5.99s`, **`0/50` bad 5s windows (`[0,0,...,0]`, `med = 0 ms`, `p90 = 0 ms`)**.
- **The Offspring - The Kids Aren't Alright** (YouTube `7iNbnineUCI`): `BitMidi (.mid)`, `1,219` notes (`0` IA), **`97.7%` audio-confirmed**, **`Pearson = +0.412`**, **`0/33` bad 5s windows (`med = 0 ms`, `p90 = 0 ms`)**.
- **System Of A Down - Chop Suey!** (YouTube `CSvFpBOe8eY`): `TheGuitarLesson (.gp4)`, `1,120` notes (`0` IA), **`95.8%` audio-confirmed**, **`Pearson = +0.378`**, tournament **`4.84s`** (down from `81.0s`), **`0/38` bad 5s windows (`med = 0 ms`, `p90 = 0 ms`)**.
- **Papa Roach - Between Angels And Insects** (YouTube `H2jCbXiEQI4`): `TheGuitarLesson (.gp3)`, `1,121` notes (`0` IA), **`94.2%` audio-confirmed**, **`Pearson = +0.326`**, **`0/39` bad 5s windows (`med = 0 ms`, `p90 = 0 ms`)**.
- **Papa Roach - Last Resort** (YouTube `j0lSpNtjPM8`): `TheGuitarLesson (.gp4)`, `1,123` notes (`0` IA), **`97.8%` audio-confirmed**, **`Pearson = +0.325`**, **`0/38` bad 5s windows (`med = 0 ms`, `p90 = 0 ms`)**.
- **Korn - Somebody Someone** (YouTube `FBEE-t-uyI0`, 3 tempo regimes): `TheGuitarLesson (.gp3)`, `1,393` notes (`0` IA), **`92.0%` audio-confirmed**, **`Pearson = +0.281`**, `med = 0 ms`, `p90 = 0 ms` (`1/44` 5s windows).
- **Iron Maiden - Run to the Hills** (YouTube `86URGgqONvA`, 1982 analog no-click multi-tempo `117 -> 175 BPM`): `GProTab (.gp4)`, 155 measures, **2,913 notes** (`0` IA), `79.0%` audio-confirmed, `Pearson = +0.277`, `1.74s` sync, Peak RSS **`130.5 MB`** (down from `536.4 MB`), **EXACT studio section lock** (`M1 = 0.26s`, `M25 = 47.30s`, `M40 = 68.10s`, `M76 = 117.52s`, `M116 = 172.24s`, `M154 = 224.89s`).
- **Iron Maiden - The Trooper** (YouTube `X4bgXH3sJ2Q`): `GProTab (.gp3)`, `1,577` notes (`0` IA), **`96.8%` audio-confirmed**, **`Pearson = +0.365`**, `med = 0 ms`, `p90 = 0 ms` (`1/50` 5s windows).
- **Slipknot - Spit It Out** (MP3 `audio_780604802018.mp3`, verified via `POST /api/reprocess-track`): `GuitarProTabs (.gp5)` — auto-selected Track `#1 'Joey Jordison'` (`1,531` notes, `0` IA), `93.5%` audio-confirmed, `Pearson = +0.207`, `med = 0 ms`, `p90 = 9 ms`.
- **Korn - Blind** (YouTube `SGK00Q7xx-s`): `.gp3` `[std_repeat]`, `1,580` notes, auto-detected **`+6.25s`** official video intro offset, `Pearson = +0.223`, `med = 0 ms`.

### Backlog / Next Work When Resuming
- Test additional diverse songs (odd time signatures like `7/8` / `6/8`, slow ballads, tempo-changing metal/prog tracks, live YouTube versions) and refine edge cases if any appear.
- Practice UX & Alesis Nitro Mesh testing (Wait Mode chords, measure looping, count-in, hardware latency calibration, mobile/tablet layout if desired).
- Optional production hardening before GCP deploy: ensure `scores/` folder persists on GCP, verify `yt-dlp` on GCP IP (configure `YOUTUBE_COOKIES_FILE` if YouTube challenges GCP datacenter IPs), optionally configure `ACOUSTID_API_KEY`.
- Review `git status` / `git diff`, commit clean changes, and push to trigger GHCR + GCP deployment when the user decides to ship.

---

## 7. Verification Commands

```bash
# Check local Python and JS syntax
python3 -m py_compile backend/*.py
node --check js/*.js

# Restart running container after Python edits (volumes are mounted)
docker restart drumplay-app

# Full local rebuild (only needed after Dockerfile / requirements.txt changes)
docker compose down --remove-orphans && docker compose up -d --build

# Verify container health endpoint
curl -i http://localhost:5000/api/health

# Verify live YouTube hybrid sync pipeline
curl -s -X POST http://localhost:5000/api/process-youtube \
  -H "Content-Type: application/json" \
  -d '{"url":"https://www.youtube.com/watch?v=j0lSpNtjPM8","force_reprocess":false}' | \
  python3 -c 'import sys,json; d=json.load(sys.stdin); print(d["title"], d["score_source"], d["sync_engine_ver"], "match:", d["match_score_pct"], "lag_ms:", d["applied_lag_ms"], "measures:", len(d["measures"]))'
```
