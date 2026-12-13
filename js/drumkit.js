/**
 * DrumPlay - Top-Down Interactive SVG Drumkit Visualizer
 * Renders vector drum pad components, triggers instant strike illumination,
 * and handles pre-hit guide anticipation glow.
 */
class DrumkitSVG {
  constructor(containerElement) {
    this.container = containerElement;
    this.pads = {};
    this.lastGuideKey = '';
    this.renderSVG();
  }

  renderSVG() {
    this.container.innerHTML = `
      <svg id="drumKitSVG" viewBox="0 0 320 320" xmlns="http://www.w3.org/2000/svg">
        <defs>
          <!-- Radial Gradients for drum pads -->
          <radialGradient id="kickGrad" cx="50%" cy="50%" r="50%">
            <stop offset="0%" stop-color="#10B981" stop-opacity="0.9"/>
            <stop offset="70%" stop-color="#047857" stop-opacity="0.8"/>
            <stop offset="100%" stop-color="#064E3B" stop-opacity="1"/>
          </radialGradient>

          <radialGradient id="snareGrad" cx="50%" cy="50%" r="50%">
            <stop offset="0%" stop-color="#EF4444" stop-opacity="0.9"/>
            <stop offset="75%" stop-color="#B91C1C" stop-opacity="0.8"/>
            <stop offset="100%" stop-color="#7F1D1D" stop-opacity="1"/>
          </radialGradient>

          <radialGradient id="hihatGrad" cx="50%" cy="50%" r="50%">
            <stop offset="0%" stop-color="#60A5FA" stop-opacity="0.9"/>
            <stop offset="80%" stop-color="#1D4ED8" stop-opacity="0.8"/>
            <stop offset="100%" stop-color="#1E3A8A" stop-opacity="1"/>
          </radialGradient>

          <radialGradient id="tomGrad" cx="50%" cy="50%" r="50%">
            <stop offset="0%" stop-color="#FBBF24" stop-opacity="0.9"/>
            <stop offset="75%" stop-color="#D97706" stop-opacity="0.8"/>
            <stop offset="100%" stop-color="#78350F" stop-opacity="1"/>
          </radialGradient>

          <radialGradient id="tom3Grad" cx="50%" cy="50%" r="50%">
            <stop offset="0%" stop-color="#C084FC" stop-opacity="0.9"/>
            <stop offset="75%" stop-color="#9333EA" stop-opacity="0.8"/>
            <stop offset="100%" stop-color="#581C87" stop-opacity="1"/>
          </radialGradient>

          <radialGradient id="cymbalGrad" cx="50%" cy="50%" r="50%">
            <stop offset="0%" stop-color="#22D3EE" stop-opacity="0.9"/>
            <stop offset="70%" stop-color="#0284C7" stop-opacity="0.8"/>
            <stop offset="100%" stop-color="#075985" stop-opacity="1"/>
          </radialGradient>
        </defs>

        <!-- Base Hardware Rack Lines -->
        <path d="M 60 160 Q 160 100 260 160" stroke="#334155" stroke-width="6" fill="none" opacity="0.6"/>
        <path d="M 90 230 L 230 230" stroke="#334155" stroke-width="6" fill="none" opacity="0.6"/>

        <!-- 1. Kick Drum (Bottom Center) -->
        <g class="drum-pad" id="pad-KICK" data-pad="KICK">
          <circle cx="160" cy="245" r="44" fill="url(#kickGrad)" stroke="#10B981" stroke-width="2"/>
          <circle cx="160" cy="245" r="26" fill="none" stroke="rgba(255,255,255,0.3)" stroke-dasharray="4 3"/>
          <text x="160" y="249" font-size="10" font-weight="bold" fill="#FFF" text-anchor="middle">KICK (K)</text>
        </g>

        <!-- 2. Snare Drum (Center Left) -->
        <g class="drum-pad" id="pad-SNARE" data-pad="SNARE">
          <circle cx="105" cy="185" r="32" fill="url(#snareGrad)" stroke="#EF4444" stroke-width="2.5"/>
          <circle cx="105" cy="185" r="24" fill="none" stroke="rgba(255,255,255,0.4)"/>
          <text x="105" y="189" font-size="10" font-weight="bold" fill="#FFF" text-anchor="middle">SNARE (S)</text>
        </g>

        <!-- 3. Tom 1 (Upper Left) -->
        <g class="drum-pad" id="pad-TOM1" data-pad="TOM1">
          <circle cx="120" cy="115" r="24" fill="url(#tomGrad)" stroke="#F59E0B" stroke-width="2"/>
          <text x="120" y="118" font-size="9" font-weight="bold" fill="#FFF" text-anchor="middle">TOM 1 (T1)</text>
        </g>

        <!-- 4. Tom 2 (Upper Right) -->
        <g class="drum-pad" id="pad-TOM2" data-pad="TOM2">
          <circle cx="200" cy="115" r="24" fill="url(#tomGrad)" stroke="#EAB308" stroke-width="2"/>
          <text x="200" y="118" font-size="9" font-weight="bold" fill="#FFF" text-anchor="middle">TOM 2 (T2)</text>
        </g>

        <!-- 5. Tom 3 / Floor Tom (Center Right) -->
        <g class="drum-pad" id="pad-TOM3" data-pad="TOM3">
          <circle cx="225" cy="185" r="32" fill="url(#tom3Grad)" stroke="#A855F7" stroke-width="2.5"/>
          <text x="225" y="189" font-size="9.5" font-weight="bold" fill="#FFF" text-anchor="middle">TOM 3 (T3)</text>
        </g>

        <!-- 6. Hi-Hat Cymbal (Far Left) -->
        <g class="drum-pad" id="pad-HH_CLOSED" data-pad="HH_CLOSED">
          <circle cx="52" cy="135" r="28" fill="url(#hihatGrad)" stroke="#3B82F6" stroke-width="2"/>
          <circle cx="52" cy="135" r="6" fill="#3B82F6"/>
          <text x="52" y="139" font-size="9" font-weight="bold" fill="#FFF" text-anchor="middle">HI-HAT</text>
        </g>

        <!-- 7. Crash Cymbal (Top Left) -->
        <g class="drum-pad" id="pad-CRASH" data-pad="CRASH">
          <circle cx="65" cy="58" r="30" fill="url(#cymbalGrad)" stroke="#06B6D4" stroke-width="2"/>
          <circle cx="65" cy="58" r="6" fill="#06B6D4"/>
          <text x="65" y="62" font-size="9" font-weight="bold" fill="#FFF" text-anchor="middle">CRASH</text>
        </g>

        <!-- 8. Ride Cymbal (Top Right) -->
        <g class="drum-pad" id="pad-RIDE" data-pad="RIDE">
          <circle cx="255" cy="65" r="34" fill="url(#cymbalGrad)" stroke="#EC4899" stroke-width="2"/>
          <circle cx="255" cy="65" r="8" fill="#EC4899"/>
          <text x="255" y="69" font-size="9" font-weight="bold" fill="#FFF" text-anchor="middle">RIDE</text>
        </g>

        <!-- 9. Hi-Hat Pedal (Bottom Left) -->
        <g class="drum-pad" id="pad-HH_PEDAL" data-pad="HH_PEDAL">
          <rect x="35" y="235" width="20" height="34" rx="4" fill="#1E293B" stroke="#3B82F6" stroke-width="1.5"/>
          <text x="45" y="256" font-size="7" font-weight="bold" fill="#94A3B8" text-anchor="middle">PEDAL</text>
        </g>
      </svg>
    `;

    // Index pad elements
    const padElems = this.container.querySelectorAll('.drum-pad');
    padElems.forEach(elem => {
      const code = elem.dataset.pad;
      this.pads[code] = elem;
    });
  }

  triggerHitAnimation(padCode) {
    // Map alias pad codes to main SVG elements
    let targetCode = padCode;
    if (padCode === 'SNARE_RIM' || padCode === 'SNARE_XSTICK') targetCode = 'SNARE';
    if (padCode === 'HH_OPEN') targetCode = 'HH_CLOSED';

    const padElem = this.pads[targetCode];
    if (padElem) {
      padElem.classList.remove('hit');
      void padElem.offsetWidth; // Force reflow trigger
      padElem.classList.add('hit');

      setTimeout(() => {
        padElem.classList.remove('hit');
      }, 250);
    }
  }

  setGuideIllumination(approachingNotes) {
    // Compute normalized target set and skip ALL DOM/SVG writes if unchanged (huge 60FPS CPU win!)
    const activeCodes = new Set();
    if (approachingNotes && approachingNotes.length) {
      for (let i = 0; i < approachingNotes.length; i++) {
        let code = approachingNotes[i].pad_code;
        if (code === 'SNARE_RIM' || code === 'SNARE_XSTICK') code = 'SNARE';
        if (code === 'HH_OPEN') code = 'HH_CLOSED';
        if (this.pads[code]) activeCodes.add(code);
      }
    }

    const key = activeCodes.size ? Array.from(activeCodes).sort().join('|') : '';
    if (key === this.lastGuideKey) return;
    this.lastGuideKey = key;

    for (const [code, elem] of Object.entries(this.pads)) {
      elem.classList.toggle('guide-active', activeCodes.has(code));
    }
  }
}
