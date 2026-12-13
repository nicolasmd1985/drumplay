/**
 * DrumPlay - Pitch-Preserved Audio Engine & Dynamic Measure-Aware Metronome
 * =========================================================================
 * - Uses HTMLAudioElement with native `preservesPitch = true` so 50%/75%/90%/125%
 *   practice speeds NEVER shift musical pitch and NEVER jump in time (`setSpeed` bug fixed!).
 * - Smooth 60FPS sub-frame clock interpolation locked directly to the audio stream
 *   (zero long-term clock drift) + automatic AudioContext outputLatency awareness.
 * - Dynamic measure-aware metronome following warped Songsterr tempo & time-signature changes,
 *   plus optional 4-beat count-in before playback starts.
 * - Low-latency Web Audio synthetic drum kit feedback for Alesis Nitro Mesh pads.
 */
class AudioEngine {
  constructor() {
    this.ctx = null;
    this.gainNode = null;          // Synthetic drums & metronome gain
    this.backingGainNode = null;   // Backing track volume gain

    // Primary pitch-preserved media element playback
    this.audioEl = null;
    this.mediaSourceNode = null;
    this.currentObjectUrl = null;
    this.hasLoadedAudio = false;

    // Playback state
    this.isPlaying = false;
    this.playbackRate = 1.0;
    this.duration = 0;
    this.pauseOffset = 0;
    this.lastMediaTime = 0;
    this.lastMediaPerfMs = 0;

    // Fallback synthetic clock when playing a score without backing audio (e.g. pure MIDI)
    this.synthStartTime = 0;

    // Hardware audio latency compensation (persisted in localStorage by app.js)
    this.hardwareLatencySec = 0.0;

    // Browser MIDI drum synthesizer (OFF/muted by default so real Alesis kits & backing song stay clean)
    this.midiSynthEnabled = false;
    this._noiseBuffer = null;
    this._drumBus = null;

    // Dynamic Measure-Aware Metronome state
    this.metronomeEnabled = false;
    this.countInEnabled = false;
    this.isCountingIn = false;
    this.countInTimeouts = [];
    this.bpm = 120;
    this.measures = [];
    this.syncOffsetSec = 0.0;
    this.metronomeVolume = 0.65;
    this.clickTimerId = null;
    this.lastScheduledBeatKey = null;

    // Callbacks
    this.onEndedCallback = null;
    this.onCountInTick = null;
  }

  init() {
    if (!this.ctx) {
      const AudioCtx = window.AudioContext || window.webkitAudioContext;
      this.ctx = new AudioCtx({ latencyHint: 'interactive' });

      // Soft dynamics bus for synthetic drums so simultaneous hits never clip over the song
      const comp = this.ctx.createDynamicsCompressor();
      comp.threshold.value = -10;
      comp.knee.value = 12;
      comp.ratio.value = 4;
      comp.attack.value = 0.002;
      comp.release.value = 0.08;
      comp.connect(this.ctx.destination);

      this.gainNode = this.ctx.createGain();
      this.gainNode.gain.value = 0.65;
      this.gainNode.connect(comp);
      this._drumBus = comp;

      this.backingGainNode = this.ctx.createGain();
      this.backingGainNode.gain.value = 0.9;
      this.backingGainNode.connect(this.ctx.destination);
    }
    if (this.ctx.state === 'suspended') {
      this.ctx.resume().catch(() => {});
    }
    this._ensureAudioElement();
  }

  _ensureAudioElement() {
    if (this.audioEl) return;
    const el = document.createElement('audio');
    el.preload = 'auto';
    el.crossOrigin = 'anonymous';
    el.preservesPitch = true;
    el.mozPreservesPitch = true;
    el.webkitPreservesPitch = true;

    el.addEventListener('ended', () => {
      if (this.isPlaying) {
        this.isPlaying = false;
        this.pauseOffset = 0;
        this.stopMetronome();
        if (this.onEndedCallback) this.onEndedCallback();
      }
    });

    el.addEventListener('loadedmetadata', () => {
      if (isFinite(el.duration) && el.duration > 0) {
        this.duration = el.duration;
      }
    });

    el.addEventListener('timeupdate', () => {
      this.lastMediaTime = el.currentTime;
      this.lastMediaPerfMs = performance.now();
    });

    this.audioEl = el;

    // Connect to Web Audio graph once for backing track volume control
    try {
      if (this.ctx && !this.mediaSourceNode) {
        this.mediaSourceNode = this.ctx.createMediaElementSource(el);
        this.mediaSourceNode.connect(this.backingGainNode);
      }
    } catch (e) {
      console.warn("MediaElementSource routing skipped (using direct output):", e);
    }
  }

  setBackingVolume(vol) {
    const v = Math.max(0, Math.min(1, Number(vol)));
    if (this.backingGainNode && this.ctx) {
      this.backingGainNode.gain.setTargetAtTime(v, this.ctx.currentTime, 0.02);
    } else if (this.audioEl) {
      this.audioEl.volume = v;
    }
  }

  setHardwareLatencyMs(ms) {
    this.hardwareLatencySec = (Number(ms) || 0) / 1000.0;
  }

  getEstimatedOutputLatencySec() {
    if (!this.ctx) return 0;
    const outLat = typeof this.ctx.outputLatency === 'number' && isFinite(this.ctx.outputLatency) ? this.ctx.outputLatency : 0;
    const baseLat = typeof this.ctx.baseLatency === 'number' && isFinite(this.ctx.baseLatency) ? this.ctx.baseLatency : 0;
    // Cap sanity to avoid buggy browser reports
    return Math.min(0.25, Math.max(0, outLat || baseLat));
  }

  setMeasures(measures, fallbackBpm = 120) {
    this.measures = Array.isArray(measures) ? measures : [];
    this.bpm = fallbackBpm || 120;
    this.lastScheduledBeatKey = null;
  }

  setSyncOffsetSec(sec) {
    this.syncOffsetSec = Number(sec) || 0;
  }

  async loadAudioFromUrl(url) {
    this.init();
    this.stop();
    if (this.currentObjectUrl) {
      URL.revokeObjectURL(this.currentObjectUrl);
      this.currentObjectUrl = null;
    }

    return new Promise((resolve) => {
      const el = this.audioEl;
      const onCanPlay = () => {
        cleanup();
        this.hasLoadedAudio = true;
        if (isFinite(el.duration) && el.duration > 0) this.duration = el.duration;
        el.playbackRate = this.playbackRate;
        el.preservesPitch = true;
        el.mozPreservesPitch = true;
        el.webkitPreservesPitch = true;
        resolve(true);
      };
      const onError = (e) => {
        cleanup();
        console.warn("Could not load audio URL:", url, e);
        this.hasLoadedAudio = false;
        resolve(false);
      };
      const cleanup = () => {
        el.removeEventListener('canplay', onCanPlay);
        el.removeEventListener('loadedmetadata', onCanPlay);
        el.removeEventListener('error', onError);
      };

      el.addEventListener('canplay', onCanPlay, { once: true });
      el.addEventListener('loadedmetadata', onCanPlay, { once: true });
      el.addEventListener('error', onError, { once: true });
      el.src = url;
      el.load();
    });
  }

  async loadAudioFromFile(file) {
    this.init();
    this.stop();
    if (this.currentObjectUrl) {
      URL.revokeObjectURL(this.currentObjectUrl);
    }
    this.currentObjectUrl = URL.createObjectURL(file);
    return this.loadAudioFromUrl(this.currentObjectUrl);
  }

  clearAudio() {
    this.stop();
    this.hasLoadedAudio = false;
    if (this.audioEl) {
      this.audioEl.removeAttribute('src');
      this.audioEl.load();
    }
  }

  async play(offset = null, skipCountIn = false) {
    this.init();
    this.cancelCountIn();

    if (this.ctx && this.ctx.state === 'suspended') {
      try {
        await this.ctx.resume();
      } catch (e) {}
    }

    const startPos = (offset !== null) ? Math.max(0, offset) : this.pauseOffset;
    this.pauseOffset = startPos;

    if (this.countInEnabled && !skipCountIn) {
      this._runCountInAndPlay(startPos);
      return;
    }

    this._startPlaybackNow(startPos);
  }

  _runCountInAndPlay(targetPos) {
    this.isCountingIn = true;
    // Determine active BPM at targetPos from measures[]
    let activeBpm = this.bpm || 120;
    if (this.measures.length > 0) {
      const m = this.measures.find(ms => targetPos >= ms.start_sec && targetPos < ms.end_sec) || this.measures[0];
      if (m && m.bpm) activeBpm = m.bpm;
    }
    const beatMs = ((60.0 / activeBpm) / this.playbackRate) * 1000.0;

    for (let i = 0; i < 4; i++) {
      const tid = setTimeout(() => {
        if (!this.isCountingIn) return;
        this.playClick(this.ctx.currentTime + 0.01, i === 0);
        if (this.onCountInTick) this.onCountInTick(4 - i);
      }, Math.round(i * beatMs));
      this.countInTimeouts.push(tid);
    }

    const startTid = setTimeout(() => {
      if (!this.isCountingIn) return;
      this.isCountingIn = false;
      if (this.onCountInTick) this.onCountInTick(0);
      this._startPlaybackNow(targetPos);
    }, Math.round(4 * beatMs));
    this.countInTimeouts.push(startTid);
  }

  cancelCountIn() {
    this.isCountingIn = false;
    for (const tid of this.countInTimeouts) {
      clearTimeout(tid);
    }
    this.countInTimeouts = [];
    if (this.onCountInTick) this.onCountInTick(0);
  }

  _startPlaybackNow(startPos) {
    this.pauseOffset = startPos;
    this.lastScheduledBeatKey = null;

    if (this.hasLoadedAudio && this.audioEl) {
      this.audioEl.playbackRate = this.playbackRate;
      this.audioEl.preservesPitch = true;
      this.audioEl.mozPreservesPitch = true;
      this.audioEl.webkitPreservesPitch = true;
      if (Math.abs(this.audioEl.currentTime - startPos) > 0.03) {
        this.audioEl.currentTime = startPos;
      }
      this.lastMediaTime = startPos;
      this.lastMediaPerfMs = performance.now();
      const playPromise = this.audioEl.play();
      if (playPromise && typeof playPromise.catch === 'function') {
        playPromise.catch((err) => console.warn("Audio play interrupted:", err));
      }
    } else {
      this.synthStartTime = this.ctx.currentTime - (startPos / this.playbackRate);
    }

    this.isPlaying = true;
    if (this.metronomeEnabled) {
      this.startMetronome();
    }
  }

  pause() {
    this.cancelCountIn();
    if (!this.isPlaying) return;
    this.pauseOffset = this.getCurrentTime();
    if (this.hasLoadedAudio && this.audioEl) {
      this.audioEl.pause();
    }
    this.isPlaying = false;
    this.stopMetronome();
  }

  stop() {
    this.cancelCountIn();
    if (this.hasLoadedAudio && this.audioEl) {
      this.audioEl.pause();
      try {
        this.audioEl.currentTime = 0;
      } catch (e) {}
    }
    this.isPlaying = false;
    this.pauseOffset = 0;
    this.lastMediaTime = 0;
    this.stopMetronome();
  }

  seek(timeInSeconds) {
    this.cancelCountIn();
    const clamped = Math.max(0, Math.min(timeInSeconds, this.duration || 99999));
    this.pauseOffset = clamped;
    this.lastScheduledBeatKey = null;

    if (this.hasLoadedAudio && this.audioEl) {
      try {
        this.audioEl.currentTime = clamped;
      } catch (e) {}
      this.lastMediaTime = clamped;
      this.lastMediaPerfMs = performance.now();
    } else if (this.ctx) {
      this.synthStartTime = this.ctx.currentTime - (clamped / this.playbackRate);
    }
  }

  setSpeed(rate) {
    const newRate = Math.max(0.25, Math.min(2.0, Number(rate) || 1.0));
    // CRITICAL FIX: Read currentPos BEFORE updating this.playbackRate!
    const currentPos = this.getCurrentTime();
    this.playbackRate = newRate;

    if (this.hasLoadedAudio && this.audioEl) {
      this.audioEl.playbackRate = newRate;
      this.audioEl.preservesPitch = true;
      this.audioEl.mozPreservesPitch = true;
      this.audioEl.webkitPreservesPitch = true;
      this.lastMediaTime = this.audioEl.currentTime;
      this.lastMediaPerfMs = performance.now();
    } else if (this.isPlaying && this.ctx) {
      this.synthStartTime = this.ctx.currentTime - (currentPos / newRate);
    }
  }

  getCurrentTime() {
    if (!this.isPlaying) return this.pauseOffset;

    let rawTime = 0;
    if (this.hasLoadedAudio && this.audioEl) {
      const mediaT = this.audioEl.currentTime;
      // Smooth 60FPS sub-frame interpolation between browser media time ticks (capped to ±45ms)
      if (Math.abs(mediaT - this.lastMediaTime) > 0.001) {
        this.lastMediaTime = mediaT;
        this.lastMediaPerfMs = performance.now();
        rawTime = mediaT;
      } else {
        const dtSec = Math.min(0.045, Math.max(0, (performance.now() - this.lastMediaPerfMs) / 1000.0));
        rawTime = mediaT + (dtSec * this.playbackRate);
      }
      // Subtract browser output latency + user hardware latency so visuals align to ears
      const latencyComp = (this.getEstimatedOutputLatencySec() + this.hardwareLatencySec) * this.playbackRate;
      rawTime = Math.max(0, rawTime - latencyComp);
    } else if (this.ctx) {
      rawTime = Math.max(0, (this.ctx.currentTime - this.synthStartTime) * this.playbackRate);
    }
    return rawTime;
  }

  // --- Dynamic Measure-Aware Synthesized Metronome ---
  setMetronome(enabled, bpm = 120) {
    this.metronomeEnabled = Boolean(enabled);
    if (bpm) this.bpm = bpm;
    if (this.metronomeEnabled && this.isPlaying) {
      this.startMetronome();
    } else {
      this.stopMetronome();
    }
  }

  setCountIn(enabled) {
    this.countInEnabled = Boolean(enabled);
  }

  setMidiSynthEnabled(enabled) {
    this.midiSynthEnabled = Boolean(enabled);
  }

  _getNoiseBuffer() {
    if (!this.ctx) return null;
    if (this._noiseBuffer && this._noiseBuffer.sampleRate === this.ctx.sampleRate) {
      return this._noiseBuffer;
    }
    const len = Math.floor(this.ctx.sampleRate * 1.0);
    const buf = this.ctx.createBuffer(1, len, this.ctx.sampleRate);
    const ch = buf.getChannelData(0);
    for (let i = 0; i < len; i++) {
      ch[i] = Math.random() * 2 - 1;
    }
    this._noiseBuffer = buf;
    return buf;
  }

  startMetronome() {
    this.stopMetronome();
    this.lastScheduledBeatKey = null;
    this._scheduleMeasureMetronome();
  }

  _scheduleMeasureMetronome() {
    if (!this.metronomeEnabled || !this.isPlaying || !this.ctx) return;

    const nowAudio = this.getCurrentTime() + this.syncOffsetSec;
    const lookaheadSongSec = 0.12 * this.playbackRate;
    const windowEnd = nowAudio + lookaheadSongSec;

    if (this.measures && this.measures.length > 0) {
      // Find measures overlapping [nowAudio - 0.01, windowEnd]
      for (let i = 0; i < this.measures.length; i++) {
        const m = this.measures[i];
        if (m.end_sec < nowAudio - 0.02) continue;
        if (m.start_sec > windowEnd) break;

        const sig = m.signature || [4, 4];
        const num = Math.max(1, sig[0] || 4);
        const den = sig[1] || 4;
        // For compound meters (6/8, 9/8, 12/8) click dotted-quarter beats unless fast/slow
        const beatsInMeasure = (den === 8 && num % 3 === 0 && num >= 6) ? (num / 3) : num;
        const mDur = Math.max(0.05, m.end_sec - m.start_sec);

        for (let b = 0; b < beatsInMeasure; b++) {
          const beatSongT = m.start_sec + (b / beatsInMeasure) * mDur;
          if (beatSongT >= nowAudio - 0.005 && beatSongT <= windowEnd) {
            const key = `${m.index}_${b}`;
            if (key !== this.lastScheduledBeatKey) {
              this.lastScheduledBeatKey = key;
              const delayRealSec = Math.max(0, (beatSongT - nowAudio) / this.playbackRate);
              this.playClick(this.ctx.currentTime + delayRealSec, b === 0);
            }
          }
        }
      }
    } else {
      // Fallback uniform BPM click grid aligned to 0.0s
      const secPerBeat = 60.0 / Math.max(40, this.bpm || 120);
      const startBeatIdx = Math.max(0, Math.floor(nowAudio / secPerBeat));
      const endBeatIdx = Math.ceil(windowEnd / secPerBeat);
      for (let bIdx = startBeatIdx; bIdx <= endBeatIdx; bIdx++) {
        const beatSongT = bIdx * secPerBeat;
        if (beatSongT >= nowAudio - 0.005 && beatSongT <= windowEnd) {
          const key = `u_${bIdx}`;
          if (key !== this.lastScheduledBeatKey) {
            this.lastScheduledBeatKey = key;
            const delayRealSec = Math.max(0, (beatSongT - nowAudio) / this.playbackRate);
            this.playClick(this.ctx.currentTime + delayRealSec, (bIdx % 4) === 0);
          }
        }
      }
    }

    this.clickTimerId = setTimeout(() => this._scheduleMeasureMetronome(), 25);
  }

  stopMetronome() {
    if (this.clickTimerId) {
      clearTimeout(this.clickTimerId);
      this.clickTimerId = null;
    }
  }

  playClick(time, isAccent = false) {
    if (!this.ctx) return;
    const osc = this.ctx.createOscillator();
    const gain = this.ctx.createGain();

    osc.type = 'triangle';
    osc.frequency.setValueAtTime(isAccent ? 1320 : 880, time);

    gain.gain.setValueAtTime(this.metronomeVolume * (isAccent ? 1.0 : 0.7), time);
    gain.gain.exponentialRampToValueAtTime(0.001, time + 0.035);

    osc.connect(gain);
    gain.connect(this.ctx.destination);

    osc.start(time);
    osc.stop(time + 0.045);
  }

  // --- Refined Low-Latency Acoustic/Electronic Drum Kit Feedback (Muted by Default) ---
  triggerSyntheticDrum(padCode, velocity = 100) {
    if (!this.midiSynthEnabled) return;
    this.init();
    if (!this.ctx || !this.gainNode) return;

    const now = this.ctx.currentTime;
    const velFactor = Math.max(0.18, Math.min(1.0, (velocity / 127.0) ** 0.85));
    const noiseBuf = this._getNoiseBuffer();

    if (padCode === 'KICK') {
      // Warm acoustic-style punchy kick (sub sweep + damped low-mid beater click)
      const osc = this.ctx.createOscillator();
      const gain = this.ctx.createGain();
      osc.type = 'sine';
      osc.frequency.setValueAtTime(125, now);
      osc.frequency.exponentialRampToValueAtTime(48, now + 0.055);
      osc.frequency.exponentialRampToValueAtTime(34, now + 0.18);
      gain.gain.setValueAtTime(0.001, now);
      gain.gain.linearRampToValueAtTime(0.95 * velFactor, now + 0.003);
      gain.gain.exponentialRampToValueAtTime(0.001, now + 0.22);
      osc.connect(gain);
      gain.connect(this.gainNode);
      osc.start(now);
      osc.stop(now + 0.24);

      if (noiseBuf) {
        const click = this.ctx.createBufferSource();
        click.buffer = noiseBuf;
        const bp = this.ctx.createBiquadFilter();
        bp.type = 'bandpass';
        bp.frequency.setValueAtTime(1400, now);
        bp.Q.value = 1.2;
        const cg = this.ctx.createGain();
        cg.gain.setValueAtTime(0.28 * velFactor, now);
        cg.gain.exponentialRampToValueAtTime(0.001, now + 0.016);
        click.connect(bp);
        bp.connect(cg);
        cg.connect(this.gainNode);
        click.start(now, 0, 0.02);
      }
    } else if (padCode === 'SNARE_XSTICK') {
      // Woody rim cross-stick click
      const osc = this.ctx.createOscillator();
      const gain = this.ctx.createGain();
      osc.type = 'triangle';
      osc.frequency.setValueAtTime(1120, now);
      osc.frequency.exponentialRampToValueAtTime(480, now + 0.022);
      gain.gain.setValueAtTime(0.55 * velFactor, now);
      gain.gain.exponentialRampToValueAtTime(0.001, now + 0.032);
      osc.connect(gain);
      gain.connect(this.gainNode);
      osc.start(now);
      osc.stop(now + 0.038);
    } else if (padCode === 'SNARE' || padCode === 'SNARE_RIM') {
      // Filtered crisp snare wires (bandpass + highpass removes harsh raw static!)
      if (noiseBuf) {
        const noise = this.ctx.createBufferSource();
        noise.buffer = noiseBuf;
        const hp = this.ctx.createBiquadFilter();
        hp.type = 'highpass';
        hp.frequency.setValueAtTime(1050, now);
        const lp = this.ctx.createBiquadFilter();
        lp.type = 'lowpass';
        lp.frequency.setValueAtTime(padCode === 'SNARE_RIM' ? 7200 : 5800, now);
        const ng = this.ctx.createGain();
        ng.gain.setValueAtTime(0.001, now);
        ng.gain.linearRampToValueAtTime(0.55 * velFactor, now + 0.002);
        ng.gain.exponentialRampToValueAtTime(0.001, now + 0.145);
        noise.connect(hp);
        hp.connect(lp);
        lp.connect(ng);
        ng.connect(this.gainNode);
        noise.start(now, 0, 0.16);
      }

      // Snare drum shell body (pitched drop 220 -> 142 Hz)
      const osc = this.ctx.createOscillator();
      const og = this.ctx.createGain();
      osc.type = 'triangle';
      const baseHz = padCode === 'SNARE_RIM' ? 265 : 210;
      osc.frequency.setValueAtTime(baseHz, now);
      osc.frequency.exponentialRampToValueAtTime(baseHz * 0.66, now + 0.065);
      og.gain.setValueAtTime(0.58 * velFactor, now);
      og.gain.exponentialRampToValueAtTime(0.001, now + 0.095);
      osc.connect(og);
      og.connect(this.gainNode);
      osc.start(now);
      osc.stop(now + 0.11);
    } else if (padCode.startsWith('HH')) {
      const isOpen = padCode === 'HH_OPEN';
      const isPedal = padCode === 'HH_PEDAL';
      const dur = isOpen ? 0.28 : (isPedal ? 0.065 : 0.048);

      if (noiseBuf) {
        const noise = this.ctx.createBufferSource();
        noise.buffer = noiseBuf;
        const hp = this.ctx.createBiquadFilter();
        hp.type = 'highpass';
        hp.frequency.setValueAtTime(isPedal ? 5200 : 6800, now);
        const bp = this.ctx.createBiquadFilter();
        bp.type = 'peaking';
        bp.frequency.setValueAtTime(9200, now);
        bp.gain.value = 3.5;

        const gain = this.ctx.createGain();
        gain.gain.setValueAtTime(0.001, now);
        gain.gain.linearRampToValueAtTime((isOpen ? 0.34 : 0.30) * velFactor, now + 0.002);
        gain.gain.exponentialRampToValueAtTime(0.001, now + dur);

        noise.connect(hp);
        hp.connect(bp);
        bp.connect(gain);
        gain.connect(this.gainNode);
        noise.start(now, 0, dur + 0.015);
      }
    } else if (padCode.startsWith('TOM')) {
      // Tuned mesh tom with natural shell resonance + soft attack
      const freq = padCode === 'TOM1' ? 195 : padCode === 'TOM2' ? 148 : 104;
      const osc = this.ctx.createOscillator();
      const gain = this.ctx.createGain();
      osc.type = 'triangle';
      osc.frequency.setValueAtTime(freq, now);
      osc.frequency.exponentialRampToValueAtTime(freq * 0.54, now + 0.19);
      gain.gain.setValueAtTime(0.001, now);
      gain.gain.linearRampToValueAtTime(0.72 * velFactor, now + 0.003);
      gain.gain.exponentialRampToValueAtTime(0.001, now + 0.24);
      osc.connect(gain);
      gain.connect(this.gainNode);
      osc.start(now);
      osc.stop(now + 0.26);

      if (noiseBuf) {
        const atk = this.ctx.createBufferSource();
        atk.buffer = noiseBuf;
        const bp = this.ctx.createBiquadFilter();
        bp.type = 'bandpass';
        bp.frequency.setValueAtTime(freq * 6, now);
        bp.Q.value = 1.4;
        const ag = this.ctx.createGain();
        ag.gain.setValueAtTime(0.18 * velFactor, now);
        ag.gain.exponentialRampToValueAtTime(0.001, now + 0.018);
        atk.connect(bp);
        bp.connect(ag);
        ag.connect(this.gainNode);
        atk.start(now, 0, 0.025);
      }
    } else if (padCode === 'CRASH' || padCode === 'RIDE') {
      const isRide = padCode === 'RIDE';
      const dur = isRide ? 0.36 : 0.68;
      if (noiseBuf) {
        const noise = this.ctx.createBufferSource();
        noise.buffer = noiseBuf;
        const hp = this.ctx.createBiquadFilter();
        hp.type = 'highpass';
        hp.frequency.setValueAtTime(isRide ? 5200 : 3800, now);
        const lp = this.ctx.createBiquadFilter();
        lp.type = 'lowpass';
        lp.frequency.setValueAtTime(11500, now);

        const gain = this.ctx.createGain();
        gain.gain.setValueAtTime(0.001, now);
        gain.gain.linearRampToValueAtTime((isRide ? 0.26 : 0.38) * velFactor, now + 0.004);
        gain.gain.exponentialRampToValueAtTime(0.001, now + dur);

        noise.connect(hp);
        hp.connect(lp);
        lp.connect(gain);
        gain.connect(this.gainNode);
        noise.start(now, 0, dur + 0.02);
      }

      // Subtle metallic bell shimmer (gives Ride a clean ping & Crash a bronze ring)
      const bell = this.ctx.createOscillator();
      const bg = this.ctx.createGain();
      bell.type = 'sine';
      bell.frequency.setValueAtTime(isRide ? 3320 : 2480, now);
      bg.gain.setValueAtTime((isRide ? 0.14 : 0.07) * velFactor, now);
      bg.gain.exponentialRampToValueAtTime(0.001, now + (isRide ? 0.18 : 0.24));
      bell.connect(bg);
      bg.connect(this.gainNode);
      bell.start(now);
      bell.stop(now + 0.26);
    }
  }
}
