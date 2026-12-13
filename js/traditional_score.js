/**
 * DrumPlay - Traditional Engraved PAS Drum Sheet Music Renderer + Live Playhead Cursor
 * ====================================================================================
 * - Uses real warped `measures[]` (exact signatures, BPM changes, section markers)
 * - Removes hardcoded Korn s11194 link & 30-measure truncation cap
 * - Renders PAS drum notation (X heads for cymbals, ovals for drums, ghost parentheses, accents)
 * - Live cyan playhead cursor tracks playback smoothly across measures
 */
class TraditionalScoreRenderer {
  constructor(containerElement) {
    this.container = containerElement;
    this.measures = [];
    this.measureRects = []; // { index, startSec, endSec, x, y, width, height }
    this.cursorLineEl = null;
    this.activeMeasureHighlightEl = null;
    this.svgEl = null;
    this.svgHeight = 240;
    this.cachedScale = 1;
    this.isInViewport = true;
    this._io = null;
    this._lastMeasureIdx = -1;
    this._lastCursorX = -999;
    this.showAllMeasures = false;
    this.lastTrackData = null;
    window.addEventListener('resize', () => this._refreshScale());
  }

  _refreshScale() {
    if (!this.svgEl) return;
    const w = this.svgEl.clientWidth;
    if (w > 0) this.cachedScale = w / 800.0;
  }

  _escapeHtml(str) {
    return String(str || '')
      .replace(/&/g, '&amp;')
      .replace(/</g, '&lt;')
      .replace(/>/g, '&gt;')
      .replace(/"/g, '&quot;');
  }

  renderTrack(trackData) {
    if (!this.container || !trackData) return;
    this.lastTrackData = trackData;

    const notes = trackData.notes || [];
    const bpm = Math.round(trackData.bpm || 120);
    const title = trackData.title || 'DrumPlay Track';
    const artist = trackData.artist || 'Partitura PAS para Alesis Nitro Mesh';
    const songId = trackData.song_id;

    const songsterrTabUrl = songId
      ? `https://www.songsterr.com/a/wsa/drum-tab-s${encodeURIComponent(songId)}`
      : `https://www.songsterr.com/a/wa/bestMatchForQuery?sQuery=${encodeURIComponent(title)}`;

    // Build measure buckets using real `measures[]` when available
    let measures = [];
    if (Array.isArray(trackData.measures) && trackData.measures.length > 0) {
      measures = trackData.measures.map((m, idx) => ({
        index: idx,
        startSec: m.start_sec,
        endSec: m.end_sec,
        signature: m.signature || [4, 4],
        bpm: Math.round(m.bpm || bpm),
        marker: m.marker || '',
        notes: [],
      }));
      for (const note of notes) {
        let mIdx = note.measure_index;
        if (mIdx === undefined || mIdx < 0 || mIdx >= measures.length) {
          mIdx = measures.findIndex(m => note.timestamp_sec >= m.startSec && note.timestamp_sec < m.endSec);
        }
        if (mIdx >= 0 && mIdx < measures.length) {
          measures[mIdx].notes.push(note);
        }
      }
    } else {
      const secPerM = (60.0 / Math.max(40, bpm)) * 4;
      const totalDur = trackData.duration_sec || (notes.length ? notes[notes.length - 1].timestamp_sec : 60);
      const totalM = Math.max(4, Math.ceil(totalDur / secPerM));
      for (let i = 0; i < totalM; i++) {
        measures.push({
          index: i,
          startSec: i * secPerM,
          endSec: (i + 1) * secPerM,
          signature: [4, 4],
          bpm,
          marker: '',
          notes: [],
        });
      }
      for (const note of notes) {
        const mIdx = Math.floor((note.timestamp_sec || 0) / secPerM);
        if (mIdx >= 0 && mIdx < measures.length) measures[mIdx].notes.push(note);
      }
    }

    this.measures = measures;
    const renderCount = this.showAllMeasures ? measures.length : Math.min(160, measures.length);
    const measuresPerSystem = 2;
    const systemWidth = 740;
    const measureWidth = systemWidth / measuresPerSystem;
    const startX = 30;
    const systemHeight = 115;
    const svgHeight = Math.max(240, Math.ceil(renderCount / measuresPerSystem) * systemHeight + 60);

    this.measureRects = [];

    let svgBody = '';
    let prevSig = '';

    for (let m = 0; m < renderCount; m++) {
      const mObj = measures[m];
      const systemIdx = Math.floor(m / measuresPerSystem);
      const mInSystem = m % measuresPerSystem;
      const staveTopY = 58 + (systemIdx * systemHeight);
      const mStartX = startX + (mInSystem * measureWidth);
      const sig = mObj.signature || [4, 4];
      const sigKey = `${sig[0]}/${sig[1]}`;
      const showSig = (m === 0) || (sigKey !== prevSig);
      prevSig = sigKey;

      const contentStartX = mStartX + (mInSystem === 0 ? 48 : (showSig ? 28 : 14));
      const contentWidth = Math.max(80, measureWidth - (contentStartX - mStartX) - 12);

      this.measureRects.push({
        index: m,
        startSec: mObj.startSec,
        endSec: mObj.endSec,
        x: contentStartX,
        y: staveTopY - 18,
        width: contentWidth,
        height: 74,
      });

      if (mInSystem === 0) {
        for (let i = 0; i < 5; i++) {
          const ly = staveTopY + (i * 10);
          svgBody += `<line class="stave-line" x1="${startX}" y1="${ly}" x2="${startX + systemWidth}" y2="${ly}" />`;
        }
        // Neutral Percussion Clef
        svgBody += `
          <rect class="clef-rect" x="${startX + 4}" y="${staveTopY + 10}" width="3.5" height="20" />
          <rect class="clef-rect" x="${startX + 11}" y="${staveTopY + 10}" width="3.5" height="20" />
        `;
      }

      if (showSig) {
        const sx = mInSystem === 0 ? startX + 22 : mStartX + 6;
        svgBody += `
          <text class="time-sig" x="${sx}" y="${staveTopY + 19}">${sig[0]}</text>
          <text class="time-sig" x="${sx}" y="${staveTopY + 37}">${sig[1]}</text>
        `;
      }

      const barX = mStartX + measureWidth;
      svgBody += `<line class="bar-line" x1="${barX}" y1="${staveTopY}" x2="${barX}" y2="${staveTopY + 40}" />`;
      svgBody += `<text class="measure-num" x="${mStartX + 8}" y="${staveTopY - 8}">M${m + 1}</text>`;
      if (mObj.marker) {
        svgBody += `<text class="section-marker" x="${mStartX + 38}" y="${staveTopY - 8}">${this._escapeHtml(mObj.marker)}</text>`;
      }

      const mDur = Math.max(0.05, mObj.endSec - mObj.startSec);
      for (const note of mObj.notes) {
        const frac = note.measure_frac !== undefined
          ? note.measure_frac
          : Math.max(0, Math.min(0.99, (note.timestamp_sec - mObj.startSec) / mDur));
        const nx = contentStartX + (frac * contentWidth);

        const code = note.pad_code || '';
        let ny = staveTopY + 15; // Snare 3rd space
        let isCymbal = false;
        let isKick = false;

        if (code === 'CRASH') { ny = staveTopY - 10; isCymbal = true; }
        else if (code === 'HH_CLOSED' || code === 'HH_OPEN') { ny = staveTopY - 5; isCymbal = true; }
        else if (code === 'RIDE') { ny = staveTopY; isCymbal = true; }
        else if (code === 'HH_PEDAL') { ny = staveTopY + 45; isCymbal = true; isKick = true; }
        else if (code === 'TOM1') { ny = staveTopY + 5; }
        else if (code === 'TOM2') { ny = staveTopY + 10; }
        else if (code.startsWith('SNARE')) { ny = staveTopY + 15; if (code === 'SNARE_XSTICK') isCymbal = true; }
        else if (code === 'TOM3') { ny = staveTopY + 25; }
        else if (code === 'KICK') { ny = staveTopY + 35; isKick = true; }

        const rScale = note.ghost ? 0.72 : 1.0;

        if (isCymbal) {
          const r = 3.8 * rScale;
          svgBody += `
            <line class="cymbal-x" x1="${nx - r}" y1="${ny - r}" x2="${nx + r}" y2="${ny + r}" />
            <line class="cymbal-x" x1="${nx - r}" y1="${ny + r}" x2="${nx + r}" y2="${ny - r}" />
            <line class="note-stem" x1="${nx + r}" y1="${ny}" x2="${nx + r}" y2="${isKick ? ny + 16 : ny - 16}" />
          `;
          if (code === 'HH_OPEN') {
            svgBody += `<circle cx="${nx}" cy="${ny - 10}" r="2.8" fill="none" stroke="#111827" stroke-width="1.2" />`;
          }
        } else {
          const rx = 4.2 * rScale;
          const ry = 3.2 * rScale;
          const stemX = isKick ? nx - rx : nx + rx;
          const stemY2 = isKick ? ny + 18 : ny - 18;
          svgBody += `
            <ellipse class="note-head" cx="${nx}" cy="${ny}" rx="${rx}" ry="${ry}" transform="rotate(-20 ${nx} ${ny})" />
            <line class="note-stem" x1="${stemX}" y1="${ny}" x2="${stemX}" y2="${stemY2}" />
          `;
          if (note.ghost) {
            svgBody += `<text class="ghost-paren" x="${nx - 8}" y="${ny + 3}">(</text><text class="ghost-paren" x="${nx + 5}" y="${ny + 3}">)</text>`;
          }
        }
        if (note.accent) {
          svgBody += `<text class="accent-mark" x="${nx - 3}" y="${ny - 18}">&gt;</text>`;
        }
      }
    }

    const showMoreHtml = measures.length > 160
      ? `<div style="text-align:center; margin-top: 12px;">
           <button type="button" id="toggleAllMeasuresBtn" class="btn" style="background:#111827; color:#fff; border-color:#374151;">
             ${this.showAllMeasures ? `Mostrar primeros 160 compases` : `Mostrar todos los ${measures.length} compases`}
           </button>
         </div>`
      : '';

    const sourceBadge = songId
      ? `(Songsterr #${songId})`
      : `(${this._escapeHtml(trackData.score_source || 'Transcripción Automática')})`;

    this.container.innerHTML = `
      <div style="background: #1e293b; border: 1px solid var(--border-color); border-radius: 12px; padding: 1.1rem 1.25rem; margin-bottom: 1.25rem; box-shadow: 0 10px 25px rgba(0,0,0,0.45);">
        <div style="display:flex; justify-content:space-between; align-items:center; flex-wrap:wrap; gap:10px;">
          <div>
            <h4 style="font-size: 1rem; font-weight: 700; color: var(--accent-cyan); margin:0 0 4px 0;">
              📄 PARTITURA OFICIAL PAS ${sourceBadge}
            </h4>
            <p style="font-size: 0.8rem; color: var(--text-muted); margin:0;">
              ${this._escapeHtml(artist)} • ${measures.length} compases sincronizados con cursor en vivo
            </p>
          </div>
          <a href="${songsterrTabUrl}" target="_blank" rel="noopener noreferrer" class="btn btn-primary" style="font-size: 0.82rem; padding: 7px 14px; text-decoration: none;">
            <span>↗ Abrir en Songsterr</span>
          </a>
        </div>
      </div>

      <div class="sheet-paper" style="background:#ffffff; color:#111827; padding: 1.5rem 2rem; border-radius: 12px; box-shadow: 0 10px 30px rgba(0,0,0,0.5); width: 100%;">
        <div style="text-align: center; border-bottom: 2px solid #111827; padding-bottom: 0.85rem; margin-bottom: 1.25rem;">
          <h2 style="font-size: 1.6rem; font-weight: 800; font-family: 'Times New Roman', serif; text-transform: uppercase; letter-spacing: 1px; margin-bottom: 4px;">${this._escapeHtml(title)}</h2>
          <p style="font-size: 0.9rem; font-style: italic; color: #4b5563;">NOTACIÓN ESTÁNDAR PAS • ${bpm} BPM • ${measures.length} COMPASES</p>
        </div>

        <div id="traditionalSheetStage" style="position: relative; width: 100%; overflow: hidden;">
          <svg id="traditionalSheetSVG" viewBox="0 0 800 ${svgHeight}" width="100%" style="display: block; contain: layout style paint;" xmlns="http://www.w3.org/2000/svg">
            <defs>
              <style>
                .stave-line { stroke: #111827; stroke-width: 1.1; }
                .bar-line { stroke: #111827; stroke-width: 1.8; }
                .clef-rect { fill: #111827; }
                .note-stem { stroke: #111827; stroke-width: 1.5; }
                .note-head { fill: #111827; }
                .cymbal-x { stroke: #111827; stroke-width: 1.9; stroke-linecap: round; }
                .measure-num { font-size: 9.5px; font-family: sans-serif; fill: #6b7280; font-weight: bold; }
                .section-marker { font-size: 10px; font-family: sans-serif; fill: #0369a1; font-weight: bold; }
                .time-sig { font-size: 19px; font-family: 'Times New Roman', serif; font-weight: bold; fill: #111827; }
                .ghost-paren { font-size: 10px; font-family: sans-serif; fill: #4b5563; }
                .accent-mark { font-size: 10px; font-family: sans-serif; font-weight: bold; fill: #b45309; }
              </style>
            </defs>
            ${svgBody}
          </svg>
          <div id="sheetActiveMeasure" style="position:absolute; left:0; top:0; pointer-events:none; border-radius:4px; background:rgba(6, 182, 212, 0.14); will-change:transform; display:none;"></div>
          <div id="sheetCursorLine" style="position:absolute; left:0; top:0; width:2.5px; pointer-events:none; background:#06b6d4; will-change:transform; display:none;"></div>
        </div>
        ${showMoreHtml}
      </div>
    `;

    this.svgEl = this.container.querySelector('#traditionalSheetSVG');
    this.svgHeight = svgHeight;
    this.cursorLineEl = this.container.querySelector('#sheetCursorLine');
    this.activeMeasureHighlightEl = this.container.querySelector('#sheetActiveMeasure');
    this._lastMeasureIdx = -1;
    this._lastCursorX = -999;
    this._refreshScale();

    if (this._io) {
      this._io.disconnect();
      this._io = null;
    }
    if (typeof IntersectionObserver !== 'undefined' && this.svgEl) {
      this._io = new IntersectionObserver((entries) => {
        this.isInViewport = entries.some(e => e.isIntersecting);
        if (this.isInViewport) this._refreshScale();
      }, { rootMargin: '120px' });
      this._io.observe(this.svgEl);
    }

    const toggleAllBtn = this.container.querySelector('#toggleAllMeasuresBtn');
    if (toggleAllBtn) {
      toggleAllBtn.addEventListener('click', () => {
        this.showAllMeasures = !this.showAllMeasures;
        this.renderTrack(this.lastTrackData);
      });
    }
  }

  /**
   * Moves the GPU-composited playhead cursor overlay without mutating or repainting the static SVG.
   */
  updateCursor(effectiveTimeSec) {
    if (!this.cursorLineEl || !this.measureRects.length) return;
    if (!this.isInViewport || this.container.style.display === 'none') return;

    // Fast lookup using last measure index first (O(1) during sequential playback)
    let rect = null;
    if (this._lastMeasureIdx >= 0 && this._lastMeasureIdx < this.measureRects.length) {
      const cur = this.measureRects[this._lastMeasureIdx];
      if (effectiveTimeSec >= cur.startSec && effectiveTimeSec < cur.endSec) {
        rect = cur;
      } else if (this._lastMeasureIdx + 1 < this.measureRects.length) {
        const nxt = this.measureRects[this._lastMeasureIdx + 1];
        if (effectiveTimeSec >= nxt.startSec && effectiveTimeSec < nxt.endSec) rect = nxt;
      }
    }
    if (!rect) {
      rect = this.measureRects.find(r => effectiveTimeSec >= r.startSec && effectiveTimeSec < r.endSec);
    }
    if (!rect) {
      if (this._lastMeasureIdx !== -2) {
        this.cursorLineEl.style.display = 'none';
        if (this.activeMeasureHighlightEl) this.activeMeasureHighlightEl.style.display = 'none';
        this._lastMeasureIdx = -2;
      }
      return;
    }

    if (this.cachedScale <= 0) this._refreshScale();
    const s = this.cachedScale || 1;
    const frac = Math.max(0, Math.min(1, (effectiveTimeSec - rect.startSec) / Math.max(0.05, rect.endSec - rect.startSec)));
    const cxPx = (rect.x + frac * rect.width) * s;
    const cyPx = rect.y * s;

    if (Math.abs(cxPx - this._lastCursorX) >= 1.2 || rect.index !== this._lastMeasureIdx) {
      this._lastCursorX = cxPx;
      this.cursorLineEl.style.display = 'block';
      this.cursorLineEl.style.height = `${(rect.height * s).toFixed(1)}px`;
      this.cursorLineEl.style.transform = `translate3d(${cxPx.toFixed(1)}px, ${cyPx.toFixed(1)}px, 0)`;
    }

    if (this.activeMeasureHighlightEl && rect.index !== this._lastMeasureIdx) {
      this._lastMeasureIdx = rect.index;
      this.activeMeasureHighlightEl.style.display = 'block';
      this.activeMeasureHighlightEl.style.width = `${((rect.width + 8) * s).toFixed(1)}px`;
      this.activeMeasureHighlightEl.style.height = `${(rect.height * s).toFixed(1)}px`;
      this.activeMeasureHighlightEl.style.transform = `translate3d(${((rect.x - 4) * s).toFixed(1)}px, ${cyPx.toFixed(1)}px, 0)`;
    } else {
      this._lastMeasureIdx = rect.index;
    }
  }
}
