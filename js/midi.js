/**
 * DrumPlay - Web MIDI API Handler
 * Connects to USB-MIDI hardware (Alesis Nitro Mesh) and captures noteOn / velocity events.
 * Includes computer keyboard fallback map for instant testing.
 */
class MIDIController {
  constructor() {
    this.midiAccess = null;
    this.connectedDevices = [];
    this.onDrumHitCallbacks = [];
    this.onStatusChangeCallbacks = [];
    this.isMIDIConnected = false;

    // Alesis Nitro Mesh standard GM drum note lookup
    this.midiNoteMap = {
      35: "KICK",
      36: "KICK",       // Bass Drum
      38: "SNARE",      // Snare Head
      40: "SNARE_RIM",  // Snare Rim
      42: "HH_CLOSED",  // Closed Hi-Hat
      44: "HH_PEDAL",   // Pedal Hi-Hat
      46: "HH_OPEN",    // Open Hi-Hat
      48: "TOM1",       // High Tom
      50: "TOM1",
      45: "TOM2",       // Mid Tom
      47: "TOM2",
      43: "TOM3",       // Floor / Low Tom
      41: "TOM3",
      49: "CRASH",      // Crash Cymbal 1
      52: "CRASH",
      55: "CRASH",
      57: "CRASH",
      51: "RIDE",       // Ride Cymbal
      53: "RIDE",
      59: "RIDE"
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
      this.updateStatus(false, "Web MIDI API Not Supported");
      return false;
    }

    try {
      this.midiAccess = await navigator.requestMIDIAccess({ sysex: false });
      this.midiAccess.onstatechange = (e) => this.handleStateChange(e);
      this.updateDeviceList();
      return true;
    } catch (err) {
      console.warn("Failed to request Web MIDI access:", err);
      this.updateStatus(false, "MIDI Permission Denied");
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
      this.updateStatus(true, `Connected: ${mainDeviceName}`);
    } else {
      this.isMIDIConnected = false;
      this.updateStatus(false, "No MIDI Hardware Connected (Keyboard Mode Active)");
    }
  }

  handleStateChange(event) {
    console.log("MIDI Device state change:", event.port.name, event.port.state);
    this.updateDeviceList();
  }

  handleMIDIMessage(message) {
    const [statusByte, noteNumber, velocity] = message.data;
    const command = statusByte & 0xf0;

    // Note On command (0x90 = 144) with velocity > 0
    if (command === 0x90 && velocity > 0) {
      const padCode = this.midiNoteMap[noteNumber] || "UNKNOWN";
      this.dispatchHit({
        noteNumber,
        padCode,
        velocity,
        timestamp: performance.now()
      });
    }
  }

  setupKeyboardListeners() {
    window.addEventListener('keydown', (e) => {
      if (e.repeat || e.target.tagName === 'INPUT') return;
      const key = e.key.toLowerCase();
      const mapped = this.keyboardMap[key];
      if (mapped) {
        this.dispatchHit({
          noteNumber: mapped.note,
          padCode: mapped.code,
          velocity: 110,
          timestamp: performance.now(),
          isVirtual: true
        });
      }
    });
  }

  // Allow manual button clicks on virtual pads
  triggerVirtualPad(padCode) {
    const defaultNotes = {
      KICK: 36, SNARE: 38, SNARE_RIM: 40, HH_CLOSED: 42,
      HH_OPEN: 46, HH_PEDAL: 44, TOM1: 48, TOM2: 45, TOM3: 43,
      CRASH: 49, RIDE: 51
    };
    this.dispatchHit({
      noteNumber: defaultNotes[padCode] || 38,
      padCode: padCode,
      velocity: 100,
      timestamp: performance.now(),
      isVirtual: true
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
