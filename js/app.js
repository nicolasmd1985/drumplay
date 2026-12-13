/**
 * DrumPlay - Master Application Coordinator
 * ==========================================
 * Integrates Pitch-Preserved AudioEngine, Full Alesis Nitro Mesh Web MIDI Controller,
 * PAS 5-Line ScoreCanvas (warped measures + chord Wait Mode), DrumkitSVG,
 * Traditional PAS Sheet Music with Live Cursor, YouTube Loader & Score Version Switcher.
 */
document.addEventListener('DOMContentLoaded', async () => {
  // Dynamic Backend Base URL (supports :5000 local, /drumplay reverse proxy, or subdomain)
  function getBackendBase() {
    const pathPrefix = window.location.pathname.startsWith('/drumplay') ? '/drumplay' : '';
    return (window.location.origin && window.location.origin.startsWith('http'))
      ? `${window.location.origin}${pathPrefix}`
      : `http://${window.location.hostname}:5000`;
  }

  // DOM Elements
  const playPauseBtn = document.getElementById('playPauseBtn');
  const rewindBtn = document.getElementById('rewindBtn');
  const speedBtns = document.querySelectorAll('.speed-btn[data-speed]');
  const syncBtns = document.querySelectorAll('.sync-btn');
  const resetSyncBtn = document.getElementById('resetSyncBtn');
  const syncOffsetDisplay = document.getElementById('syncOffsetDisplay');
  const syncSlider = document.getElementById('syncSlider');
  const hwLatencyInput = document.getElementById('hwLatencyInput');
  const metronomeToggle = document.getElementById('metronomeToggle');
  const countInToggle = document.getElementById('countInToggle');
  const midiAudioToggle = document.getElementById('midiAudioToggle');
  const midiAudioIcon = document.getElementById('midiAudioIcon');
  const waitModeToggle = document.getElementById('waitModeToggle');
  const loopToggle = document.getElementById('loopToggle');
  const loopMeasureInputs = document.getElementById('loopMeasureInputs');
  const loopStartMeasureInput = document.getElementById('loopStartMeasure');
  const loopEndMeasureInput = document.getElementById('loopEndMeasure');
  const midiStatusBadge = document.getElementById('midiStatusBadge');
  const midiStatusText = document.getElementById('midiStatusText');
  const songTitleElem = document.getElementById('songTitle');
  const songArtistElem = document.getElementById('songArtist');
  const syncTelemetryBadge = document.getElementById('syncTelemetryBadge');
  const switchScoreBtn = document.getElementById('switchScoreBtn');
  const reprocessTrackBtn = document.getElementById('reprocessTrackBtn');
  const loadBackingBtn = document.getElementById('loadBackingBtn');
  const scoreValElem = document.getElementById('scoreVal');
  const comboValElem = document.getElementById('comboVal');
  const accuracyValElem = document.getElementById('accuracyVal');
  const feedbackOverlay = document.getElementById('feedbackOverlay');
  const timeDisplay = document.getElementById('timeDisplay');
  const progressBar = document.getElementById('progressBar');
  const progressFill = document.getElementById('progressFill');
  const toggleSheetBtn = document.getElementById('toggleSheetBtn');
  const traditionalSheetContainer = document.getElementById('traditionalSheetContainer');

  // Upload / YouTube Modal Elements
  const loadTrackBtn = document.getElementById('loadTrackBtn');
  const fileModal = document.getElementById('fileModal');
  const closeModalBtn = document.getElementById('closeModalBtn');
  const loadSongForm = document.getElementById('loadSongForm');
  const tabUploadBtn = document.getElementById('tabUploadBtn');
  const tabYoutubeBtn = document.getElementById('tabYoutubeBtn');
  const uploadTabPanel = document.getElementById('uploadTabPanel');
  const youtubeTabPanel = document.getElementById('youtubeTabPanel');
  const fileDropzone = document.getElementById('fileDropzone');
  const fileInput = document.getElementById('fileInput');
  const selectedAudioFileLabel = document.getElementById('selectedAudioFileLabel');
  const uploadScoreFileInput = document.getElementById('uploadScoreFileInput');
  const uploadScoreQueryInput = document.getElementById('uploadScoreQueryInput');
  const youtubeUrlInput = document.getElementById('youtubeUrlInput');
  const youtubeScoreFileInput = document.getElementById('youtubeScoreFileInput');
  const youtubeScoreQueryInput = document.getElementById('youtubeScoreQueryInput');
  const submitLoadModalBtn = document.getElementById('submitLoadModalBtn');
  const processingStatus = document.getElementById('processingStatus');
  const processingStatusText = document.getElementById('processingStatusText');
  const processingProgressBar = document.getElementById('processingProgressBar');
  const forceReprocessRow = document.getElementById('forceReprocessRow');
  const forceReprocessCheckbox = document.getElementById('forceReprocessCheckbox');
  const modalErrorBox = document.getElementById('modalErrorBox');

  // Assisted Human Score Banner Elements
  const assistedScoreBanner = document.getElementById('assistedScoreBanner');
  const assistedBannerTitle = document.getElementById('assistedBannerTitle');
  const openSongsterrSearchLink = document.getElementById('openSongsterrSearchLink');
  const openBitmidiSearchLink = document.getElementById('openBitmidiSearchLink');
  const inlineScoreFileInput = document.getElementById('inlineScoreFileInput');
  const inlineScoreDropText = document.getElementById('inlineScoreDropText');

  // Score Version Switcher Modal Elements
  const scoreSwitchModal = document.getElementById('scoreSwitchModal');
  const closeScoreSwitchBtn = document.getElementById('closeScoreSwitchBtn');
  const attachScoreFileInput = document.getElementById('attachScoreFileInput');
  const attachScoreSubmitBtn = document.getElementById('attachScoreSubmitBtn');
  const localScoresSection = document.getElementById('localScoresSection');
  const localScoresList = document.getElementById('localScoresList');
  const scoreSearchInput = document.getElementById('scoreSearchInput');
  const scoreSearchSubmitBtn = document.getElementById('scoreSearchSubmitBtn');
  const scoreCandidatesList = document.getElementById('scoreCandidatesList');
  const scoreSwitchErrorBox = document.getElementById('scoreSwitchErrorBox');

  // Initialize Core Subsystems
  const audio = new AudioEngine();
  const midi = new MIDIController();
  const scoreCanvas = new ScoreCanvas(document.getElementById('scoreCanvas'));
  const drumkit = new DrumkitSVG(document.getElementById('drumKitSVGContainer'));
  const traditionalScore = new TraditionalScoreRenderer(traditionalSheetContainer);

  let currentTrackData = null;
  let currentSyncOffsetMs = 0;
  let isWaitPaused = false;
  let activeModalTab = 'upload';
  let pendingUploadFile = null;
  let needsRender = true;
  let lastTimeText = '';
  let lastProgressRounded = -1;

  function markDirty() {
    needsRender = true;
  }
  window.addEventListener('resize', markDirty);

  // LocalStorage keys for persistent hardware latency, MIDI synth audio & per-song fine offset
  const LS_HW_LATENCY_KEY = 'drumplay_hw_latency_ms';
  const LS_MIDI_SYNTH_KEY = 'drumplay_midi_synth_enabled';
  const LS_SONG_OFFSET_PREFIX = 'drumplay_song_offset_';

  function loadMidiSynthPreference() {
    // Muted (OFF) by default so users hear the real song + their Alesis Nitro Mesh module cleanly
    const enabled = localStorage.getItem(LS_MIDI_SYNTH_KEY) === 'true';
    audio.setMidiSynthEnabled(enabled);
    if (midiAudioToggle) midiAudioToggle.checked = enabled;
    if (midiAudioIcon) midiAudioIcon.textContent = enabled ? '🔊' : '🔇';
  }

  function loadHardwareLatency() {
    const saved = parseInt(localStorage.getItem(LS_HW_LATENCY_KEY) || '0', 10);
    const val = isNaN(saved) ? 0 : saved;
    if (hwLatencyInput) hwLatencyInput.value = String(val);
    audio.setHardwareLatencyMs(val);
  }

  function getSongOffsetStorageKey(dataset) {
    if (!dataset) return '';
    const baseKey = dataset.song_key || dataset.clean_name || dataset.title || '';
    if (!baseKey) return '';
    // Scope per-song manual offset to `sync_signature` so a newly re-synced or switched score
    // always starts cleanly at 0ms instead of keeping a stale -1.15s/+1.95s offset!
    const sig = dataset.sync_signature || dataset.sync_engine_ver || 'legacy';
    return `${LS_SONG_OFFSET_PREFIX}${baseKey}__${sig}`;
  }

  function saveSongOffset(dataset, offsetMs) {
    const k = getSongOffsetStorageKey(dataset);
    if (!k) return;
    try {
      localStorage.setItem(k, String(offsetMs));
    } catch (e) {}
  }

  function loadSavedSongOffset(dataset) {
    const k = getSongOffsetStorageKey(dataset);
    if (!k) return 0;
    const saved = parseInt(localStorage.getItem(k) || '0', 10);
    return isNaN(saved) ? 0 : saved;
  }

  loadHardwareLatency();
  loadMidiSynthPreference();

  if (hwLatencyInput) {
    hwLatencyInput.addEventListener('change', () => {
      const ms = Math.max(-300, Math.min(500, parseInt(hwLatencyInput.value, 10) || 0));
      hwLatencyInput.value = String(ms);
      audio.setHardwareLatencyMs(ms);
      try { localStorage.setItem(LS_HW_LATENCY_KEY, String(ms)); } catch (e) {}
    });
  }

  function setPlayButtonUI(playing) {
    if (!playPauseBtn) return;
    if (playing) {
      playPauseBtn.innerHTML = `<span>❚❚</span> Pause`;
      playPauseBtn.classList.remove('btn-primary');
      playPauseBtn.classList.add('btn-accent');
    } else {
      playPauseBtn.innerHTML = `<span>▶</span> Play`;
      playPauseBtn.classList.remove('btn-accent');
      playPauseBtn.classList.add('btn-primary');
    }
  }

  audio.onEndedCallback = () => {
    setPlayButtonUI(false);
    markDirty();
  };

  audio.onCountInTick = (num) => {
    scoreCanvas.setCountInNumber(num);
    markDirty();
  };

  // 1. Setup Web MIDI Handlers
  midi.onStatusChange((connected, message) => {
    if (midiStatusBadge) {
      midiStatusBadge.classList.toggle('connected', Boolean(connected));
    }
    if (midiStatusText) midiStatusText.textContent = message;
  });

  midi.onDrumHit((hitData) => {
    audio.triggerSyntheticDrum(hitData.padCode, hitData.velocity);
    drumkit.triggerHitAnimation(hitData.padCode);
    const rating = scoreCanvas.registerUserHit(hitData);
    if (rating) showHitFeedback(rating);
    markDirty();
  });

  await midi.init();

  // Virtual On-Screen Pads
  document.querySelectorAll('.v-pad-btn').forEach(btn => {
    btn.addEventListener('click', () => midi.triggerVirtualPad(btn.dataset.pad));
  });

  // Toggle Traditional Sheet Music
  if (toggleSheetBtn && traditionalSheetContainer) {
    toggleSheetBtn.addEventListener('click', () => {
      const showing = traditionalSheetContainer.style.display === 'none';
      traditionalSheetContainer.style.display = showing ? 'block' : 'none';
      if (showing) {
        traditionalScore._refreshScale();
        markDirty();
      }
    });
  }

  // Unified Dataset Applier (used by Demo load, MP3 upload, YouTube load, Switch Score & Switch Track)
  async function applyTrackDataset(dataset, { loadAudio = true, fallbackFile = null } = {}) {
    currentTrackData = dataset;
    const songKey = dataset.song_key || dataset.clean_name || dataset.title || '';

    if (songTitleElem) songTitleElem.textContent = dataset.title || 'DrumPlay Track';
    if (songArtistElem) {
      songArtistElem.textContent = `${dataset.artist || 'Alesis Nitro Mesh'} • ${dataset.total_notes || (dataset.notes ? dataset.notes.length : 0)} notas`;
    }

    // Telemetry badge + Assisted Human Score Acquisition Banner
    if (syncTelemetryBadge) {
      if (!dataset.songsterr_verified && dataset.songsterr_blocked) {
        syncTelemetryBadge.textContent = '⚠ Songsterr pidió verificación humana (429) · Modo DSP';
        syncTelemetryBadge.className = 'telemetry-pill warn';
        syncTelemetryBadge.style.display = 'inline-block';
      } else if (dataset.fallback_notice && !dataset.songsterr_verified) {
        syncTelemetryBadge.textContent = '⚠ Modo DSP Directo';
        syncTelemetryBadge.className = 'telemetry-pill warn';
        syncTelemetryBadge.style.display = 'inline-block';
      } else if (dataset.sync_method) {
        const driftTxt = dataset.drift_compensated_ms ? ` · Deriva corregida: ${Math.round(dataset.drift_compensated_ms)}ms` : '';
        const srcTxt = dataset.score_source ? `${dataset.score_source} · ` : '';
        const hv = dataset.hybrid_validation;
        const gapTxt = (hv && hv.hybrid_added_notes > 0) ? ` · +${hv.hybrid_added_notes} notas IA` : '';
        const savedTxt = dataset.saved_to_library ? ` · Guardado en scores/` : '';
        const lowConfTxt = dataset.low_sync_confidence ? ` · Prueba otra versión en Cambiar Partitura` : '';
        syncTelemetryBadge.textContent = `${dataset.low_sync_confidence ? '⚠ ' : '✓ '}${srcTxt}Validado ${dataset.match_score_pct ?? '—'}%${driftTxt}${gapTxt}${savedTxt}${lowConfTxt}`;
        syncTelemetryBadge.className = dataset.low_sync_confidence ? 'telemetry-pill warn' : 'telemetry-pill';
        syncTelemetryBadge.style.display = 'inline-block';
      } else {
        syncTelemetryBadge.style.display = 'none';
      }
    }

    if (assistedScoreBanner) {
      const hasAudioTrack = Boolean(dataset.tracks && dataset.tracks.backing_track_audio);
      if (!dataset.songsterr_verified && hasAudioTrack) {
        const q = (dataset.query_used || dataset.clean_name || dataset.title || '').trim();
        if (assistedBannerTitle) {
          assistedBannerTitle.textContent = dataset.songsterr_blocked
            ? '⚠ Songsterr pidió verificación humana (429) — Estás viendo transcripción DSP directa'
            : `⚠ No se halló tablatura automática para "${q}" — Estás viendo transcripción DSP directa`;
        }
        if (openSongsterrSearchLink) {
          openSongsterrSearchLink.href = `https://www.songsterr.com/?pattern=${encodeURIComponent(q)}`;
        }
        if (openBitmidiSearchLink) {
          openBitmidiSearchLink.href = `https://bitmidi.com/search?q=${encodeURIComponent(q)}`;
        }
        if (inlineScoreDropText) inlineScoreDropText.textContent = '📎 Soltar / Subir .gp · .gp5 · .mid';
        assistedScoreBanner.style.display = 'flex';
      } else {
        assistedScoreBanner.style.display = 'none';
      }
    }

    // Show "Cambiar Partitura" & "Reprocesar (sin caché)" whenever an audio track is loaded in backend cache
    const hasBackendAudio = Boolean(dataset.tracks && dataset.tracks.backing_track_audio);
    if (switchScoreBtn) {
      switchScoreBtn.style.display = hasBackendAudio ? 'inline-block' : 'none';
    }
    if (reprocessTrackBtn) {
      reprocessTrackBtn.style.display = hasBackendAudio ? 'inline-block' : 'none';
    }

    // Show optional Drumless Backing Track chip if Songsterr has linked backing videos
    if (loadBackingBtn) {
      const hasBacking = Array.isArray(dataset.backing_videos) && dataset.backing_videos.length > 0;
      loadBackingBtn.style.display = hasBacking ? 'inline-block' : 'none';
    }

    // Restore per-song fine offset scoped to this sync_signature (auto-resets to 0ms on fresh sync!)
    currentSyncOffsetMs = loadSavedSongOffset(dataset);
    if (syncSlider) syncSlider.value = (currentSyncOffsetMs / 1000.0).toFixed(3);
    updateSyncDisplay(false);

    scoreCanvas.loadTrackData(dataset);
    audio.setMeasures(dataset.measures || [], dataset.bpm || 120);
    traditionalScore.renderTrack(dataset);
    updateTrackSelectorUI();

    // Update loop bounds max measure
    const maxM = Math.max(1, (dataset.measures && dataset.measures.length) || 32);
    if (loopStartMeasureInput) loopStartMeasureInput.max = String(maxM);
    if (loopEndMeasureInput) loopEndMeasureInput.max = String(maxM);
    if (loopToggle && loopToggle.checked) {
      applyMeasureLoopFromInputs();
    }

    if (loadAudio) {
      const backendBase = getBackendBase();
      if (dataset.tracks && dataset.tracks.backing_track_audio) {
        const rawUrl = dataset.tracks.backing_track_audio;
        const audioUrl = rawUrl.startsWith('http') ? rawUrl : `${backendBase}${rawUrl}`;
        await audio.loadAudioFromUrl(audioUrl);
      } else if (fallbackFile) {
        await audio.loadAudioFromFile(fallbackFile);
      } else {
        audio.clearAudio();
      }
      audio.seek(0);
    }
    markDirty();
  }

  // 2. Load Default Demo Track on Startup
  async function loadDemoTrack() {
    try {
      const resp = await fetch(`demo/tracks.json?v=${Date.now()}`);
      if (!resp.ok) return;
      const data = await resp.json();
      await applyTrackDataset(data, { loadAudio: true });
    } catch (e) {
      console.warn('Could not load demo/tracks.json:', e);
    }
  }

  function updateTrackSelectorUI() {
    const selectorContainer = document.getElementById('trackSelectorContainer');
    const trackSelector = document.getElementById('drumTrackSelector');
    if (!selectorContainer || !trackSelector) return;

    if (currentTrackData && currentTrackData.available_tracks && currentTrackData.available_tracks.length > 1) {
      trackSelector.innerHTML = '';
      currentTrackData.available_tracks.forEach(track => {
        const option = document.createElement('option');
        option.value = track.index;
        option.textContent = track.name;
        if (track.index === currentTrackData.selected_track_index) {
          option.selected = true;
        }
        trackSelector.appendChild(option);
      });
      selectorContainer.style.display = 'flex';

      trackSelector.onchange = async (e) => {
        const selectedIndex = parseInt(e.target.value, 10);
        if (isNaN(selectedIndex)) return;
        try {
          trackSelector.disabled = true;
          if (songTitleElem) songTitleElem.textContent = 'Cambiando pista de batería...';
          const resp = await fetch(`${getBackendBase()}/api/switch-track`, {
            method: 'POST',
            headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify({
              song_key: currentTrackData.song_key || '',
              song_name: currentTrackData.clean_name || currentTrackData.title || '',
              track_index: selectedIndex,
            }),
          });
          const data = await resp.json();
          if (!resp.ok) throw new Error(data.error || 'Error cambiando de pista');
          await applyTrackDataset(data, { loadAudio: false });
        } catch (err) {
          alert(`Error al cambiar de pista: ${err.message}`);
          trackSelector.value = currentTrackData.selected_track_index;
          if (songTitleElem) songTitleElem.textContent = currentTrackData.title;
        } finally {
          trackSelector.disabled = false;
        }
      };
    } else {
      selectorContainer.style.display = 'none';
    }
  }

  await loadDemoTrack();

  // 3. Score Canvas Callbacks
  scoreCanvas.onScoreUpdate = (score, combo, accuracy) => {
    if (scoreValElem) scoreValElem.textContent = score;
    if (comboValElem) comboValElem.textContent = `${combo}x`;
    if (accuracyValElem) accuracyValElem.textContent = `${accuracy}%`;
  };

  scoreCanvas.onWaitModeStateChange = (shouldPause) => {
    if (shouldPause && !isWaitPaused) {
      isWaitPaused = true;
      audio.pause();
    } else if (!shouldPause && isWaitPaused) {
      isWaitPaused = false;
      audio.play(null, true);
    }
  };

  function showHitFeedback(rating) {
    if (!feedbackOverlay) return;
    feedbackOverlay.textContent = rating;
    feedbackOverlay.className = `feedback-overlay show ${rating.toLowerCase()}`;
    setTimeout(() => feedbackOverlay.classList.remove('show'), 420);
  }

  // 4. Main 60FPS Game Loop (idle-gated when paused -> ~0% idle CPU!)
  function gameLoop() {
    if (audio.isPlaying || audio.isCountingIn || needsRender) {
      needsRender = false;
      const curTimeSec = audio.getCurrentTime();
      const effectiveTimeSec = Math.max(0, curTimeSec + scoreCanvas.syncOffsetSec);

      if (scoreCanvas.loopEnabled && audio.isPlaying) {
        if (effectiveTimeSec >= scoreCanvas.loopEndSec) {
          const targetAudioSec = Math.max(0, scoreCanvas.loopStartSec - scoreCanvas.syncOffsetSec);
          audio.seek(targetAudioSec);
          scoreCanvas.resetHitsFrom(scoreCanvas.loopStartSec);
        }
      }

      scoreCanvas.render(curTimeSec, audio.isPlaying);
      traditionalScore.updateCursor(effectiveTimeSec);

      // O(log N + K) approaching pads lookup + diff-checked SVG guide illumination
      const approaching = scoreCanvas.getApproachingNotes(effectiveTimeSec, 0.32);
      drumkit.setGuideIllumination(approaching);

      if (scoreCanvas.durationSec > 0) {
        const tText = `${formatTime(curTimeSec)} / ${formatTime(scoreCanvas.durationSec)}`;
        if (timeDisplay && tText !== lastTimeText) {
          lastTimeText = tText;
          timeDisplay.textContent = tText;
        }
        if (progressFill) {
          const pct = Math.min(100, Math.max(0, (curTimeSec / scoreCanvas.durationSec) * 100));
          const pctR = Math.round(pct * 10);
          if (pctR !== lastProgressRounded) {
            lastProgressRounded = pctR;
            progressFill.style.width = `${(pctR / 10).toFixed(1)}%`;
          }
        }
      }
    }

    requestAnimationFrame(gameLoop);
  }

  function formatTime(sec) {
    const sTot = Math.max(0, Math.floor(sec));
    const m = Math.floor(sTot / 60);
    const s = sTot % 60;
    return `${m}:${s < 10 ? '0' : ''}${s}`;
  }

  requestAnimationFrame(gameLoop);

  // 5. Playback, Speed, Offset & Practice Controls
  function togglePlayPause() {
    if (audio.isPlaying || audio.isCountingIn) {
      audio.pause();
      setPlayButtonUI(false);
    } else {
      isWaitPaused = false;
      audio.play();
      setPlayButtonUI(true);
    }
  }

  if (playPauseBtn) playPauseBtn.addEventListener('click', togglePlayPause);

  // Spacebar play/pause shortcut + Escape to close modals
  window.addEventListener('keydown', (e) => {
    if (e.key === 'Escape') {
      closeUploadModal();
      closeScoreSwitchModal();
      return;
    }
    if (e.code === 'Space') {
      const target = e.target;
      if (target && target.matches && target.matches('input, textarea, select, button')) return;
      if (document.querySelector('.modal-overlay.open')) return;
      e.preventDefault();
      togglePlayPause();
    }
  });

  if (rewindBtn) {
    rewindBtn.addEventListener('click', () => {
      audio.seek(0);
      scoreCanvas.resetScore(); // Preserves currentSyncOffsetMs!
      markDirty();
    });
  }

  if (progressBar) {
    progressBar.addEventListener('click', (e) => {
      const rect = progressBar.getBoundingClientRect();
      const pct = Math.max(0, Math.min(1, (e.clientX - rect.left) / rect.width));
      const targetSec = pct * scoreCanvas.durationSec;
      audio.seek(targetSec);
      scoreCanvas.resetHitsFrom(targetSec + scoreCanvas.syncOffsetSec);
      markDirty();
    });
  }

  speedBtns.forEach(btn => {
    btn.addEventListener('click', () => {
      speedBtns.forEach(b => b.classList.remove('active'));
      btn.classList.add('active');
      const speed = parseFloat(btn.dataset.speed);
      audio.setSpeed(speed);
      scoreCanvas.playbackRate = speed;
    });
  });

  function updateSyncDisplay(persist = true) {
    scoreCanvas.setSyncOffsetMs(currentSyncOffsetMs);
    audio.setSyncOffsetSec(currentSyncOffsetMs / 1000.0);
    if (syncOffsetDisplay) {
      const sign = currentSyncOffsetMs > 0 ? '+' : '';
      syncOffsetDisplay.textContent = Math.abs(currentSyncOffsetMs) >= 1000
        ? `${sign}${(currentSyncOffsetMs / 1000.0).toFixed(2)}s`
        : `${sign}${currentSyncOffsetMs}ms`;
    }
    if (persist && currentTrackData) {
      saveSongOffset(currentTrackData, currentSyncOffsetMs);
    }
    markDirty();
  }

  syncBtns.forEach(btn => {
    btn.addEventListener('click', () => {
      currentSyncOffsetMs += parseInt(btn.dataset.nudge, 10);
      currentSyncOffsetMs = Math.max(-10000, Math.min(10000, currentSyncOffsetMs));
      if (syncSlider) syncSlider.value = Math.max(-5, Math.min(5, currentSyncOffsetMs / 1000.0)).toFixed(3);
      updateSyncDisplay(true);
    });
  });

  if (resetSyncBtn) {
    resetSyncBtn.addEventListener('click', () => {
      currentSyncOffsetMs = 0;
      if (syncSlider) syncSlider.value = '0';
      updateSyncDisplay(true);
    });
  }

  if (syncSlider) {
    syncSlider.addEventListener('input', (e) => {
      currentSyncOffsetMs = Math.round(parseFloat(e.target.value) * 1000);
      updateSyncDisplay(true);
    });
  }

  if (metronomeToggle) {
    metronomeToggle.addEventListener('change', (e) => {
      audio.setMetronome(e.target.checked, currentTrackData ? currentTrackData.bpm : 120);
    });
  }

  if (countInToggle) {
    countInToggle.addEventListener('change', (e) => {
      audio.setCountIn(e.target.checked);
    });
  }

  if (midiAudioToggle) {
    midiAudioToggle.addEventListener('change', (e) => {
      const enabled = Boolean(e.target.checked);
      audio.setMidiSynthEnabled(enabled);
      if (midiAudioIcon) midiAudioIcon.textContent = enabled ? '🔊' : '🔇';
      try { localStorage.setItem(LS_MIDI_SYNTH_KEY, enabled ? 'true' : 'false'); } catch (err) {}
    });
  }

  if (waitModeToggle) {
    waitModeToggle.addEventListener('change', (e) => {
      scoreCanvas.setWaitMode(e.target.checked);
    });
  }

  function applyMeasureLoopFromInputs() {
    const startM = Math.max(1, parseInt(loopStartMeasureInput?.value || '1', 10) || 1);
    const endM = Math.max(startM, parseInt(loopEndMeasureInput?.value || String(startM + 3), 10) || (startM + 3));
    if (loopStartMeasureInput) loopStartMeasureInput.value = String(startM);
    if (loopEndMeasureInput) loopEndMeasureInput.value = String(endM);
    scoreCanvas.setLoopMeasures(true, startM, endM);
    markDirty();
  }

  if (loopToggle) {
    loopToggle.addEventListener('change', (e) => {
      if (e.target.checked) {
        const curM = scoreCanvas.getCurrentMeasureIndex(audio.getCurrentTime() + scoreCanvas.syncOffsetSec) + 1;
        if (loopStartMeasureInput) loopStartMeasureInput.value = String(curM);
        if (loopEndMeasureInput) loopEndMeasureInput.value = String(curM + 3);
        if (loopMeasureInputs) loopMeasureInputs.style.display = 'flex';
        applyMeasureLoopFromInputs();
      } else {
        if (loopMeasureInputs) loopMeasureInputs.style.display = 'none';
        scoreCanvas.setLoopMeasures(false);
        markDirty();
      }
    });
  }

  [loopStartMeasureInput, loopEndMeasureInput].forEach(inp => {
    if (inp) {
      inp.addEventListener('change', () => {
        if (loopToggle && loopToggle.checked) applyMeasureLoopFromInputs();
      });
    }
  });

  // 6. Unified Upload / YouTube Modal Controls
  function switchModalTab(tabName) {
    activeModalTab = tabName;
    const isUpload = tabName === 'upload';
    if (tabUploadBtn) {
      tabUploadBtn.classList.toggle('active', isUpload);
      tabUploadBtn.setAttribute('aria-selected', String(isUpload));
    }
    if (tabYoutubeBtn) {
      tabYoutubeBtn.classList.toggle('active', !isUpload);
      tabYoutubeBtn.setAttribute('aria-selected', String(!isUpload));
    }
    if (uploadTabPanel) uploadTabPanel.style.display = isUpload ? 'block' : 'none';
    if (youtubeTabPanel) youtubeTabPanel.style.display = isUpload ? 'none' : 'block';
    if (submitLoadModalBtn) {
      submitLoadModalBtn.textContent = isUpload
        ? '⚡ Procesar y Sincronizar Audio'
        : '▶ Descargar Audio y Sincronizar Partitura';
    }
    showModalError('');
    if (!isUpload && youtubeUrlInput) {
      setTimeout(() => youtubeUrlInput.focus(), 50);
    }
  }

  if (tabUploadBtn) tabUploadBtn.addEventListener('click', () => switchModalTab('upload'));
  if (tabYoutubeBtn) tabYoutubeBtn.addEventListener('click', () => switchModalTab('youtube'));

  function showModalError(msg) {
    if (!modalErrorBox) return;
    if (msg) {
      modalErrorBox.textContent = msg;
      modalErrorBox.style.display = 'block';
    } else {
      modalErrorBox.textContent = '';
      modalErrorBox.style.display = 'none';
    }
  }

  function setUploadLoading(isLoading, statusMsg = '', pct = 0) {
    if (processingStatus) processingStatus.style.display = isLoading ? 'block' : 'none';
    if (loadSongForm) loadSongForm.style.display = isLoading ? 'none' : 'block';
    if (submitLoadModalBtn) submitLoadModalBtn.disabled = isLoading;
    if (uploadTabPanel && !isLoading) uploadTabPanel.style.display = activeModalTab === 'upload' ? 'block' : 'none';
    if (youtubeTabPanel && !isLoading) youtubeTabPanel.style.display = activeModalTab === 'youtube' ? 'block' : 'none';
    if (forceReprocessRow && !isLoading) forceReprocessRow.style.display = 'flex';
    if (isLoading) {
      showModalError('');
      if (processingStatusText) processingStatusText.textContent = statusMsg;
      if (processingProgressBar && pct > 0) processingProgressBar.style.width = `${pct}%`;
    }
  }

  function setPendingUploadFile(file) {
    pendingUploadFile = file || null;
    if (fileDropzone) fileDropzone.classList.toggle('has-file', Boolean(pendingUploadFile));
    if (selectedAudioFileLabel) {
      if (pendingUploadFile) {
        const sizeMb = (pendingUploadFile.size / (1024 * 1024)).toFixed(2);
        selectedAudioFileLabel.textContent = `✓ Listo: ${pendingUploadFile.name} (${sizeMb} MB) — haz clic arriba si deseas cambiarlo`;
        selectedAudioFileLabel.style.display = 'block';
      } else {
        selectedAudioFileLabel.textContent = '';
        selectedAudioFileLabel.style.display = 'none';
      }
    }
    if (pendingUploadFile) showModalError('');
  }

  function openUploadModal() {
    showModalError('');
    setUploadLoading(false);
    if (fileModal) fileModal.classList.add('open');
  }

  function closeUploadModal() {
    if (fileModal) fileModal.classList.remove('open');
  }

  if (loadTrackBtn) loadTrackBtn.addEventListener('click', openUploadModal);
  if (closeModalBtn) closeModalBtn.addEventListener('click', closeUploadModal);
  if (fileModal) {
    fileModal.addEventListener('click', (e) => {
      if (e.target === fileModal) closeUploadModal();
    });
  }

  // Drag & drop + File Picker for MP3 / WAV / M4A / MIDI (stages file so user can toggle Force Reprocess or attach a score before submitting!)
  async function handleLocalAudioFile(audioFile) {
    if (!audioFile) {
      showModalError('Primero selecciona o arrastra tu archivo MP3, WAV, M4A, OGG o MIDI.');
      fileDropzone?.focus();
      return;
    }
    const lowerName = audioFile.name.toLowerCase();
    const isMidi = lowerName.endsWith('.mid') || lowerName.endsWith('.midi');
    const isAudio = audioFile.type.startsWith('audio/') || /\.(mp3|wav|m4a|ogg|flac|webm|opus)$/i.test(lowerName);
    if (!isMidi && !isAudio) {
      showModalError('Por favor selecciona un archivo de audio (MP3, WAV, M4A, OGG) o MIDI.');
      return;
    }

    audio.pause();
    setPlayButtonUI(false);
    setUploadLoading(true, '🔍 Buscando partituras gratuitas (GuitarProTabs · GProTab · TheGuitarLesson · BitMidi)...', 28);

    const t1 = setTimeout(() => setUploadLoading(true, '⚡ Torneo Híbrido: validando y sincronizando contra tu audio (DTW Viterbi)...', 72), 2000);

    try {
      const formData = new FormData();
      if (isMidi) {
        formData.append('midi_file', audioFile);
      } else {
        formData.append('audio_file', audioFile);
      }
      if (uploadScoreFileInput?.files?.length) {
        formData.append('score_file', uploadScoreFileInput.files[0]);
      }
      formData.append('force_reprocess', forceReprocessCheckbox?.checked ? 'true' : 'false');
      const manualQ = (uploadScoreQueryInput?.value || '').trim();
      if (manualQ) formData.append('score_query', manualQ);

      const resp = await fetch(`${getBackendBase()}/api/process-song`, {
        method: 'POST',
        body: formData,
      });
      const data = await resp.json();
      if (!resp.ok) throw new Error(data.error || `HTTP ${resp.status}`);

      clearTimeout(t1);
      setUploadLoading(true, '✅ Partitura sincronizada sin deriva. Cargando audio...', 95);
      await applyTrackDataset(data, { loadAudio: true, fallbackFile: isMidi ? null : audioFile });
      setUploadLoading(true, '✅ ¡Listo para practicar!', 100);
      setPendingUploadFile(null);
      if (fileInput) fileInput.value = '';
      if (uploadScoreFileInput) uploadScoreFileInput.value = '';
      setTimeout(() => {
        setUploadLoading(false);
        closeUploadModal();
      }, 650);
    } catch (err) {
      clearTimeout(t1);
      setUploadLoading(false);
      showModalError(`Error al procesar archivo: ${err.message}`);
    }
  }

  if (fileDropzone && fileInput) {
    fileDropzone.addEventListener('click', (e) => {
      if (e.target !== fileInput) fileInput.click();
    });
    fileDropzone.addEventListener('keydown', (e) => {
      if (e.key === 'Enter' || e.key === ' ') {
        e.preventDefault();
        fileInput.click();
      }
    });
    fileDropzone.addEventListener('dragover', (e) => {
      e.preventDefault();
      fileDropzone.style.borderColor = '#06b6d4';
      fileDropzone.style.background = 'rgba(6,182,212,0.12)';
    });
    fileDropzone.addEventListener('dragleave', () => {
      fileDropzone.style.borderColor = 'rgba(6, 182, 212, 0.4)';
      fileDropzone.style.background = 'rgba(6,182,212,0.03)';
    });
    fileDropzone.addEventListener('drop', (e) => {
      e.preventDefault();
      fileDropzone.style.borderColor = 'rgba(6, 182, 212, 0.4)';
      fileDropzone.style.background = 'rgba(6,182,212,0.03)';
      if (e.dataTransfer?.files?.length) {
        setPendingUploadFile(e.dataTransfer.files[0]);
      }
    });
    fileInput.addEventListener('change', (e) => {
      if (e.target.files?.length) setPendingUploadFile(e.target.files[0]);
    });
  }

  // YouTube Link Processor (supports optional attached .mid/.gp5/.json score file!)
  async function processYoutubeUrl(url, manualQuery = '', forceReprocess = false, attachedScoreFile = null) {
    audio.pause();
    setPlayButtonUI(false);
    openUploadModal();
    switchModalTab('youtube');
    setUploadLoading(true, '📺 Extrayendo audio y metadatos desde YouTube...', 22);

    const t1 = setTimeout(() => setUploadLoading(true, '🎼 Buscando partituras gratuitas (GuitarProTabs · GProTab · TheGuitarLesson · BitMidi)...', 52), 2200);
    const t2 = setTimeout(() => setUploadLoading(true, '⚡ Torneo Híbrido: validando contra el audio y eliminando deriva (DTW Viterbi)...', 82), 5000);

    try {
      let resp;
      if (attachedScoreFile) {
        const fd = new FormData();
        fd.append('url', url);
        fd.append('score_query', manualQuery);
        fd.append('force_reprocess', forceReprocess ? 'true' : 'false');
        fd.append('score_file', attachedScoreFile);
        resp = await fetch(`${getBackendBase()}/api/process-youtube`, {
          method: 'POST',
          body: fd,
        });
      } else {
        resp = await fetch(`${getBackendBase()}/api/process-youtube`, {
          method: 'POST',
          headers: { 'Content-Type': 'application/json' },
          body: JSON.stringify({
            url,
            score_query: manualQuery,
            force_reprocess: forceReprocess,
          }),
        });
      }
      const data = await resp.json();
      if (!resp.ok) throw new Error(data.error || `HTTP ${resp.status}`);

      clearTimeout(t1);
      clearTimeout(t2);
      setUploadLoading(true, '✅ ¡YouTube sincronizado! Cargando reproductor...', 96);
      await applyTrackDataset(data, { loadAudio: true });
      setUploadLoading(true, '✅ ¡Listo para tocar en tu Alesis!', 100);
      setTimeout(() => {
        setUploadLoading(false);
        closeUploadModal();
      }, 650);
    } catch (err) {
      clearTimeout(t1);
      clearTimeout(t2);
      setUploadLoading(false);
      showModalError(err.message);
    }
  }

  if (loadSongForm) {
    loadSongForm.addEventListener('submit', (e) => {
      e.preventDefault();
      if (activeModalTab === 'upload') {
        const chosen = pendingUploadFile || fileInput?.files?.[0] || null;
        handleLocalAudioFile(chosen);
      } else {
        const url = (youtubeUrlInput?.value || '').trim();
        if (!url) {
          showModalError('Pega un enlace válido de YouTube o YouTube Music.');
          youtubeUrlInput?.focus();
          return;
        }
        const manualQ = (youtubeScoreQueryInput?.value || '').trim();
        const scoreFile = youtubeScoreFileInput?.files?.[0] || null;
        processYoutubeUrl(url, manualQ, Boolean(forceReprocessCheckbox?.checked), scoreFile);
      }
    });
  }

  // 1-Click Force-Reprocess on the currently loaded MP3 or YouTube track (bypasses cache & scores/)
  if (reprocessTrackBtn) {
    reprocessTrackBtn.addEventListener('click', async () => {
      if (!currentTrackData) return;
      const origLabel = reprocessTrackBtn.textContent;
      audio.pause();
      setPlayButtonUI(false);
      reprocessTrackBtn.disabled = true;
      reprocessTrackBtn.textContent = '⏳ Reprocesando sin caché...';
      if (syncTelemetryBadge) {
        syncTelemetryBadge.textContent = '⚡ Reprocesando pista actual (4 fuentes gratis + motor v6)...';
        syncTelemetryBadge.className = 'telemetry-pill';
        syncTelemetryBadge.style.display = 'inline-block';
      }
      try {
        const resp = await fetch(`${getBackendBase()}/api/reprocess-track`, {
          method: 'POST',
          headers: { 'Content-Type': 'application/json' },
          body: JSON.stringify({
            song_key: currentTrackData.song_key || '',
            song_name: currentTrackData.clean_name || currentTrackData.title || '',
          }),
        });
        const data = await resp.json();
        if (!resp.ok) throw new Error(data.error || `HTTP ${resp.status}`);
        await applyTrackDataset(data, { loadAudio: false });
      } catch (err) {
        alert(`Error al reprocesar: ${err.message}`);
        await applyTrackDataset(currentTrackData, { loadAudio: false });
      } finally {
        reprocessTrackBtn.disabled = false;
        reprocessTrackBtn.textContent = origLabel;
      }
    });
  }

  // Optional Drumless Backing Track loader (from Songsterr `backing_videos`)
  if (loadBackingBtn) {
    loadBackingBtn.addEventListener('click', () => {
      const bv = currentTrackData?.backing_videos?.[0];
      if (!bv || !bv.video_id) return;
      const ytUrl = `https://www.youtube.com/watch?v=${bv.video_id}`;
      const queryHint = currentTrackData.song_id
        ? `https://www.songsterr.com/a/wsa/drum-tab-s${currentTrackData.song_id}`
        : (currentTrackData.query_used || currentTrackData.title || '');
      processYoutubeUrl(ytUrl, queryHint, false);
    });
  }

  // 7. Score Version Switcher, Inline Assisted Dropzone & Local `scores/` Library
  async function attachScoreFileToCurrentTrack(scoreFile, localScoreId = '') {
    if (!currentTrackData) return;
    const isInline = !scoreSwitchModal?.classList.contains('open');
    try {
      if (scoreSwitchErrorBox) scoreSwitchErrorBox.style.display = 'none';
      if (isInline && inlineScoreDropText) {
        inlineScoreDropText.textContent = '⚡ Sincronizando con DTW Viterbi...';
      } else if (scoreCandidatesList) {
        scoreCandidatesList.innerHTML = `<p style="text-align:center; color:var(--accent-cyan); padding:1.5rem; font-weight:600;">⚡ Parseando partitura y sincronizando sin deriva con DTW Viterbi...</p>`;
      }

      let resp;
      if (scoreFile) {
        const fd = new FormData();
        fd.append('song_key', currentTrackData.song_key || '');
        fd.append('song_name', currentTrackData.clean_name || currentTrackData.title || '');
        fd.append('score_file', scoreFile);
        resp = await fetch(`${getBackendBase()}/api/upload-score-for-track`, {
          method: 'POST',
          body: fd,
        });
      } else {
        resp = await fetch(`${getBackendBase()}/api/upload-score-for-track`, {
          method: 'POST',
          headers: { 'Content-Type': 'application/json' },
          body: JSON.stringify({
            song_key: currentTrackData.song_key || '',
            song_name: currentTrackData.clean_name || currentTrackData.title || '',
            local_score_id: localScoreId,
          }),
        });
      }

      const data = await resp.json();
      if (!resp.ok) throw new Error(data.error || 'Error al sincronizar la partitura');
      await applyTrackDataset(data, { loadAudio: false });
      if (attachScoreFileInput) attachScoreFileInput.value = '';
      if (inlineScoreFileInput) inlineScoreFileInput.value = '';
      closeScoreSwitchModal();
    } catch (err) {
      if (isInline) {
        if (inlineScoreDropText) inlineScoreDropText.textContent = '📎 Soltar / Subir .gp · .gp5 · .mid';
        alert(`Error al sincronizar partitura: ${err.message}`);
      } else if (scoreSwitchErrorBox) {
        scoreSwitchErrorBox.textContent = err.message;
        scoreSwitchErrorBox.style.display = 'block';
        renderCandidateList(currentTrackData?.candidate_scores || []);
      }
    }
  }

  // Wire inline drag-and-drop & file input on the Assisted Banner
  if (inlineScoreFileInput) {
    inlineScoreFileInput.addEventListener('change', (e) => {
      if (e.target.files?.length) attachScoreFileToCurrentTrack(e.target.files[0]);
    });
  }
  if (assistedScoreBanner) {
    assistedScoreBanner.addEventListener('dragover', (e) => {
      e.preventDefault();
      assistedScoreBanner.classList.add('drag-over');
    });
    assistedScoreBanner.addEventListener('dragleave', () => {
      assistedScoreBanner.classList.remove('drag-over');
    });
    assistedScoreBanner.addEventListener('drop', (e) => {
      e.preventDefault();
      assistedScoreBanner.classList.remove('drag-over');
      if (e.dataTransfer?.files?.length) {
        attachScoreFileToCurrentTrack(e.dataTransfer.files[0]);
      }
    });
  }

  async function loadLocalScoresList() {
    if (!localScoresSection || !localScoresList) return;
    try {
      const resp = await fetch(`${getBackendBase()}/api/local-scores`);
      if (!resp.ok) return;
      const data = await resp.json();
      const items = data.scores || [];
      if (items.length === 0) {
        localScoresSection.style.display = 'none';
        return;
      }
      localScoresList.innerHTML = '';
      items.forEach(item => {
        const row = document.createElement('div');
        row.className = 'candidate-item';
        row.style.padding = '6px 10px';
        const left = document.createElement('div');
        left.style.cssText = 'font-size:0.8rem; color:#e2e8f0; font-weight:600;';
        left.textContent = `${item.filename} (${item.size_kb} KB)`;
        const btn = document.createElement('button');
        btn.type = 'button';
        btn.className = 'action-chip-btn';
        btn.textContent = 'Sincronizar';
        row.appendChild(left);
        row.appendChild(btn);
        row.addEventListener('click', () => attachScoreFileToCurrentTrack(null, item.id));
        localScoresList.appendChild(row);
      });
      localScoresSection.style.display = 'block';
    } catch (e) {
      localScoresSection.style.display = 'none';
    }
  }

  function openScoreSwitchModal() {
    if (!scoreSwitchModal) return;
    if (scoreSwitchErrorBox) scoreSwitchErrorBox.style.display = 'none';
    if (scoreSearchInput) scoreSearchInput.value = currentTrackData?.query_used || '';
    renderCandidateList(currentTrackData?.candidate_scores || []);
    loadLocalScoresList();
    scoreSwitchModal.classList.add('open');
    setTimeout(() => scoreSearchInput?.focus(), 50);
  }

  function closeScoreSwitchModal() {
    if (scoreSwitchModal) scoreSwitchModal.classList.remove('open');
  }

  function renderCandidateList(candidates) {
    if (!scoreCandidatesList) return;
    if (!candidates || candidates.length === 0) {
      scoreCandidatesList.innerHTML = `<p style="font-size:0.8rem; color:var(--text-muted); text-align:center; padding:1rem;">Escribe el nombre de la canción arriba para buscar partituras gratuitas en GuitarProTabs, GProTab, TheGuitarLesson y BitMidi.</p>`;
      return;
    }
    scoreCandidatesList.innerHTML = '';
    candidates.forEach(c => {
      const div = document.createElement('div');
      div.className = 'candidate-item';
      const isCurrent = Boolean(currentTrackData && c.song_id && c.song_id === currentTrackData.song_id);

      const infoWrap = document.createElement('div');
      const titleRow = document.createElement('div');
      titleRow.style.cssText = 'font-size:0.88rem; font-weight:700; color:#fff;';
      titleRow.textContent = c.title || 'Sin título';
      if (isCurrent) {
        const badge = document.createElement('span');
        badge.className = 'tag';
        badge.style.marginLeft = '6px';
        badge.textContent = 'Actual';
        titleRow.appendChild(badge);
      }

      const metaRow = document.createElement('div');
      metaRow.style.cssText = 'font-size:0.75rem; color:var(--text-muted);';
      const srcBadge = c.source_label || (c.song_id ? `Songsterr #${c.song_id}` : 'Archivo Gratuito');
      metaRow.textContent = `${c.artist ? c.artist + ' · ' : ''}${srcBadge}`;

      infoWrap.appendChild(titleRow);
      infoWrap.appendChild(metaRow);

      const useBtn = document.createElement('button');
      useBtn.type = 'button';
      useBtn.className = 'btn btn-primary';
      useBtn.style.cssText = 'padding:5px 10px; font-size:0.75rem;';
      useBtn.textContent = 'Usar';

      div.appendChild(infoWrap);
      div.appendChild(useBtn);
      div.addEventListener('click', () => applySelectedScoreCandidate(c));
      scoreCandidatesList.appendChild(div);
    });
  }

  async function applySelectedScoreCandidate(candidateObj, manualQuery = '') {
    if (!currentTrackData) return;
    try {
      if (scoreSwitchErrorBox) scoreSwitchErrorBox.style.display = 'none';
      if (scoreCandidatesList) {
        scoreCandidatesList.innerHTML = `<p style="text-align:center; color:var(--accent-cyan); padding:1.5rem; font-weight:600;">⚡ Descargando partitura gratuita y validando contra el audio (DTW Viterbi)...</p>`;
      }
      const isSongsterr = Boolean(candidateObj && candidateObj.song_id && !candidateObj.download_url && candidateObj.source !== 'bitmidi');
      const payload = {
        song_key: currentTrackData.song_key || '',
        song_name: currentTrackData.clean_name || currentTrackData.title || '',
        score_query: manualQuery,
      };
      if (isSongsterr) {
        payload.song_id = candidateObj.song_id;
      } else if (candidateObj && typeof candidateObj === 'object') {
        payload.candidate = candidateObj;
      }

      const resp = await fetch(`${getBackendBase()}/api/switch-score`, {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify(payload),
      });
      const data = await resp.json();
      if (!resp.ok) throw new Error(data.error || 'Error al cambiar de partitura');
      await applyTrackDataset(data, { loadAudio: false });
      closeScoreSwitchModal();
    } catch (err) {
      if (scoreSwitchErrorBox) {
        scoreSwitchErrorBox.textContent = err.message;
        scoreSwitchErrorBox.style.display = 'block';
      }
      renderCandidateList(currentTrackData?.candidate_scores || []);
    }
  }

  async function runScoreSearch() {
    const q = (scoreSearchInput?.value || '').trim();
    if (!q) return;
    if (scoreSwitchErrorBox) scoreSwitchErrorBox.style.display = 'none';
    if (scoreCandidatesList) {
      scoreCandidatesList.innerHTML = `<p style="text-align:center; color:var(--accent-cyan); padding:1rem;">🔍 Buscando en Songsterr...</p>`;
    }
    try {
      const resp = await fetch(`${getBackendBase()}/api/search-scores?q=${encodeURIComponent(q)}`);
      const data = await resp.json();
      if (!resp.ok) throw new Error(data.error || 'No se encontraron resultados');
      renderCandidateList(data.candidates || []);
    } catch (err) {
      if (scoreSwitchErrorBox) {
        scoreSwitchErrorBox.textContent = err.message;
        scoreSwitchErrorBox.style.display = 'block';
      }
      renderCandidateList([]);
    }
  }

  if (attachScoreSubmitBtn) {
    attachScoreSubmitBtn.addEventListener('click', () => {
      const f = attachScoreFileInput?.files?.[0];
      if (!f) {
        if (scoreSwitchErrorBox) {
          scoreSwitchErrorBox.textContent = 'Selecciona primero un archivo .gp, .gp3, .gp4, .gp5, .mid o .json.';
          scoreSwitchErrorBox.style.display = 'block';
        }
        return;
      }
      attachScoreFileToCurrentTrack(f);
    });
  }

  if (switchScoreBtn) switchScoreBtn.addEventListener('click', openScoreSwitchModal);
  if (closeScoreSwitchBtn) closeScoreSwitchBtn.addEventListener('click', closeScoreSwitchModal);
  if (scoreSwitchModal) {
    scoreSwitchModal.addEventListener('click', (e) => {
      if (e.target === scoreSwitchModal) closeScoreSwitchModal();
    });
  }
  if (scoreSearchSubmitBtn) scoreSearchSubmitBtn.addEventListener('click', runScoreSearch);
  if (scoreSearchInput) {
    scoreSearchInput.addEventListener('keydown', (e) => {
      if (e.key === 'Enter') {
        e.preventDefault();
        runScoreSearch();
      }
    });
  }
});
