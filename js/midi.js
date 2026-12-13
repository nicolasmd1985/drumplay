/**
 * DrumPlay - Web MIDI API Handler (Full Alesis Nitro Mesh Edition)
 * =================================================================
 * Connects to USB-MIDI hardware (Alesis Nitro Mesh / Surge / Command / Crimson)
 * and captures noteOn, velocity, Hi-Hat Pedal CC#4 state, Cross-Stick (37),
 * Half-Open Hi-Hat (23), Hi-Hat Splash (21), and Cymbal Choke events.
 * Includes keyboard fallback guarded against text inputs/selects/modals.
 */
class MIDIController {
  constructor() {
    this.midiAccess = null;
    this.connectedDevices = [];
    this.onDrumHitCallbacks = [];
    this.onStatusChangeCallbacks = [];
    this.isMIDIConnected = false;
    this.hiHatPedalCC = 0; // 0 = open, >= 64 = closed (CC#4)

    // Complete Alesis Nitro Mesh GM + Extended MIDI note map
    this.midiNoteMap = {
      35: "KICK",
      36: "KICK",         // Bass Drum
      37: "SNARE_XSTICK", // Side Stick / Cross-Stick
      38: "SNARE",        // Snare Head
      40: "SNARE_RIM",    // Snare Rim
      42: "HH_CLOSED",    // Closed Hi-Hat
      44: "HH_PEDAL",     // Pedal Hi-Hat
      46: "HH_OPEN",      // Open Hi-Hat
      23: "HH_OPEN",      // Alesis Nitro Half-Open Hi-Hat
      21: "HH_PEDAL",     // Alesis Nitro Hi-Hat Splash
      48: "TOM1",         // High Tom Head
      50: "TOM1",         // High Tom Rim
      45: "TOM2",         // Mid Tom Head
      47: "TOM2",         // Mid Tom Rim
      43: "TOM3",         // Floor Tom Head
      41: "TOM3",         // Floor Tom Rim
      49: "CRASH",        // Crash Cymbal 1
      52: "CRASH",        // China Cymbal
      55: "CRASH",        // Splash Cymbal
      57: "CRASH",        // Crash Cymbal 2
      51: "RIDE",         // Ride Cymbal Bow
      53: "RIDE",         // Ride Bell
      59: "RIDE",         // Ride Edge
    };

    // Computer Keyboard shortcuts map for testing without MIDI kit
    this.keyboardMap = {
      'a': { code: 'KICK', note: 36, name: 'Kick' },
      's': { code: 'SNARE', note: 38, name: 'Snare' },
      'd': { code: 'HH_CLOSED', note: 42, name: 'Hi-Hat Closed' },
      'w': { code: 'HH_OPEN', note: 46, name: 'Hi-Hat Open' },
      'f': { code: 'TOM1', note: 48, name: 'Tom 1' },
      'g': { code: 'TOM2', note: 45, name: 'Tom 2' },
      'h': { code: 'TOM3', note: 43, name: 'Tom 3' },
      'j': { code: 'CRASH', note: 49, name: 'Crash' },
      'k': { code: 'RIDE', note: 51, name: 'Ride' }
    };
  }

  async init() {
    this.setupKeyboardListeners();

    if (!navigator.requestMIDIAccess) {
      console.warn("Web MIDI API is not supported on this browser.");
      this.updateStatus(false, "Web MIDI API No Soportada");
      return false;
    }

    try {
      this.midiAccess = await navigator.requestMIDIAccess({ sysex: false });
      this.midiAccess.onstatechange = (e) => this.handleStateChange(e);
      this.updateDeviceList();
      return true;
    } catch (err) {
      console.warn("Failed to request Web MIDI access:", err);
      this.updateStatus(false, "Permiso MIDI Denegado");
      return false;
    }
  }

  updateDeviceList() {
    this.connectedDevices = [];
    const inputs = this.midiAccess.inputs.values();
    let hasDevices = false;
    let mainDeviceName = "";

    for (let input of inputs) {
      hasDevices = true;
      this.connectedDevices.push(input.name);
      mainDeviceName = input.name;
      input.onmidimessage = (msg) => this.handleMIDIMessage(msg);
    }

    if (hasDevices) {
      this.isMIDIConnected = true;
      this.updateStatus(true, `Conectado: ${mainDeviceName}`);
    } else {
      this.isMIDIConnected = false;
      this.updateStatus(false, "Sin Hardware MIDI (Modo Teclado Activo)");
    }
  }

  handleStateChange(event) {
    console.log("MIDI Device state change:", event.port.name, event.port.state);
    this.updateDeviceList();
  }

  handleMIDIMessage(message) {
    if (!message || !message.data || message.data.length < 2) return;
    const statusByte = message.data[0];
    const data1 = message.data[1];
    const data2 = message.data.length > 2 ? message.data[2] : 0;
    const command = statusByte & 0xf0;

    // Control Change (0xB0): Track CC#4 Hi-Hat continuous pedal position
    if (command === 0xb0 && data1 === 4) {
      this.hiHatPedalCC = data2;
      return;
    }

    // Note On command (0x90 = 144) with velocity > 0
    if (command === 0x90 && data2 > 0) {
      let padCode = this.midiNoteMap[data1] || "UNKNOWN";
      // Refine open/closed Hi-Hat when Alesis sends CC#4 pedal data alongside note 42/46
      if ((data1 === 42 || data1 === 46) && this.hiHatPedalCC > 0) {
        padCode = this.hiHatPedalCC >= 64 ? "HH_CLOSED" : "HH_OPEN";
      }
      this.dispatchHit({
        noteNumber: data1,
        padCode,
        velocity: data2,
        timestamp: performance.now(),
      });
    }
  }

  setupKeyboardListeners() {
    window.addEventListener('keydown', (e) => {
      if (e.repeat || e.ctrlKey || e.metaKey || e.altKey) return;
      const target = e.target;
      if (target && target.matches && target.matches('input, textarea, select, [contenteditable="true"]')) {
        return;
      }
      // Do not trigger virtual pads while any modal is open
      if (document.querySelector('.modal-overlay.open')) return;

      const key = e.key.toLowerCase();
      const mapped = this.keyboardMap[key];
      if (mapped) {
        this.dispatchHit({
          noteNumber: mapped.note,
          padCode: mapped.code,
          velocity: 110,
          timestamp: performance.now(),
          isVirtual: true,
        });
      }
    });
  }

  triggerVirtualPad(padCode) {
    const defaultNotes = {
      KICK: 36, SNARE: 38, SNARE_RIM: 40, SNARE_XSTICK: 37, HH_CLOSED: 42,
      HH_OPEN: 46, HH_PEDAL: 44, TOM1: 48, TOM2: 45, TOM3: 43,
      CRASH: 49, RIDE: 51,
    };
    this.dispatchHit({
      noteNumber: defaultNotes[padCode] || 38,
      padCode,
      velocity: 100,
      timestamp: performance.now(),
      isVirtual: true,
    });
  }

  onDrumHit(callback) {
    this.onDrumHitCallbacks.push(callback);
  }

  onStatusChange(callback) {
    this.onStatusChangeCallbacks.push(callback);
  }

  dispatchHit(hitData) {
    for (let cb of this.onDrumHitCallbacks) {
      cb(hitData);
    }
  }

  updateStatus(connected, message) {
    for (let cb of this.onStatusChangeCallbacks) {
      cb(connected, message);
    }
  }
}
