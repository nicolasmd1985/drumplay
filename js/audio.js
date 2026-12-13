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
      this.gainNode = this.ctx.createGain();
      this.gainNode.gain.value = 0.9;
      this.gainNode.connect(this.ctx.destination);

      this.backingGainNode = this.ctx.createGain();
      this.backingGainNode.gain.value = 0.85;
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

  // --- Synthetic Low-Latency Drum Feedback for Alesis Nitro Mesh & Virtual Pads ---
  triggerSyntheticDrum(padCode, velocity = 100) {
    this.init();
    const now = this.ctx.currentTime;
    const velFactor = Math.max(0.2, Math.min(1.0, velocity / 127.0));

    if (padCode === 'KICK') {
      const osc = this.ctx.createOscillator();
      const gain = this.ctx.createGain();
      osc.frequency.setValueAtTime(135, now);
      osc.frequency.exponentialRampToValueAtTime(34, now + 0.12);
      gain.gain.setValueAtTime(1.0 * velFactor, now);
      gain.gain.exponentialRampToValueAtTime(0.001, now + 0.15);
      osc.connect(gain);
      gain.connect(this.gainNode);
      osc.start(now);
      osc.stop(now + 0.16);
    } else if (padCode === 'SNARE_XSTICK') {
      const osc = this.ctx.createOscillator();
      const gain = this.ctx.createGain();
      osc.type = 'triangle';
      osc.frequency.setValueAtTime(1450, now);
      osc.frequency.exponentialRampToValueAtTime(650, now + 0.025);
      gain.gain.setValueAtTime(0.75 * velFactor, now);
      gain.gain.exponentialRampToValueAtTime(0.001, now + 0.035);
      osc.connect(gain);
      gain.connect(this.gainNode);
      osc.start(now);
      osc.stop(now + 0.04);
    } else if (padCode === 'SNARE' || padCode === 'SNARE_RIM') {
      const bufferSize = Math.floor(this.ctx.sampleRate * 0.15);
      const buffer = this.ctx.createBuffer(1, bufferSize, this.ctx.sampleRate);
      const data = buffer.getChannelData(0);
      for (let i = 0; i < bufferSize; i++) data[i] = Math.random() * 2 - 1;

      const noise = this.ctx.createBufferSource();
      noise.buffer = buffer;
      const noiseGain = this.ctx.createGain();
      noiseGain.gain.setValueAtTime(0.8 * velFactor, now);
      noiseGain.gain.exponentialRampToValueAtTime(0.01, now + 0.12);
      noise.connect(noiseGain);
      noiseGain.connect(this.gainNode);
      noise.start(now);

      const osc = this.ctx.createOscillator();
      const oscGain = this.ctx.createGain();
      osc.frequency.setValueAtTime(padCode === 'SNARE_RIM' ? 240 : 185, now);
      oscGain.gain.setValueAtTime(0.55 * velFactor, now);
      oscGain.gain.exponentialRampToValueAtTime(0.01, now + 0.08);
      osc.connect(oscGain);
      oscGain.connect(this.gainNode);
      osc.start(now);
      osc.stop(now + 0.12);
    } else if (padCode.startsWith('HH')) {
      const dur = padCode === 'HH_OPEN' ? 0.25 : 0.055;
      const bufferSize = Math.floor(this.ctx.sampleRate * dur);
      const buffer = this.ctx.createBuffer(1, bufferSize, this.ctx.sampleRate);
      const data = buffer.getChannelData(0);
      for (let i = 0; i < bufferSize; i++) data[i] = Math.random() * 2 - 1;

      const noise = this.ctx.createBufferSource();
      noise.buffer = buffer;

      const filter = this.ctx.createBiquadFilter();
      filter.type = 'highpass';
      filter.frequency.setValueAtTime(7000, now);

      const gain = this.ctx.createGain();
      gain.gain.setValueAtTime(0.6 * velFactor, now);
      gain.gain.exponentialRampToValueAtTime(0.001, now + dur);

      noise.connect(filter);
      filter.connect(gain);
      gain.connect(this.gainNode);
      noise.start(now);
    } else if (padCode.startsWith('TOM')) {
      const freq = padCode === 'TOM1' ? 165 : padCode === 'TOM2' ? 125 : 88;
      const osc = this.ctx.createOscillator();
      const gain = this.ctx.createGain();
      osc.frequency.setValueAtTime(freq, now);
      osc.frequency.exponentialRampToValueAtTime(freq * 0.42, now + 0.2);
      gain.gain.setValueAtTime(0.9 * velFactor, now);
      gain.gain.exponentialRampToValueAtTime(0.001, now + 0.22);
      osc.connect(gain);
      gain.connect(this.gainNode);
      osc.start(now);
      osc.stop(now + 0.23);
    } else if (padCode === 'CRASH' || padCode === 'RIDE') {
      const dur = padCode === 'CRASH' ? 0.55 : 0.35;
      const bufferSize = Math.floor(this.ctx.sampleRate * dur);
      const buffer = this.ctx.createBuffer(1, bufferSize, this.ctx.sampleRate);
      const data = buffer.getChannelData(0);
      for (let i = 0; i < bufferSize; i++) data[i] = Math.random() * 2 - 1;

      const noise = this.ctx.createBufferSource();
      noise.buffer = buffer;
      const filter = this.ctx.createBiquadFilter();
      filter.type = 'highpass';
      filter.frequency.setValueAtTime(padCode === 'RIDE' ? 5800 : 4500, now);

      const gain = this.ctx.createGain();
      gain.gain.setValueAtTime(0.68 * velFactor, now);
      gain.gain.exponentialRampToValueAtTime(0.001, now + dur);

      noise.connect(filter);
      filter.connect(gain);
      gain.connect(this.gainNode);
      noise.start(now);
    }
  }
}
