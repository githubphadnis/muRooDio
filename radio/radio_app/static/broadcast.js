(() => {
  "use strict";

  const form = document.getElementById("broadcast-form");
  const passwordInput = document.getElementById("live-password");
  const startButton = document.getElementById("start-broadcast");
  const stopButton = document.getElementById("stop-broadcast");
  const statusText = document.getElementById("broadcast-status");
  const stateText = document.getElementById("broadcast-state-text");
  const statePill = document.getElementById("broadcast-state-pill");
  const headerPill = document.getElementById("broadcast-pill");
  const headerText = document.getElementById("broadcast-pill-text");
  const errorBox = document.getElementById("broadcast-error");
  const levelMeter = document.getElementById("level-meter");
  const levelFill = document.getElementById("level-fill");
  const lampStage = document.getElementById("on-air-lamp");

  if (!form || !passwordInput || !startButton || !stopButton) return;

  const MIME_TYPES = [
    "audio/webm;codecs=opus",
    "audio/webm",
    "audio/ogg;codecs=opus",
    "audio/mp4",
  ];
  const CHUNK_MS = 250;
  let socket = null;
  let recorder = null;
  let mediaStream = null;
  let audioContext = null;
  let analyser = null;
  let levelFrame = 0;
  let wakeLock = null;
  let live = false;

  const setText = (el, text) => {
    if (el && el.textContent !== text) el.textContent = text;
  };

  const setLamp = (kind) => {
    if (!lampStage) return;
    lampStage.classList.remove("is-live", "is-checking", "is-offline");
    lampStage.classList.add(kind === "live" ? "is-live" : kind === "checking" ? "is-checking" : "is-offline");
  };

  const setPill = (pill, textEl, kind, text) => {
    if (headerText) setText(headerText, kind === "live" ? "On air" : "Off air");
    if (headerPill) setHeaderPill(kind);
    setLamp(kind);
    if (!pill || !stateText) return;
    pill.classList.remove("status-live", "status-offline", "status-checking");
    pill.classList.add(kind === "live" ? "status-live" : kind === "checking" ? "status-checking" : "status-offline");
    setText(textEl, text);
  };

  const setHeaderPill = (kind) => {
    if (!headerPill) return;
    headerPill.classList.remove("status-live", "status-offline", "status-checking");
    headerPill.classList.add(kind === "live" ? "status-live" : "status-offline");
  };

  const status = (text, kind = "offline") => {
    setText(statusText, text);
    setPill(statePill, stateText, kind, kind === "live" ? "Live" : kind === "checking" ? "Connecting…" : "Off air");
  };

  const showError = (message) => {
    if (!errorBox) return;
    errorBox.textContent = message;
    errorBox.hidden = false;
  };

  const clearError = () => {
    if (!errorBox) return;
    errorBox.textContent = "";
    errorBox.hidden = true;
  };

  const setMeter = (percent) => {
    const value = Math.max(0, Math.min(100, percent));
    if (levelFill) levelFill.style.width = `${value}%`;
    if (levelMeter) levelMeter.setAttribute("aria-valuenow", String(Math.round(value)));
  };

  const setControls = (active) => {
    startButton.disabled = active;
    stopButton.disabled = !active;
    passwordInput.disabled = active;
  };

  const pickMimeType = () => {
    if (typeof MediaRecorder === "undefined") return "";
    for (const type of MIME_TYPES) {
      if (typeof MediaRecorder.isTypeSupported !== "function" || MediaRecorder.isTypeSupported(type)) return type;
    }
    return "";
  };

  const releaseMedia = () => {
    if (levelFrame) {
      cancelAnimationFrame(levelFrame);
      levelFrame = 0;
    }
    analyser = null;
    if (audioContext) {
      audioContext.close().catch(() => {});
      audioContext = null;
    }
    if (recorder) {
      recorder.ondataavailable = null;
      recorder.onerror = null;
      try {
        if (recorder.state !== "inactive") recorder.stop();
      } catch (err) {
        /* Recorder already stopped. */
      }
      recorder = null;
    }
    if (mediaStream) {
      mediaStream.getTracks().forEach((track) => track.stop());
      mediaStream = null;
    }
    if (wakeLock) {
      wakeLock.release().catch(() => {});
      wakeLock = null;
    }
    setMeter(0);
  };

  const teardown = () => {
    if (socket) {
      socket.onopen = null;
      socket.onmessage = null;
      socket.onerror = null;
      socket.onclose = null;
      try {
        socket.close();
      } catch (err) {
        /* Socket already closed. */
      }
      socket = null;
    }
    releaseMedia();
    live = false;
  };

  const fail = (message) => {
    teardown();
    setControls(false);
    status("Off air", "offline");
    showError(message);
  };

  const stopBroadcast = () => {
    const wasLive = live;
    teardown();
    setControls(false);
    clearError();
    status(wasLive ? "Stopped — automation resumed." : "Ready when you are.", "offline");
  };

  const startMeter = (stream) => {
    try {
      const AudioCtor = window.AudioContext || window.webkitAudioContext;
      if (!AudioCtor) return;
      audioContext = new AudioCtor();
      const source = audioContext.createMediaStreamSource(stream);
      analyser = audioContext.createAnalyser();
      analyser.fftSize = 512;
      source.connect(analyser);
      const samples = new Uint8Array(analyser.fftSize);
      const tick = () => {
        if (!analyser) return;
        analyser.getByteTimeDomainData(samples);
        let sum = 0;
        for (const sample of samples) {
          const delta = (sample - 128) / 128;
          sum += delta * delta;
        }
        const rms = Math.sqrt(sum / samples.length);
        setMeter(Math.round(Math.min(1, rms * 3.2) * 100));
        levelFrame = requestAnimationFrame(tick);
      };
      tick();
    } catch (err) {
      /* Level meter is an optional enhancement. */
    }
  };

  const requestWakeLock = async () => {
    try {
      if (navigator.wakeLock && navigator.wakeLock.request) {
        const lock = await navigator.wakeLock.request("screen");
        if (!live) {
          lock.release().catch(() => {});
          return;
        }
        wakeLock = lock;
      }
    } catch (err) {
      /* Wake lock is optional; the broadcast still runs. */
    }
  };

  const startRecorder = (mimeType) => {
    if (!mediaStream || !socket) return;
    try {
      recorder = new MediaRecorder(mediaStream, { mimeType });
    } catch (err) {
      try {
        recorder = new MediaRecorder(mediaStream);
      } catch (fallbackErr) {
        fail("This browser could not start microphone recording.");
        return;
      }
    }
    recorder.ondataavailable = (event) => {
      if (!event.data || !event.data.size || !socket || socket.readyState !== WebSocket.OPEN) return;
      socket.send(event.data);
    };
    recorder.onerror = () => fail("Microphone recording failed — please try again.");
    recorder.start(CHUNK_MS);
    live = true;
    setControls(true);
    stopButton.disabled = false;
    status("On air — microphone live.", "live");
    requestWakeLock();
  };

  const handleReady = (mimeType) => {
    if (!mediaStream) return;
    startRecorder(mimeType);
  };

  form.addEventListener("submit", async (event) => {
    event.preventDefault();
    clearError();
    if (live) return;
    const password = passwordInput.value;
    if (!password) {
      showError("Enter the live access password.");
      return;
    }
    if (!navigator.mediaDevices || !navigator.mediaDevices.getUserMedia || typeof MediaRecorder === "undefined") {
      showError("This browser does not support microphone broadcasting.");
      return;
    }
    const mimeType = pickMimeType();
    if (!mimeType) {
      showError("This browser does not support a recording audio format.");
      return;
    }

    setControls(true);
    stopButton.disabled = true;
    status("Requesting microphone…", "checking");
    try {
      mediaStream = await navigator.mediaDevices.getUserMedia({
        audio: { echoCancellation: true, noiseSuppression: true, autoGainControl: true },
      });
    } catch (err) {
      setControls(false);
      showError("Microphone permission was denied or no microphone is available.");
      status("Ready when you are.", "offline");
      return;
    }

    startMeter(mediaStream);
    status("Connecting to station…", "checking");
    const protocol = window.location.protocol === "https:" ? "wss" : "ws";
    socket = new WebSocket(`${protocol}://${window.location.host}/broadcast/ws`);
    socket.binaryType = "arraybuffer";
    socket.onopen = () => {
      if (!socket) return;
      socket.send(JSON.stringify({ type: "start", password, mimeType }));
    };
    socket.onmessage = (event) => {
      let message;
      try {
        message = JSON.parse(event.data);
      } catch (err) {
        return;
      }
      if (message.type === "ready") {
        handleReady(mimeType);
      } else if (message.type === "error") {
        fail(message.message || "Broadcast failed — check the live access password.");
      }
    };
    socket.onerror = () => {
      if (socket) fail("Could not reach the broadcast service.");
    };
    socket.onclose = () => {
      if (socket) fail("Broadcast connection closed — please try again.");
    };
  });

  stopButton.addEventListener("click", stopBroadcast);
  window.addEventListener("pagehide", () => {
    if (socket || recorder) teardown();
  });
})();
