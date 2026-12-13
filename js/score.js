/**
 * DrumPlay - PAS 5-Line Stave Canvas Drum Score Renderer & Gameplay Engine
 * =========================================================================
 * - True Percussive Arts Society (PAS) 5-line drum notation layout (0.0..4.0)
 * - Dynamic warped measure barlines, beat subdivisions, time signatures, BPM & section markers
 * - Musical dynamics: Ghost notes (smaller/parenthesized), Accents (>), Flams/Grace notes, Open HH ('o')
 * - Chord-aware Wait Mode (waits for ALL simultaneous drum hits within ±25 ms)
 * - Preserves live sync calibration offset across rewinds & resets
 * - Supports optional Count-In overlay & Measure-Based Looping
 */
class ScoreCanvas {
  constructor(canvasElement) {
    this.canvas = canvasElement;
    this.ctx = canvasElement.getContext('2d');

    // Track data
    this.notes = [];
    this.measures = [];
    this.audioTransients = [];
    this.bpm = 120;
    this.durationSec = 0;
    this.syncMethodLabel = '';

    // Viewport & Render params
    this.impactX = 165;
    this.pixelsPerSecond = 260;

    // PAS 5-Line Stave geometry (dynamically centered on resize)
    this.staveLineSpacing = 22;
    this.staveTop1 = 130;
    this.noteWidth = 28;
    this.noteHeight = 12;

    // Game loop state
    this.currentTimeSec = 0;
    this.syncOffsetSec = 0.0;
    this.playbackRate = 1.0;
    this.isPlaying = false;
    this.countInNumber = 0;

    // Hit Scoring State
    this.score = 0;
    this.combo = 0;
    this.totalHits = 0;
    this.totalNotes = 0;
    this.hitAccuracyPercent = 100;

    // Modes & Features
    this.isWaitMode = false;
    this.waitingChord = []; // Array of simultaneous notes waiting to be hit
    this.loopEnabled = false;
    this.loopStartSec = 0;
    this.loopEndSec = 0;

    // Callbacks
    this.onWaitModeStateChange = null;
    this.onScoreUpdate = null;

    // Unified PAS 5-line vertical position fallback (fixes legacy JSONs too)
    this.PAS_LINE_BY_PAD = {
      CRASH: -1.0,
      HH_CLOSED: -0.5,
      HH_OPEN: -0.5,
      RIDE: 0.0,
      TOM1: 0.5,
      TOM2: 1.0,
      SNARE: 1.5,
      SNARE_RIM: 1.5,
      SNARE_XSTICK: 1.5,
      TOM3: 2.5,
      KICK: 3.5,
      HH_PEDAL: 4.5,
    };

    this.PAD_COLOR_MAP = {
      KICK: '#10B981',
      SNARE: '#EF4444',
      SNARE_RIM: '#F87171',
      SNARE_XSTICK: '#FB7185',
      HH_CLOSED: '#3B82F6',
      HH_OPEN: '#60A5FA',
      HH_PEDAL: '#2563EB',
      TOM1: '#F59E0B',
      TOM2: '#EAB308',
      TOM3: '#A855F7',
      CRASH: '#06B6D4',
      RIDE: '#EC4899',
    };

    this.resize();
    window.addEventListener('resize', () => this.resize());
  }

  resize() {
    const parent = this.canvas.parentElement;
    if (!parent) return;
    const dpr = window.devicePixelRatio || 1;
    this.width = parent.clientWidth;
    this.height = parent.clientHeight;
    this.canvas.width = Math.max(1, Math.floor(this.width * dpr));
    this.canvas.height = Math.max(1, Math.floor(this.height * dpr));
    this.ctx.setTransform(dpr, 0, 0, dpr, 0, 0);

    // Center the 5-line stave vertically with plenty of room for Crash (-1.0) & Pedal (4.5)
    const staveSpan = 4 * this.staveLineSpacing;
    this.staveTop1 = Math.max(96, Math.round((this.height - staveSpan) / 2) + 8);

    // Cache impact line gradient once per resize (avoids 60FPS allocation)
    const grad = this.ctx.createLinearGradient(0, 0, 0, this.height);
    grad.addColorStop(0, 'rgba(6, 182, 212, 0.08)');
    grad.addColorStop(0.5, 'rgba(6, 182, 212, 0.95)');
    grad.addColorStop(1, 'rgba(6, 182, 212, 0.08)');
    this.impactGradient = grad;
  }

  _findFirstNoteIndex(minTimeSec) {
    const arr = this.notes;
    let lo = 0;
    let hi = arr.length;
    while (lo < hi) {
      const mid = (lo + hi) >>> 1;
      if (arr[mid].timestamp_sec < minTimeSec) lo = mid + 1;
      else hi = mid;
    }
    return lo;
  }

  getApproachingNotes(effectiveTimeSec, lookaheadSec = 0.32) {
    if (this.waitingChord && this.waitingChord.length > 0) return this.waitingChord;
    const res = [];
    const startIdx = this._findFirstNoteIndex(effectiveTimeSec);
    const maxT = effectiveTimeSec + lookaheadSec;
    for (let i = startIdx; i < this.notes.length; i++) {
      const n = this.notes[i];
      if (n.timestamp_sec > maxT) break;
      if (!n.hit) res.push(n);
    }
    return res;
  }

  _resolvePasLine(note) {
    const pad = note.pad_code || '';
    // Always enforce PAS standard positions if legacy out-of-range coordinates (e.g. Kick=9, Snare=5) exist
    if (note.stave_line !== undefined && note.stave_line >= -1.5 && note.stave_line <= 4.6) {
      return note.stave_line;
    }
    return this.PAS_LINE_BY_PAD[pad] !== undefined ? this.PAS_LINE_BY_PAD[pad] : 1.5;
  }

  loadTrackData(trackDataset) {
    this.notes = (trackDataset.notes || []).map(n => ({
      ...n,
      hit: false,
      timestamp_sec: n.timestamp_sec !== undefined ? n.timestamp_sec : (n.timestamp_ms / 1000.0),
      stave_line: this._resolvePasLine(n),
    }));

    this.measures = Array.isArray(trackDataset.measures) ? trackDataset.measures : [];
    this.audioTransients = [];
    this.bpm = trackDataset.bpm || 120;
    this.durationSec = trackDataset.duration_sec || (this.notes.length ? this.notes[this.notes.length - 1].timestamp_sec + 2 : 60);
    this.totalNotes = this.notes.length;
    const srcLabel = (trackDataset.score_source || 'PARTITURA PAS').toUpperCase();
    this.syncMethodLabel = trackDataset.songsterr_verified
      ? `PARTITURA HÍBRIDA PAS (${srcLabel} • VALIDADO AUDIO ${trackDataset.match_score_pct || '—'}%)`
      : 'TRANSCRIPCIÓN AUTOMÁTICA DSP (HPSS MULTI-BANDA)';

    this.resetScore();
  }

  /**
   * Resets gameplay hit flags and score counters WITHOUT erasing the user's live syncOffsetSec!
   */
  resetScore() {
    this.score = 0;
    this.combo = 0;
    this.totalHits = 0;
    this.hitAccuracyPercent = 100;
    this.waitingChord = [];
    this.notes.forEach(n => { n.hit = false; });
    if (this.onScoreUpdate) this.onScoreUpdate(this.score, this.combo, this.hitAccuracyPercent);
  }

  resetHitsFrom(timeSec) {
    this.waitingChord = [];
    for (const n of this.notes) {
      if (n.timestamp_sec >= timeSec - 0.05) {
        n.hit = false;
      }
    }
  }

  setSyncOffsetMs(offsetMs) {
    this.syncOffsetSec = (Number(offsetMs) || 0) / 1000.0;
  }

  setWaitMode(enabled) {
    this.isWaitMode = Boolean(enabled);
    if (!this.isWaitMode) this.waitingChord = [];
  }

  setCountInNumber(num) {
    this.countInNumber = num || 0;
  }

  setLoopRegion(enabled, startSec = 0, endSec = 10) {
    this.loopEnabled = Boolean(enabled);
    this.loopStartSec = Math.max(0, startSec);
    this.loopEndSec = Math.max(this.loopStartSec + 0.5, endSec);
  }

  setLoopMeasures(enabled, startMeasure1Based, endMeasure1Based) {
    if (!enabled) {
      this.loopEnabled = false;
      return { startSec: 0, endSec: 0 };
    }
    const sIdx = Math.max(0, (parseInt(startMeasure1Based, 10) || 1) - 1);
    const eIdx = Math.max(sIdx, (parseInt(endMeasure1Based, 10) || (sIdx + 4)) - 1);

    let startSec = 0;
    let endSec = 10;
    if (this.measures.length > 0) {
      const mStart = this.measures[Math.min(sIdx, this.measures.length - 1)];
      const mEnd = this.measures[Math.min(eIdx, this.measures.length - 1)];
      startSec = mStart.start_sec;
      endSec = mEnd.end_sec;
    } else {
      const secPerM = (60.0 / Math.max(40, this.bpm)) * 4;
      startSec = sIdx * secPerM;
      endSec = (eIdx + 1) * secPerM;
    }
    this.setLoopRegion(true, startSec, endSec);
    return { startSec, endSec };
  }

  getCurrentMeasureIndex(timeSec) {
    if (this.measures.length > 0) {
      for (let i = 0; i < this.measures.length; i++) {
        if (timeSec < this.measures[i].end_sec) return i;
      }
      return this.measures.length - 1;
    }
    const secPerM = (60.0 / Math.max(40, this.bpm)) * 4;
    return Math.max(0, Math.floor(timeSec / secPerM));
  }

  render(currentTimeSec, isPlaying) {
    const effectiveTimeSec = Math.max(0, currentTimeSec + this.syncOffsetSec);
    this.currentTimeSec = effectiveTimeSec;
    this.isPlaying = isPlaying;

    // Chord-aware Wait Mode check
    if (this.isWaitMode && this.isPlaying) {
      const chord = this.findApproachingWaitChord(effectiveTimeSec);
      if (chord.length > 0) {
        this.waitingChord = chord;
        if (this.onWaitModeStateChange) {
          this.onWaitModeStateChange(true, chord);
        }
      }
    }

    this.drawBackground();
    this.drawStave(this.staveTop1, this.syncMethodLabel || 'PARTITURA OFICIAL PAS', '#06b6d4');
    this.drawMeasureGrid();
    if (this.loopEnabled) this.drawLoopRegion();
    this.drawStaveNotes(this.notes, this.staveTop1, effectiveTimeSec);
    this.drawImpactLine();
    if (this.countInNumber > 0) this.drawCountInOverlay();
  }

  drawBackground() {
    this.ctx.clearRect(0, 0, this.width, this.height);
    this.ctx.fillStyle = '#080b12';
    this.ctx.fillRect(0, 0, this.width, this.height);
  }

  drawStave(staveTopY, labelText, labelColor) {
    const ctx = this.ctx;
    ctx.lineWidth = 1.5;
    ctx.strokeStyle = 'rgba(255, 255, 255, 0.18)';

    // Track Header Badge
    ctx.font = '700 11px "Outfit", sans-serif';
    ctx.fillStyle = labelColor;
    ctx.textAlign = 'left';
    ctx.fillText(labelText, 16, 24);

    // 5 Standard PAS Horizontal Stave Lines (line = 0, 1, 2, 3, 4)
    for (let i = 0; i < 5; i++) {
      const y = staveTopY + (i * this.staveLineSpacing);
      ctx.beginPath();
      ctx.moveTo(0, y);
      ctx.lineTo(this.width, y);
      ctx.stroke();
    }

    // Left-edge subtle PAS pitch guide labels
    ctx.font = '600 9px "JetBrains Mono", monospace';
    ctx.fillStyle = 'rgba(148, 163, 184, 0.45)';
    ctx.textAlign = 'left';
    const guides = [
      { label: 'CR', line: -1.0 },
      { label: 'HH', line: -0.5 },
      { label: 'RD', line: 0.0 },
      { label: 'S', line: 1.5 },
      { label: 'T3', line: 2.5 },
      { label: 'K', line: 3.5 },
    ];
    for (const g of guides) {
      const gy = staveTopY + g.line * this.staveLineSpacing;
      ctx.fillText(g.label, 10, gy + 3);
    }
  }

  drawMeasureGrid() {
    const ctx = this.ctx;
    const minVisSec = this.currentTimeSec - (this.impactX / this.pixelsPerSecond) - 1.0;
    const maxVisSec = this.currentTimeSec + ((this.width - this.impactX) / this.pixelsPerSecond) + 1.0;

    ctx.textAlign = 'left';

    if (this.measures && this.measures.length > 0) {
      let prevSigKey = '';
      let prevBpm = 0;

      for (let i = 0; i < this.measures.length; i++) {
        const m = this.measures[i];
        const sig = m.signature || [4, 4];
        const sigKey = `${sig[0]}/${sig[1]}`;
        const sigChanged = sigKey !== prevSigKey;
        const bpmChanged = Math.abs((m.bpm || 0) - prevBpm) >= 2;
        prevSigKey = sigKey;
        prevBpm = m.bpm || prevBpm;

        if (m.end_sec < minVisSec) continue;
        if (m.start_sec > maxVisSec) break;

        const x = this.impactX + (m.start_sec - this.currentTimeSec) * this.pixelsPerSecond;
        const mDur = Math.max(0.05, m.end_sec - m.start_sec);

        // Barline
        if (x >= -20 && x <= this.width + 20) {
          ctx.strokeStyle = 'rgba(255, 255, 255, 0.16)';
          ctx.lineWidth = 1.25;
          ctx.beginPath();
          ctx.moveTo(x, this.staveTop1 - 36);
          ctx.lineTo(x, this.staveTop1 + 4 * this.staveLineSpacing + 24);
          ctx.stroke();

          // Measure number
          ctx.font = '600 10px "JetBrains Mono", monospace';
          ctx.fillStyle = 'rgba(255, 255, 255, 0.38)';
          ctx.fillText(`M${i + 1}`, x + 4, this.staveTop1 - 40);

          // Section Marker (Intro, Verse 1, Chorus 1, Solo...)
          if (m.marker) {
            ctx.font = '700 11px "Outfit", sans-serif';
            ctx.fillStyle = '#38bdf8';
            ctx.fillText(m.marker.toUpperCase(), x + 4, this.staveTop1 - 56);
          }

          // Time signature / BPM change badge
          if (sigChanged || bpmChanged) {
            ctx.font = '700 9.5px "JetBrains Mono", monospace';
            ctx.fillStyle = '#fbbf24';
            const badge = sigChanged ? `${sigKey} · ${Math.round(m.bpm)}♩` : `${Math.round(m.bpm)}♩`;
            ctx.fillText(badge, x + 32, this.staveTop1 - 40);
          }
        }

        // Subtle beat subdivisions inside measure
        const numBeats = Math.max(1, sig[0] || 4);
        ctx.strokeStyle = 'rgba(255, 255, 255, 0.045)';
        ctx.lineWidth = 1;
        for (let b = 1; b < numBeats; b++) {
          const bt = m.start_sec + (b / numBeats) * mDur;
          const bx = this.impactX + (bt - this.currentTimeSec) * this.pixelsPerSecond;
          if (bx >= 0 && bx <= this.width) {
            ctx.beginPath();
            ctx.moveTo(bx, this.staveTop1);
            ctx.lineTo(bx, this.staveTop1 + 4 * this.staveLineSpacing);
            ctx.stroke();
          }
        }
      }
      return;
    }

    // Fallback uniform 4/4 grid when no measures[] array exists
    const secondsPerMeasure = (60.0 / Math.max(40, this.bpm)) * 4;
    const pixelsPerMeasure = secondsPerMeasure * this.pixelsPerSecond;
    const startMeasure = Math.floor((this.currentTimeSec - (this.impactX / this.pixelsPerSecond)) / secondsPerMeasure);
    const endMeasure = startMeasure + Math.ceil(this.width / pixelsPerMeasure) + 2;

    ctx.font = '10px "JetBrains Mono", monospace';
    ctx.fillStyle = 'rgba(255, 255, 255, 0.25)';
    ctx.strokeStyle = 'rgba(255, 255, 255, 0.09)';
    ctx.lineWidth = 1;

    for (let m = Math.max(0, startMeasure); m <= endMeasure; m++) {
      const mTimeSec = m * secondsPerMeasure;
      const x = this.impactX + (mTimeSec - this.currentTimeSec) * this.pixelsPerSecond;
      if (x >= 0 && x <= this.width) {
        ctx.beginPath();
        ctx.moveTo(x, this.staveTop1 - 30);
        ctx.lineTo(x, this.staveTop1 + 4 * this.staveLineSpacing + 20);
        ctx.stroke();
        ctx.fillText(`M${m + 1}`, x + 5, this.staveTop1 - 34);
      }
    }
  }

  drawLoopRegion() {
    const ctx = this.ctx;
    const startX = this.impactX + (this.loopStartSec - this.currentTimeSec) * this.pixelsPerSecond;
    const endX = this.impactX + (this.loopEndSec - this.currentTimeSec) * this.pixelsPerSecond;

    if (endX >= 0 && startX <= this.width) {
      ctx.fillStyle = 'rgba(59, 130, 246, 0.11)';
      ctx.fillRect(Math.max(0, startX), 0, Math.max(0, Math.min(this.width, endX) - Math.max(0, startX)), this.height);

      ctx.strokeStyle = '#3b82f6';
      ctx.lineWidth = 2;
      ctx.beginPath();
      if (startX >= 0 && startX <= this.width) {
        ctx.moveTo(startX, 0); ctx.lineTo(startX, this.height);
      }
      if (endX >= 0 && endX <= this.width) {
        ctx.moveTo(endX, 0); ctx.lineTo(endX, this.height);
      }
      ctx.stroke();
    }
  }

  drawImpactLine() {
    const ctx = this.ctx;

    // Lightweight translucent outer glow (avoids expensive Linux Chrome software shadowBlur at 60FPS)
    ctx.strokeStyle = 'rgba(6, 182, 212, 0.22)';
    ctx.lineWidth = 10;
    ctx.beginPath();
    ctx.moveTo(this.impactX, 14);
    ctx.lineTo(this.impactX, this.height - 14);
    ctx.stroke();

    ctx.strokeStyle = this.impactGradient || '#06b6d4';
    ctx.lineWidth = 3.2;
    ctx.beginPath();
    ctx.moveTo(this.impactX, 14);
    ctx.lineTo(this.impactX, this.height - 14);
    ctx.stroke();

    // Impact target nodes on the 5 PAS stave lines
    for (let i = 0; i < 5; i++) {
      const y = this.staveTop1 + (i * this.staveLineSpacing);
      ctx.fillStyle = 'rgba(6, 182, 212, 0.35)';
      ctx.beginPath();
      ctx.arc(this.impactX, y, 4.5, 0, Math.PI * 2);
      ctx.fill();
      ctx.strokeStyle = '#06b6d4';
      ctx.lineWidth = 1.5;
      ctx.stroke();
    }
  }

  drawCountInOverlay() {
    const ctx = this.ctx;
    ctx.save();
    ctx.fillStyle = 'rgba(8, 11, 18, 0.55)';
    ctx.fillRect(0, 0, this.width, this.height);
    ctx.font = '800 72px "Outfit", sans-serif';
    ctx.fillStyle = '#06b6d4';
    ctx.textAlign = 'center';
    ctx.textBaseline = 'middle';
    ctx.shadowColor = '#06b6d4';
    ctx.shadowBlur = 24;
    ctx.fillText(String(this.countInNumber), this.width / 2, this.height / 2);
    ctx.restore();
  }

  drawStaveNotes(notesArray, staveTopY, renderTimeSec, overrideColor = null) {
    const ctx = this.ctx;
    const waitSet = this.waitingChord.length ? new Set(this.waitingChord) : null;
    const minVisSec = renderTimeSec - ((this.impactX + 55) / this.pixelsPerSecond);
    const maxVisSec = renderTimeSec + ((this.width - this.impactX + 55) / this.pixelsPerSecond);
    const startIdx = (notesArray === this.notes) ? this._findFirstNoteIndex(minVisSec) : 0;

    for (let i = startIdx; i < notesArray.length; i++) {
      const note = notesArray[i];
      if (note.timestamp_sec > maxVisSec) break;
      const deltaSec = note.timestamp_sec - renderTimeSec;
      const x = this.impactX + (deltaSec * this.pixelsPerSecond);

      if (x < -50 || x > this.width + 50) continue;

      const lineIdx = note.stave_line !== undefined ? note.stave_line : 1.5;
      const y = staveTopY + (lineIdx * this.staveLineSpacing);
      const padCode = note.pad_code || '';
      const isOpenHH = padCode === 'HH_OPEN';
      const isClosedHH = padCode === 'HH_CLOSED' || padCode === 'HH_PEDAL';
      const isCymbal = isOpenHH || isClosedHH || padCode === 'CRASH' || padCode === 'RIDE';
      const isGhost = Boolean(note.ghost);
      const isAccent = Boolean(note.accent);
      const isGrace = Boolean(note.grace);
      const isWaiting = Boolean(waitSet && waitSet.has(note));

      const noteColor = overrideColor || this.PAD_COLOR_MAP[padCode] || note.color || '#3b82f6';
      const scale = isGrace ? 0.68 : (isGhost ? 0.78 : 1.0);
      const nw = this.noteWidth * scale;
      const nh = this.noteHeight * scale;

      ctx.save();
      ctx.translate(x, y);

      if (note.hit) {
        ctx.globalAlpha = 0.22;
      } else if (isGhost || isGrace) {
        ctx.globalAlpha = 0.72;
      }

      // Fast halo highlight (replaces heavy per-note software shadowBlur)
      if (!note.hit && (Math.abs(deltaSec) < 0.05 || isWaiting)) {
        ctx.strokeStyle = isWaiting ? 'rgba(255,255,255,0.65)' : noteColor;
        ctx.lineWidth = isWaiting ? 6 : 5;
        ctx.globalAlpha = isWaiting ? 0.55 : 0.35;
        this.drawRoundedRect(ctx, -nw / 2 - 2, -nh / 2 - 2, nw + 4, nh + 4, 6);
        ctx.stroke();
        ctx.globalAlpha = note.hit ? 0.22 : (isGhost || isGrace ? 0.72 : 1.0);
      }

      // Ledger line for Crash above stave
      if (lineIdx <= -0.9) {
        ctx.strokeStyle = 'rgba(255, 255, 255, 0.35)';
        ctx.lineWidth = 1.4;
        ctx.beginPath();
        ctx.moveTo(-nw * 0.7, 0);
        ctx.lineTo(nw * 0.7, 0);
        ctx.stroke();
      }

      // Stem: cymbals & snare/toms stem UP; Kick & HH Pedal stem DOWN (PAS standard!)
      ctx.strokeStyle = noteColor;
      ctx.lineWidth = isGrace ? 1.4 : 2;
      ctx.beginPath();
      if (lineIdx >= 3.0) {
        ctx.moveTo(-nw / 2 + 3, 0);
        ctx.lineTo(-nw / 2 + 3, 18 * scale);
      } else {
        ctx.moveTo(nw / 2 - 3, 0);
        ctx.lineTo(nw / 2 - 3, -18 * scale);
        if (isGrace) {
          // Flam slash across stem
          ctx.moveTo(nw / 2 - 7, -14 * scale);
          ctx.lineTo(nw / 2 + 2, -8 * scale);
        }
      }
      ctx.stroke();

      // Note head rendering
      if (isOpenHH) {
        ctx.fillStyle = 'rgba(96, 165, 250, 0.25)';
        this.drawRoundedRect(ctx, -nw / 2, -nh / 2, nw, nh, 4);
        ctx.fill();
        ctx.strokeStyle = '#60A5FA';
        ctx.lineWidth = isWaiting ? 3 : 2.2;
        ctx.stroke();

        // Open 'o' articulation circle above note
        ctx.beginPath();
        ctx.arc(0, -18, 4.5, 0, Math.PI * 2);
        ctx.strokeStyle = '#60A5FA';
        ctx.lineWidth = 1.8;
        ctx.stroke();
      } else {
        ctx.fillStyle = noteColor;
        this.drawRoundedRect(ctx, -nw / 2, -nh / 2, nw, nh, isCymbal ? 2 : 5);
        ctx.fill();
        if (note.hybrid_inferred) {
          ctx.setLineDash([3, 2]);
          ctx.strokeStyle = '#22d3ee';
          ctx.lineWidth = 1.8;
          ctx.stroke();
          ctx.setLineDash([]);
        } else {
          ctx.strokeStyle = isWaiting ? '#ffffff' : 'rgba(255,255,255,0.85)';
          ctx.lineWidth = isWaiting ? 3 : 1;
          ctx.stroke();
        }
      }

      // Ghost note parentheses ( )
      if (isGhost) {
        ctx.fillStyle = 'rgba(255, 255, 255, 0.8)';
        ctx.font = '700 11px "Outfit", sans-serif';
        ctx.textAlign = 'center';
        ctx.textBaseline = 'middle';
        ctx.fillText('(', -nw / 2 - 4, 0.5);
        ctx.fillText(')', nw / 2 + 4, 0.5);
      }

      // Accent chevron '>' above note
      if (isAccent) {
        ctx.strokeStyle = '#facc15';
        ctx.lineWidth = 1.8;
        ctx.beginPath();
        const ay = lineIdx >= 3.0 ? 25 : -24;
        ctx.moveTo(-5, ay - 3);
        ctx.lineTo(5, ay);
        ctx.lineTo(-5, ay + 3);
        ctx.stroke();
      }

      // Pad label inside Note Head
      ctx.fillStyle = isOpenHH ? '#93c5fd' : '#ffffff';
      ctx.font = `bold ${isGhost || isGrace ? 7.5 : 8.5}px "Outfit", sans-serif`;
      ctx.textAlign = 'center';
      ctx.textBaseline = 'middle';
      let symbol = '';
      if (isOpenHH) symbol = 'O';
      else if (padCode === 'HH_PEDAL') symbol = 'HP';
      else if (isClosedHH) symbol = 'HH';
      else if (padCode === 'TOM1') symbol = 'T1';
      else if (padCode === 'TOM2') symbol = 'T2';
      else if (padCode === 'TOM3') symbol = 'T3';
      else if (padCode === 'RIDE') symbol = 'RD';
      else if (padCode === 'CRASH') symbol = 'CR';
      else if (padCode === 'SNARE_XSTICK') symbol = 'X';
      else if (padCode === 'SNARE' || padCode === 'SNARE_RIM') symbol = 'S';
      else if (padCode === 'KICK') symbol = 'K';

      if (symbol) {
        ctx.fillText(symbol, 0, 0.5);
      }

      ctx.restore();
    }
  }

  drawRoundedRect(ctx, x, y, width, height, radius) {
    ctx.beginPath();
    ctx.moveTo(x + radius, y);
    ctx.lineTo(x + width - radius, y);
    ctx.quadraticCurveTo(x + width, y, x + width, y + radius);
    ctx.lineTo(x + width, y + height - radius);
    ctx.quadraticCurveTo(x + width, y + height, x + width - radius, y + height);
    ctx.lineTo(x + radius, y + height);
    ctx.quadraticCurveTo(x, y + height, x, y + height - radius);
    ctx.lineTo(x, y + radius);
    ctx.quadraticCurveTo(x, y, x + radius, y);
    ctx.closePath();
  }

  registerUserHit(hitData) {
    if (!this.notes.length) return null;

    const hitTimeSec = this.currentTimeSec;
    // Scale timing window sensibly when practicing slow (50%/75%)
    const rateScale = Math.max(0.6, Math.min(1.25, this.playbackRate));
    const maxWindow = 0.16 * rateScale;

    let closestNote = null;
    let minDelta = 999;

    // Prioritize notes in active waitingChord when Wait Mode is paused
    const searchPool = (this.isWaitMode && this.waitingChord.length > 0) ? this.waitingChord : this.notes;

    for (let i = 0; i < searchPool.length; i++) {
      const note = searchPool[i];
      if (note.hit) continue;
      if (note.pad_code === hitData.padCode || this.isMatchingCategory(note.pad_code, hitData.padCode)) {
        const delta = Math.abs(note.timestamp_sec - hitTimeSec);
        if (delta < minDelta && (this.waitingChord.length > 0 || delta < maxWindow)) {
          minDelta = delta;
          closestNote = note;
        }
      }
    }

    if (closestNote) {
      closestNote.hit = true;
      this.totalHits++;

      let rating = 'GREAT';
      let points = 100;
      if (minDelta <= 0.045 * rateScale) {
        rating = 'PERFECT';
        points = 250;
        this.combo++;
      } else if (minDelta <= 0.09 * rateScale) {
        rating = 'GREAT';
        points = 150;
        this.combo++;
      } else {
        rating = 'GOOD';
        points = 80;
        this.combo++;
      }

      this.score += points * Math.min(4, 1 + Math.floor(this.combo / 10));
      const passedNotes = Math.max(1, this.notes.filter(n => n.timestamp_sec <= hitTimeSec + 0.05).length);
      this.hitAccuracyPercent = Math.min(100, Math.round((this.totalHits / passedNotes) * 100));

      // Chord-aware Wait Mode release: resume only once ALL notes in the chord are hit!
      if (this.isWaitMode && this.waitingChord.length > 0) {
        const remaining = this.waitingChord.filter(n => !n.hit);
        this.waitingChord = remaining;
        if (remaining.length === 0 && this.onWaitModeStateChange) {
          this.onWaitModeStateChange(false, []);
        }
      }

      if (this.onScoreUpdate) {
        this.onScoreUpdate(this.score, this.combo, this.hitAccuracyPercent, rating);
      }
      return rating;
    }

    return null;
  }

  isMatchingCategory(codeA, codeB) {
    if (codeA === codeB) return true;
    if (codeA.startsWith('HH') && codeB.startsWith('HH')) return true;
    if (codeA.startsWith('SNARE') && codeB.startsWith('SNARE')) return true;
    return false;
  }

  findApproachingWaitChord(currentTimeSec) {
    const startIdx = this._findFirstNoteIndex(currentTimeSec - 0.03);
    let trigger = null;
    for (let i = startIdx; i < this.notes.length; i++) {
      const n = this.notes[i];
      if (n.timestamp_sec > currentTimeSec + 0.03) break;
      if (!n.hit && !n.grace && Math.abs(n.timestamp_sec - currentTimeSec) <= 0.025) {
        trigger = n;
        break;
      }
    }
    if (!trigger) return [];
    const chord = [];
    for (let i = startIdx; i < this.notes.length; i++) {
      const n = this.notes[i];
      if (n.timestamp_sec > trigger.timestamp_sec + 0.03) break;
      if (!n.hit && !n.grace && Math.abs(n.timestamp_sec - trigger.timestamp_sec) <= 0.025) {
        chord.push(n);
      }
    }
    return chord;
  }
}
