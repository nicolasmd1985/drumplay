/**
 * DrumPlay - Master Application Coordinator
 * Integrates Web Audio Engine, Web MIDI API Controller, HTML5 Canvas Drum Score,
 * Top-Down SVG Drumkit, Practice Tools, AND Traditional Engraved Drum Sheet Music.
 */
document.addEventListener('DOMContentLoaded', async () => {
  // DOM Elements
  const playPauseBtn = document.getElementById('playPauseBtn');
  const rewindBtn = document.getElementById('rewindBtn');
  const speedBtns = document.querySelectorAll('.speed-btn:not(.sync-btn)');
  const syncBtns = document.querySelectorAll('.sync-btn');
  const syncOffsetDisplay = document.getElementById('syncOffsetDisplay');
  const syncSlider = document.getElementById('syncSlider');
  const metronomeToggle = document.getElementById('metronomeToggle');
  const waitModeToggle = document.getElementById('waitModeToggle');
  const loopToggle = document.getElementById('loopToggle');
  const midiStatusBadge = document.getElementById('midiStatusBadge');
  const midiStatusText = document.getElementById('midiStatusText');
  const songTitleElem = document.getElementById('songTitle');
  const songArtistElem = document.getElementById('songArtist');
  const scoreValElem = document.getElementById('scoreVal');
  const comboValElem = document.getElementById('comboVal');
  const accuracyValElem = document.getElementById('accuracyVal');
  const feedbackOverlay = document.getElementById('feedbackOverlay');
  const timeDisplay = document.getElementById('timeDisplay');
  const progressBar = document.getElementById('progressBar');
  const progressFill = document.getElementById('progressFill');
  const loadTrackBtn = document.getElementById('loadTrackBtn');
  const fileModal = document.getElementById('fileModal');
  const closeModalBtn = document.getElementById('closeModalBtn');
  const fileDropzone = document.getElementById('fileDropzone');
  const fileInput = document.getElementById('fileInput');
  const processingStatus = document.getElementById('processingStatus');
  const processingStatusText = document.getElementById('processingStatusText');
  const toggleSheetBtn = document.getElementById('toggleSheetBtn');
  const traditionalSheetContainer = document.getElementById('traditionalSheetContainer');

  // Initialize Core Subsystems
  const audio = new AudioEngine();
  const midi = new MIDIController();
  const scoreCanvas = new ScoreCanvas(document.getElementById('scoreCanvas'));
  const drumkit = new DrumkitSVG(document.getElementById('drumKitSVGContainer'));
  const traditionalScore = new TraditionalScoreRenderer(traditionalSheetContainer);

  let currentTrackData = null;
  let currentSyncOffsetMs = 0;
  let isWaitPaused = false;

  // 1. Setup Web MIDI Handlers
  midi.onStatusChange((connected, message) => {
    if (connected) {
      if (midiStatusBadge) midiStatusBadge.classList.add('connected');
    } else {
      if (midiStatusBadge) midiStatusBadge.classList.remove('connected');
    }
    if (midiStatusText) midiStatusText.textContent = message;
  });

  midi.onDrumHit((hitData) => {
    audio.triggerSyntheticDrum(hitData.padCode, hitData.velocity);
    drumkit.triggerHitAnimation(hitData.padCode);
    const rating = scoreCanvas.registerUserHit(hitData);
    if (rating) showHitFeedback(rating);
  });

  await midi.init();

  // Virtual On-Screen Pads Handler
  document.querySelectorAll('.v-pad-btn').forEach(btn => {
    btn.addEventListener('click', () => {
      const padCode = btn.dataset.pad;
      midi.triggerVirtualPad(padCode);
    });
  });

  // Toggle Traditional Sheet Music Display
  if (toggleSheetBtn && traditionalSheetContainer) {
    toggleSheetBtn.addEventListener('click', () => {
      if (traditionalSheetContainer.style.display === 'none') {
        traditionalSheetContainer.style.display = 'block';
      } else {
        traditionalSheetContainer.style.display = 'none';
      }
    });
  }

  // 2. Load Demo Track Dataset (Funk Rock Demo by Default)
  async function loadDemoTrack() {
    try {
      const resp = await fetch('demo/tracks.json');
      currentTrackData = await resp.json();

      if (songTitleElem) songTitleElem.textContent = currentTrackData.title || "Funk Rock Drum Pattern";
      if (songArtistElem) songArtistElem.textContent = `${currentTrackData.artist || "DrumPlay AI Generator"} • ${currentTrackData.bpm} BPM (${currentTrackData.total_notes || (currentTrackData.notes ? currentTrackData.notes.length : 0)} notas)`;

      scoreCanvas.loadTrackData(currentTrackData);
      traditionalScore.renderTrack(currentTrackData);
      
      if (currentTrackData.tracks && currentTrackData.tracks.backing_track_audio) {
        await audio.loadAudioFromUrl(currentTrackData.tracks.backing_track_audio);
      }
      updateTrackSelectorUI();
    } catch (e) {
      console.warn("Could not load demo/tracks.json:", e);
    }
  }

  // Helper to handle the drum track selection dropdown
  function updateTrackSelectorUI() {
    const selectorContainer = document.getElementById('trackSelectorContainer');
    const trackSelector = document.getElementById('drumTrackSelector');
    
    if (!selectorContainer || !trackSelector) return;
    
    if (currentTrackData && currentTrackData.available_tracks && currentTrackData.available_tracks.length > 1) {
      // Clear options
      trackSelector.innerHTML = '';
      
      // Populate options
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
      
      // Bind event listener
      trackSelector.onchange = async (e) => {
        const selectedIndex = parseInt(e.target.value);
        if (isNaN(selectedIndex)) return;
        
        try {
          trackSelector.disabled = true;
          if (songTitleElem) songTitleElem.textContent = "Cambiando partitura...";
          
          const pathPrefix = window.location.pathname.startsWith('/drumplay') ? '/drumplay' : '';
          const backendBase = (window.location.origin && window.location.origin.startsWith('http')) 
            ? `${window.location.origin}${pathPrefix}` 
            : 'http://' + window.location.hostname + ':5000';
          
          const cleanName = currentTrackData.clean_name || currentTrackData.title || '';
          
          const response = await fetch(`${backendBase}/api/switch-track`, {
            method: 'POST',
            headers: {
              'Content-Type': 'application/json'
            },
            body: JSON.stringify({
              song_name: cleanName,
              track_index: selectedIndex
            })
          });
          
          if (!response.ok) {
            const errData = await response.json();
            throw new Error(errData.error || 'Failed to switch track');
          }
          
          // Load new track dataset
          const updatedTrackData = await response.json();
          currentTrackData = updatedTrackData;
          
          // Refresh Canvas & Title
          if (songTitleElem) songTitleElem.textContent = currentTrackData.title;
          if (songArtistElem) songArtistElem.textContent = `${currentTrackData.artist} • ${currentTrackData.bpm} BPM (${currentTrackData.total_notes} notas)`;
          
          scoreCanvas.loadTrackData(currentTrackData);
          traditionalScore.renderTrack(currentTrackData);
          
        } catch (err) {
          alert(`Error al cambiar de partitura: ${err.message}`);
          // Reset selector value
          trackSelector.value = currentTrackData.selected_track_index;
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
      audio.play();
    }
  };

  function showHitFeedback(rating) {
    if (!feedbackOverlay) return;
    feedbackOverlay.textContent = rating;
    feedbackOverlay.className = `feedback-overlay show ${rating.toLowerCase()}`;
    setTimeout(() => feedbackOverlay.classList.remove('show'), 450);
  }

  // 4. Main 60FPS Game Loop
  function gameLoop() {
    const curTimeSec = audio.getCurrentTime();
    
    if (scoreCanvas.loopEnabled && audio.isPlaying) {
      if (curTimeSec >= scoreCanvas.loopEndSec) {
        audio.seek(scoreCanvas.loopStartSec);
      }
    }

    scoreCanvas.render(curTimeSec, audio.isPlaying);

    const approaching = scoreCanvas.notes.filter(n => !n.hit && (n.timestamp_sec - (curTimeSec + scoreCanvas.syncOffsetSec)) >= 0 && (n.timestamp_sec - (curTimeSec + scoreCanvas.syncOffsetSec)) <= 0.35);
    drumkit.setGuideIllumination(approaching);

    if (scoreCanvas.durationSec > 0) {
      if (timeDisplay) timeDisplay.textContent = `${formatTime(curTimeSec)} / ${formatTime(scoreCanvas.durationSec)}`;
      if (progressFill) {
        const pct = (curTimeSec / scoreCanvas.durationSec) * 100;
        progressFill.style.width = `${Math.min(100, Math.max(0, pct))}%`;
      }
    }

    requestAnimationFrame(gameLoop);
  }

  function formatTime(sec) {
    const m = Math.floor(sec / 60);
    const s = Math.floor(sec % 60);
    return `${m}:${s < 10 ? '0' : ''}${s}`;
  }

  requestAnimationFrame(gameLoop);

  // 5. Controls Event Listeners
  if (playPauseBtn) {
    playPauseBtn.addEventListener('click', () => {
      if (audio.isPlaying) {
        audio.pause();
        playPauseBtn.innerHTML = `<span>▶</span> Play`;
        playPauseBtn.classList.remove('btn-accent');
        playPauseBtn.classList.add('btn-primary');
      } else {
        audio.play();
        playPauseBtn.innerHTML = `<span>❚❚</span> Pause`;
        playPauseBtn.classList.remove('btn-primary');
        playPauseBtn.classList.add('btn-accent');
      }
    });
  }

  if (rewindBtn) {
    rewindBtn.addEventListener('click', () => {
      audio.seek(0);
      scoreCanvas.resetScore();
    });
  }

  if (progressBar) {
    progressBar.addEventListener('click', (e) => {
      const rect = progressBar.getBoundingClientRect();
      const clickX = e.clientX - rect.left;
      const pct = clickX / rect.width;
      const targetSec = pct * scoreCanvas.durationSec;
      audio.seek(targetSec);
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

  // --- Real-time Sync Offset Nudge & Macro Slider Handler ---
  syncBtns.forEach(btn => {
    btn.addEventListener('click', () => {
      const nudgeMs = parseInt(btn.dataset.nudge);
      currentSyncOffsetMs += nudgeMs;
      if (syncSlider) syncSlider.value = (currentSyncOffsetMs / 1000.0).toFixed(1);
      updateSyncDisplay();
    });
  });

  if (syncSlider) {
    syncSlider.addEventListener('input', (e) => {
      const valSec = parseFloat(e.target.value);
      currentSyncOffsetMs = Math.round(valSec * 1000);
      updateSyncDisplay();
    });
  }

  function updateSyncDisplay() {
    scoreCanvas.setSyncOffsetMs(currentSyncOffsetMs);
    const offsetSec = (currentSyncOffsetMs / 1000.0).toFixed(1);
    if (syncOffsetDisplay) syncOffsetDisplay.textContent = `${currentSyncOffsetMs >= 0 ? '+' : ''}${offsetSec}s`;
  }

  if (metronomeToggle) {
    metronomeToggle.addEventListener('change', (e) => {
      audio.setMetronome(e.target.checked, currentTrackData ? currentTrackData.bpm : 120);
    });
  }

  if (waitModeToggle) {
    waitModeToggle.addEventListener('change', (e) => {
      scoreCanvas.setWaitMode(e.target.checked);
    });
  }

  if (loopToggle) {
    loopToggle.addEventListener('change', (e) => {
      if (e.target.checked) {
        const secPerMeasure = (60.0 / (currentTrackData ? currentTrackData.bpm : 120)) * 4;
        scoreCanvas.setLoopRegion(true, 0, secPerMeasure * 4);
      } else {
        scoreCanvas.setLoopRegion(false);
      }
    });
  }

  // 6. Custom Song / Audio Upload (Handles both Modal & Direct Native File Picker)
  function openUploadModal() {
    if (fileModal) fileModal.classList.add('open');
  }

  function closeUploadModal() {
    if (fileModal) fileModal.classList.remove('open');
  }

  if (loadTrackBtn) {
    loadTrackBtn.addEventListener('click', () => {
      openUploadModal();
      if (fileInput) fileInput.click();
    });
  }

  if (closeModalBtn) {
    closeModalBtn.addEventListener('click', () => closeUploadModal());
  }

  if (fileDropzone && fileInput) {
    fileDropzone.addEventListener('click', () => fileInput.click());

    fileInput.addEventListener('change', async (e) => {
      const files = e.target.files;
      if (!files.length) return;

      const audioFile = files[0];
      if (!audioFile.type.startsWith('audio/') && !audioFile.name.endsWith('.mp3') && !audioFile.name.endsWith('.wav')) {
        alert("Por favor selecciona un archivo de audio (MP3 o WAV).");
        return;
      }

      audio.pause();
      if (playPauseBtn) {
        playPauseBtn.innerHTML = `<span>▶</span> Play`;
        playPauseBtn.classList.remove('btn-accent');
        playPauseBtn.classList.add('btn-primary');
      }

      openUploadModal();
      setUploadLoading(true, "🔍 Buscando y descargando partitura oficial con Playwright...", 20);

      let statusTimer1 = setTimeout(() => setUploadLoading(true, "🎵 Separando pistas de percusión con IA (Demucs)...", 50), 3000);
      let statusTimer2 = setTimeout(() => setUploadLoading(true, "⚡ Ejecutando alineación rígida HFC y snapping de transitorios...", 80), 9000);

      try {
        const forceReprocessCheckbox = document.getElementById('forceReprocessCheckbox');
        const forceReprocess = forceReprocessCheckbox ? forceReprocessCheckbox.checked : false;

        const pathPrefix = window.location.pathname.startsWith('/drumplay') ? '/drumplay' : '';
        const backendBase = (window.location.origin && window.location.origin.startsWith('http')) 
          ? `${window.location.origin}${pathPrefix}` 
          : 'http://' + window.location.hostname + ':5000';
        const formData = new FormData();
        formData.append('audio_file', audioFile);
        formData.append('force_reprocess', forceReprocess ? 'true' : 'false');

        const apiResp = await fetch(`${backendBase}/api/process-song`, {
          method: 'POST',
          body: formData
        });

        if (apiResp.ok) {
          const resultData = await apiResp.json();
          console.log("[✓] Automated Playwright pipeline success!", resultData);

          // Clear current scoreCanvas notes state to prevent ghost notes
          scoreCanvas.resetScore();

          // Force load the newly generated track dataset using cache-busting timestamp
          const timestamp = Date.now();
          const getTracksResp = await fetch(`demo/tracks.json?v=${timestamp}`);
          currentTrackData = await getTracksResp.json();

          if (songTitleElem) songTitleElem.textContent = currentTrackData.title;
          if (songArtistElem) songArtistElem.textContent = `${currentTrackData.artist} (${currentTrackData.total_notes} notas)`;
          
          scoreCanvas.loadTrackData(currentTrackData);
          traditionalScore.renderTrack(currentTrackData);
          updateTrackSelectorUI();

          // Force player timeline/playhead offset sync
          currentSyncOffsetMs = 0;
          if (syncSlider) syncSlider.value = "0";
          updateSyncDisplay();

          if (currentTrackData.tracks && currentTrackData.tracks.backing_track_audio) {
            const audioUrl = `${backendBase}${currentTrackData.tracks.backing_track_audio}`;
            await audio.loadAudioFromUrl(audioUrl);
          } else {
            await audio.loadAudioFromFile(audioFile);
          }

          clearTimeout(statusTimer1);
          clearTimeout(statusTimer2);
          setUploadLoading(true, "✅ ¡Sincronización automatizada completada con éxito!", 100);
        } else {
          const errorText = await apiResp.text();
          throw new Error(errorText || "Respuesta de error del servidor de procesamiento");
        }
      } catch (err) {
        console.error("[*] Playwright pipeline failed:", err);
        clearTimeout(statusTimer1);
        clearTimeout(statusTimer2);
        setUploadLoading(true, "⚠️ Error en servidor. Procesando análisis en cliente...", 60);

        try {
          currentTrackData = await audio.analyzeAudioAndGeneratePattern(audioFile, audioFile.name);
          if (songTitleElem) songTitleElem.textContent = currentTrackData.title;
          if (songArtistElem) songArtistElem.textContent = `${currentTrackData.artist} • ${currentTrackData.bpm} BPM`;
          scoreCanvas.loadTrackData(currentTrackData);
          traditionalScore.renderTrack(currentTrackData);
          updateTrackSelectorUI();
          setUploadLoading(true, "✅ ¡Transcripción cliente generada con éxito!", 100);
        } catch (clientErr) {
          console.error("Client fallback error:", clientErr);
        }
      } finally {
        clearTimeout(statusTimer1);
        clearTimeout(statusTimer2);
        setTimeout(() => {
          setUploadLoading(false);
          closeUploadModal();
          if (audio) audio.seek(0);
        }, 1000);
      }
    });
  }

  function setUploadLoading(isLoading, statusMsg = "", pct = 0) {
    const processingProgressBar = document.getElementById('processingProgressBar');
    if (fileDropzone && processingStatus) {
      if (isLoading) {
        fileDropzone.style.display = 'none';
        processingStatus.style.display = 'block';
        if (processingStatusText) processingStatusText.textContent = statusMsg;
        if (processingProgressBar && pct > 0) processingProgressBar.style.width = `${pct}%`;
      } else {
        fileDropzone.style.display = 'block';
        processingStatus.style.display = 'none';
      }
    }
  }
});

