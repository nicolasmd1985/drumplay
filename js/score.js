/**
 * DrumPlay - Full Dual 5-Line Stave Canvas Drum Score Renderer & Gameplay Engine
 * Renders TWO complete 5-line drum staves side-by-side on the same screen:
 * 1. Upper Stave (Top): Official Verified Drum Score from Songsterr / MIDI (2,738 notes)
 * 2. Lower Stave (Bottom): Direct Audio MP3 Percussion Transcriber (Physical Audio Waves)
 * Includes 60FPS lockstep scrolling, live macro sync calibration offset, and impact line alignment.
 */
class ScoreCanvas {
  constructor(canvasElement) {
    this.canvas = canvasElement;
    this.ctx = canvasElement.getContext('2d');
    
    // Track data
    this.notes = [];                // Upper Stave: Official Verified Score
    this.audioTransients = [];     // Lower Stave: Direct Audio DSP Transcriptions
    this.bpm = 120;
    this.durationSec = 0;

    // Viewport & Render params
    this.impactX = 160;          // Fixed impact line position in pixels
    this.pixelsPerSecond = 260;  // Horizontal scroll speed multiplier
    
    // Stave Coordinates (Centered single 5-Line Stave)
    this.staveTop1 = 140;        // Centered Stave Top (y = 140)
    this.staveLineSpacing = 16;  // Spacing between stave lines
    this.noteWidth = 28;
    this.noteHeight = 11;

    // Game loop state
    this.currentTimeSec = 0;
    this.syncOffsetSec = 0.0;    // Real-time Audio Delay Compensation (Offset Nudge)
    this.playbackRate = 1.0;
    this.isPlaying = false;
    this.animFrameId = null;

    // Hit Scoring State
    this.score = 0;
    this.combo = 0;
    this.totalHits = 0;
    this.totalNotes = 0;
    this.hitAccuracyPercent = 100;
    this.recentFeedback = null;
    this.feedbackTimeout = null;

    // Modes & Features
    this.isWaitMode = false;
    this.waitingForNote = null;
    this.loopEnabled = false;
    this.loopStartSec = 0;
    this.loopEndSec = 0;

    // Callbacks
    this.onWaitModeStateChange = null;
    this.onScoreUpdate = null;

    this.resize();
    window.addEventListener('resize', () => this.resize());
  }

  resize() {
    const parent = this.canvas.parentElement;
    this.canvas.width = parent.clientWidth * window.devicePixelRatio;
    this.canvas.height = parent.clientHeight * window.devicePixelRatio;
    this.ctx.scale(window.devicePixelRatio, window.devicePixelRatio);
    this.width = parent.clientWidth;
    this.height = parent.clientHeight;
  }

  loadTrackData(trackDataset) {
    this.notes = (trackDataset.notes || []).map(n => ({
      ...n,
      hit: false,
      timestamp_sec: n.timestamp_sec !== undefined ? n.timestamp_sec : (n.timestamp_ms / 1000.0)
    }));

    // Populate Lower Stave (Direct Audio Transcriptions)
    this.audioTransients = [];

    this.bpm = trackDataset.bpm || 120;
    this.durationSec = trackDataset.duration_sec || (this.notes.length ? this.notes[this.notes.length - 1].timestamp_sec + 2 : 60);
    this.totalNotes = this.notes.length;
    this.resetScore();
  }

  resetScore() {
    this.score = 0;
    this.combo = 0;
    this.totalHits = 0;
    this.syncOffsetSec = 0.0;
    this.hitAccuracyPercent = 100;
    this.notes.forEach(n => n.hit = false);
    if (this.onScoreUpdate) this.onScoreUpdate(this.score, this.combo, this.hitAccuracyPercent);
  }

  setSyncOffsetMs(offsetMs) {
    this.syncOffsetSec = offsetMs / 1000.0;
  }

  setWaitMode(enabled) {
    this.isWaitMode = enabled;
    if (!enabled) this.waitingForNote = null;
  }

  setLoopRegion(enabled, startSec = 0, endSec = 10) {
    this.loopEnabled = enabled;
    this.loopStartSec = startSec;
    this.loopEndSec = endSec;
  }

  render(currentTimeSec, isPlaying) {
    // Effective time incorporates live sync calibration offset
    const effectiveTimeSec = Math.max(0, currentTimeSec + this.syncOffsetSec);
    this.currentTimeSec = effectiveTimeSec;
    this.isPlaying = isPlaying;

    // Check Wait Mode status
    if (this.isWaitMode && this.isPlaying) {
      const targetNote = this.findApproachingWaitNote(effectiveTimeSec);
      if (targetNote && !targetNote.hit) {
        this.waitingForNote = targetNote;
        if (this.onWaitModeStateChange) {
          this.onWaitModeStateChange(true, targetNote);
        }
      }
    }

    this.drawBackground();
    this.drawStave(this.staveTop1, 'PARTITURA OFICIAL VERIFICADA (SONGSTERR / MIDI)', '#06b6d4');
    this.drawMeasureGrid();
    if (this.loopEnabled) this.drawLoopRegion();
    
    // Draw Upper Stave Notes (Songsterr Score - Cyan Shifted by Sync Offset)
    this.drawStaveNotes(this.notes, this.staveTop1, effectiveTimeSec);
    
    this.drawImpactLine();
  }

  drawBackground() {
    this.ctx.clearRect(0, 0, this.width, this.height);
    this.ctx.fillStyle = '#080b12';
    this.ctx.fillRect(0, 0, this.width, this.height);
  }

  drawStave(staveTopY, labelText, labelColor) {
    const ctx = this.ctx;
    ctx.lineWidth = 1.5;
    ctx.strokeStyle = 'rgba(255, 255, 255, 0.15)';

    // Track Header Badge (Positioned safely above top cymbal line)
    ctx.font = '700 11px "Outfit", sans-serif';
    ctx.fillStyle = labelColor;
    ctx.fillText(labelText, 15, staveTopY - 32);

    // 5 Horizontal Stave Lines
    for (let i = 0; i < 5; i++) {
      const y = staveTopY + (i * this.staveLineSpacing);
      ctx.beginPath();
      ctx.moveTo(0, y);
      ctx.lineTo(this.width, y);
      ctx.stroke();
    }

    // Kick Line (Sub-stave 6th line)
    const kickY = staveTopY + (5 * this.staveLineSpacing);
    ctx.setLineDash([4, 6]);
    ctx.strokeStyle = 'rgba(16, 185, 129, 0.25)';
    ctx.beginPath();
    ctx.moveTo(0, kickY);
    ctx.lineTo(this.width, kickY);
    ctx.stroke();
    ctx.setLineDash([]);
  }

  drawMeasureGrid() {
    const ctx = this.ctx;
    const secondsPerMeasure = (60.0 / this.bpm) * 4;
    const pixelsPerMeasure = secondsPerMeasure * this.pixelsPerSecond;
    
    const startMeasure = Math.floor((this.currentTimeSec - (this.impactX / this.pixelsPerSecond)) / secondsPerMeasure);
    const endMeasure = startMeasure + Math.ceil(this.width / pixelsPerMeasure) + 2;

    ctx.font = '10px monospace';
    ctx.fillStyle = 'rgba(255, 255, 255, 0.25)';
    ctx.strokeStyle = 'rgba(255, 255, 255, 0.08)';
    ctx.lineWidth = 1;

    for (let m = Math.max(0, startMeasure); m <= endMeasure; m++) {
      const mTimeSec = m * secondsPerMeasure;
      const x = this.impactX + (mTimeSec - this.currentTimeSec) * this.pixelsPerSecond;

      if (x >= 0 && x <= this.width) {
        ctx.beginPath();
        ctx.moveTo(x, 15);
        ctx.lineTo(x, this.height - 15);
        ctx.stroke();

        ctx.fillText(`M${m + 1}`, x + 5, this.staveTop1 - 10);
      }
    }
  }

  drawLoopRegion() {
    const ctx = this.ctx;
    const startX = this.impactX + (this.loopStartSec - this.currentTimeSec) * this.pixelsPerSecond;
    const endX = this.impactX + (this.loopEndSec - this.currentTimeSec) * this.pixelsPerSecond;

    if (endX >= 0 && startX <= this.width) {
      ctx.fillStyle = 'rgba(59, 130, 246, 0.12)';
      ctx.fillRect(Math.max(0, startX), 0, Math.max(0, endX - startX), this.height);

      ctx.strokeStyle = '#3b82f6';
      ctx.lineWidth = 2;
      ctx.beginPath();
      ctx.moveTo(startX, 0); ctx.lineTo(startX, this.height);
      ctx.moveTo(endX, 0); ctx.lineTo(endX, this.height);
      ctx.stroke();
    }
  }

  drawImpactLine() {
    const ctx = this.ctx;

    const gradient = ctx.createLinearGradient(0, 0, 0, this.height);
    gradient.addColorStop(0, 'rgba(6, 182, 212, 0.1)');
    gradient.addColorStop(0.5, 'rgba(6, 182, 212, 0.95)');
    gradient.addColorStop(1, 'rgba(6, 182, 212, 0.1)');

    ctx.strokeStyle = gradient;
    ctx.lineWidth = 4;
    ctx.shadowColor = '#06b6d4';
    ctx.shadowBlur = 15;
    ctx.beginPath();
    ctx.moveTo(this.impactX, 10);
    ctx.lineTo(this.impactX, this.height - 10);
    ctx.stroke();
    ctx.shadowBlur = 0;

    // Draw Impact Line Nodes on Stave 1
    for (let i = 0; i <= 5; i++) {
      const y = this.staveTop1 + (i * this.staveLineSpacing);
      ctx.fillStyle = 'rgba(6, 182, 212, 0.4)';
      ctx.beginPath();
      ctx.arc(this.impactX, y, 5, 0, Math.PI * 2);
      ctx.fill();
      ctx.strokeStyle = '#06b6d4';
      ctx.lineWidth = 1.5;
      ctx.stroke();
    }
  }

  drawStaveNotes(notesArray, staveTopY, renderTimeSec, overrideColor = null) {
    const ctx = this.ctx;

    for (let note of notesArray) {
      const deltaSec = note.timestamp_sec - renderTimeSec;
      const x = this.impactX + (deltaSec * this.pixelsPerSecond);

      if (x < -50 || x > this.width + 50) continue;

      const lineIdx = note.stave_line !== undefined ? note.stave_line : 3;
      const y = staveTopY + (lineIdx * this.staveLineSpacing);
      const padCode = note.pad_code || '';
      const isOpenHH = padCode === 'HH_OPEN';
      const isClosedHH = padCode === 'HH_CLOSED' || padCode === 'HH_PEDAL';

      const PAD_COLOR_MAP = {
        'KICK': '#10B981',       // Emerald Green
        'SNARE': '#EF4444',      // Red
        'SNARE_RIM': '#F87171',  // Light Red
        'HH_CLOSED': '#3B82F6',  // Blue
        'HH_OPEN': '#60A5FA',    // Light Blue
        'HH_PEDAL': '#2563EB',   // Darker Blue
        'TOM1': '#F59E0B',       // Amber Orange
        'TOM2': '#EAB308',       // Yellow
        'TOM3': '#A855F7',       // Bright Neon Purple
        'CRASH': '#06B6D4',      // Cyan
        'RIDE': '#EC4899'        // Pink / Magenta
      };

      let noteColor = overrideColor || PAD_COLOR_MAP[padCode] || note.color || '#3b82f6';

      ctx.save();
      ctx.translate(x, y);

      if (note.hit) {
        ctx.globalAlpha = 0.25;
      } else if (Math.abs(deltaSec) < 0.05) {
        ctx.shadowColor = noteColor;
        ctx.shadowBlur = 16;
      }

      if (isOpenHH) {
        // Open Hi-Hat: Glowing Hollow Box + 'o' Ring Accent Above Stem
        ctx.fillStyle = 'rgba(96, 165, 250, 0.25)';
        this.drawRoundedRect(ctx, -this.noteWidth / 2, -this.noteHeight / 2, this.noteWidth, this.noteHeight, 4);
        ctx.fill();

        ctx.strokeStyle = '#60A5FA';
        ctx.lineWidth = 2.2;
        ctx.stroke();

        // Draw Open 'o' Accent Circle above the note stem
        ctx.beginPath();
        ctx.arc(0, -20, 5, 0, Math.PI * 2);
        ctx.strokeStyle = '#60A5FA';
        ctx.lineWidth = 2;
        ctx.stroke();
      } else {
        ctx.fillStyle = noteColor;
        this.drawRoundedRect(ctx, -this.noteWidth / 2, -this.noteHeight / 2, this.noteWidth, this.noteHeight, 4);
        ctx.fill();

        ctx.strokeStyle = '#ffffff';
        ctx.lineWidth = note === this.waitingForNote ? 3 : 1;
        ctx.stroke();
      }

      // Draw Stem for upper notes
      if (lineIdx <= 3) {
        ctx.strokeStyle = noteColor;
        ctx.lineWidth = 2;
        ctx.beginPath();
        ctx.moveTo(this.noteWidth / 2 - 3, 0);
        ctx.lineTo(this.noteWidth / 2 - 3, -16);
        ctx.stroke();
      }

      // Symbol Badge inside Note Head
      ctx.fillStyle = isOpenHH ? '#60A5FA' : (overrideColor ? '#ffffff' : '#ffffff');
      ctx.font = 'bold 8.5px "Outfit", sans-serif';
      ctx.textAlign = 'center';
      ctx.textBaseline = 'middle';
      let symbol = '';
      if (isOpenHH) symbol = 'O';
      else if (isClosedHH) symbol = 'HH';
      else if (padCode === 'TOM1') symbol = 'T1';
      else if (padCode === 'TOM2') symbol = 'T2';
      else if (padCode === 'TOM3') symbol = 'T3';
      else if (padCode === 'RIDE') symbol = 'RD';
      else if (padCode === 'CRASH') symbol = 'CR';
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
    let closestNote = null;
    let minDelta = 999;

    for (let note of this.notes) {
      if (note.hit) continue;
      if (note.pad_code === hitData.padCode || this.isMatchingCategory(note.pad_code, hitData.padCode)) {
        const delta = Math.abs(note.timestamp_sec - hitTimeSec);
        if (delta < minDelta && delta < 0.15) {
          minDelta = delta;
          closestNote = note;
        }
      }
    }

    if (closestNote) {
      closestNote.hit = true;
      this.totalHits++;

      let rating = "GREAT";
      let points = 100;

      if (minDelta <= 0.04) {
        rating = "PERFECT";
        points = 250;
        this.combo++;
      } else if (minDelta <= 0.08) {
        rating = "GREAT";
        points = 150;
        this.combo++;
      } else {
        rating = "GOOD";
        points = 80;
        this.combo++;
      }

      this.score += points * Math.min(4, 1 + Math.floor(this.combo / 10));
      this.hitAccuracyPercent = Math.round((this.totalHits / Math.max(1, this.notes.filter(n => n.timestamp_sec <= hitTimeSec).length)) * 100);

      if (this.isWaitMode && this.waitingForNote === closestNote) {
        this.waitingForNote = null;
        if (this.onWaitModeStateChange) {
          this.onWaitModeStateChange(false, null);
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

  findApproachingWaitNote(currentTimeSec) {
    return this.notes.find(n => !n.hit && Math.abs(n.timestamp_sec - currentTimeSec) <= 0.02);
  }
}
