(() => {
  "use strict";

  const cfg = window.MUROODIO_RADIO || {};
  const audio = document.getElementById("radio-audio");
  const playButton = document.getElementById("play-button");
  const playerCard = document.getElementById("player-card");
  const volume = document.getElementById("volume");
  const volumeValue = document.getElementById("volume-value");
  const statusText = document.getElementById("player-status");
  const nowTitle = document.getElementById("now-title");
  const nowSubtitle = document.getElementById("now-subtitle");
  const listenerCount = document.getElementById("listener-count");
  const pill = document.getElementById("on-air-pill");
  const pillText = document.getElementById("on-air-text");
  const stationState = document.getElementById("station-state");
  const liveChip = document.getElementById("on-air-chip");

  if (!audio || !playButton) return;

  const POLL_INTERVAL_MS = 15000;
  const POLL_TIMEOUT_MS = 6000;
  const defaultTitle = (nowTitle && nowTitle.textContent) || "Live stream";
  const stationName = cfg.stationName || "Radio Station";
  const streamUrl = cfg.streamUrl || `${window.location.protocol}//${window.location.hostname}:${cfg.icecastPort}${cfg.icecastMount}`;

  audio.preload = "none";
  audio.src = streamUrl;

  const setText = (el, text) => {
    if (el && el.textContent !== text) el.textContent = text;
  };

  const setStatus = (text) => setText(statusText, text);

  const PILL_TITLES = {
    "status-live": "LIVE STREAM",
    "status-offline": "OFF AIR",
    "status-checking": "CHECKING STREAM",
  };

  const setLiveChip = (kind) => {
    if (!liveChip) return;
    const live = kind === "status-live";
    const offline = kind === "status-offline";
    liveChip.textContent = live ? "NOW ON AIR · LIVE" : offline ? "OFF AIR" : "CHECKING STREAM";
    liveChip.classList.toggle("is-offline", offline);
    liveChip.classList.toggle("is-checking", !live && !offline);
  };

  const setPill = (kind, state, detail) => {
    document.body.classList.toggle("is-stream-live", kind === "status-live");
    if (!pill) return;
    const title = PILL_TITLES[kind] || "LIVE STREAM";
    if (
      pill.classList.contains(kind) &&
      (!pillText || pillText.textContent === title) &&
      (!stationState || stationState.textContent === `Status: ${state}`) &&
      (detail === undefined || !listenerCount || listenerCount.textContent === detail)
    ) {
      return;
    }
    pill.classList.remove("status-live", "status-offline", "status-checking");
    pill.classList.add(kind);
    setText(pillText, title);
    setText(stationState, `Status: ${state}`);
    if (detail !== undefined) setText(listenerCount, detail);
    setLiveChip(kind);
  };

  const setPlayerState = (state) => {
    if (playerCard) playerCard.dataset.state = state;
  };

  const setStationOffline = (offline) => {
    if (playerCard) playerCard.classList.toggle("is-offline", offline);
  };

  const setPlaying = (playing) => {
    playButton.classList.toggle("playing", playing);
    playButton.setAttribute("aria-label", playing ? "Pause radio stream" : "Play radio stream");
  };

  const clampVolume = (value) => {
    const n = Number(value);
    return Number.isFinite(n) ? Math.min(1, Math.max(0, n)) : 0.65;
  };

  const applyVolume = () => {
    const level = volume ? clampVolume(volume.value) : 0.65;
    const percent = `${Math.round(level * 100)}%`;
    audio.volume = level;
    setText(volumeValue, percent);
    if (volume) volume.setAttribute("aria-valuetext", percent);
  };

  applyVolume();
  if (volume) volume.addEventListener("input", applyVolume);

  playButton.addEventListener("click", async () => {
    if (!audio.paused) {
      audio.pause();
      return;
    }
    setPlayerState("connecting");
    setStationOffline(false);
    setStatus("Connecting…");
    if (audio.error) {
      audio.src = streamUrl;
      audio.load();
    }
    try {
      await audio.play();
    } catch (err) {
      setPlaying(false);
      setPlayerState("error");
      setStatus("Playback failed — tap Play to retry");
    }
  });

  audio.addEventListener("playing", () => {
    setPlaying(true);
    setStationOffline(false);
    setPlayerState("playing");
    setStatus("Playing live stream");
    refreshNowPlaying();
  });

  audio.addEventListener("waiting", () => {
    setPlayerState("buffering");
    setStatus("Buffering…");
  });

  audio.addEventListener("pause", () => {
    if (audio.error) return;
    setPlaying(false);
    setPlayerState("paused");
    if (pill && pill.classList.contains("status-offline")) setStationOffline(true);
    setStatus("Paused — tap play to resume");
  });

  audio.addEventListener("error", () => {
    setPlaying(false);
    setStationOffline(true);
    setPlayerState("error");
    setStatus("Stream unavailable — tap Play to retry");
  });

  let pollInFlight = false;
  let pollSeq = 0;

  async function refreshNowPlaying() {
    if (!cfg.nowPlayingUrl || pollInFlight || document.hidden) return;
    const seq = ++pollSeq;
    pollInFlight = true;
    const controller = typeof AbortController === "function" ? new AbortController() : null;
    const timeoutId = window.setTimeout(() => {
      if (controller) controller.abort();
    }, POLL_TIMEOUT_MS);
    try {
      const res = await fetch(cfg.nowPlayingUrl, {
        cache: "no-store",
        signal: controller ? controller.signal : undefined,
      });
      if (seq !== pollSeq) return;
      if (!res.ok) throw new Error("status http " + res.status);
      const data = await res.json();
      if (seq !== pollSeq) return;
      if (data.online) {
        const n = Number(data.listeners) || 0;
        setStationOffline(false);
        setPill("status-live", "Active & Streaming", `${n} listener${n === 1 ? "" : "s"}`);
        if (data.title || data.artist) {
          setText(nowTitle, data.title || data.artist);
          setText(nowSubtitle, data.title && data.artist ? data.artist : "Live stream");
          setMediaMetadata(data.title || data.artist, data.artist);
        } else {
          setText(nowTitle, defaultTitle);
          setText(nowSubtitle, "Automated programming");
          setMediaMetadata(defaultTitle, stationName);
        }
      } else {
        const unavailable = data.reachable === false;
        setPill(
          "status-offline",
          unavailable ? "Unavailable" : "Offline",
          unavailable ? "Stream unreachable" : "Stream offline"
        );
        setStationOffline(audio.paused);
        setText(nowTitle, defaultTitle);
        setText(nowSubtitle, unavailable ? "Stream unavailable right now" : "Stream is off air right now");
        setMediaMetadata(defaultTitle, stationName);
        if (audio.paused) setStatus("Tap Play to retry");
      }
    } catch (err) {
      if (seq !== pollSeq) return;
      if (!audio.paused) {
        setPill("status-live", "Active & Streaming", "Stream active");
      } else {
        setPill("status-checking", "Unavailable", "Couldn't check stream");
      }
    } finally {
      window.clearTimeout(timeoutId);
      pollInFlight = false;
    }
  }

  const setMediaMetadata = (title, artist) => {
    if (!("mediaSession" in navigator) || typeof MediaMetadata !== "function") return;
    try {
      navigator.mediaSession.metadata = new MediaMetadata({
        title,
        artist: artist || stationName,
        album: stationName,
      });
    } catch (err) {
      /* Media Session is an optional enhancement. */
    }
  };

  if ("mediaSession" in navigator && typeof MediaMetadata === "function") {
    try {
      setMediaMetadata(defaultTitle, stationName);
      navigator.mediaSession.setActionHandler("play", () => {
        audio.play().catch(() => {});
      });
      navigator.mediaSession.setActionHandler("pause", () => audio.pause());
    } catch (err) {
      /* Media Session is an optional enhancement. */
    }
  }

  document.addEventListener("visibilitychange", () => {
    if (!document.hidden) refreshNowPlaying();
  });

  let pollTimer = window.setInterval(refreshNowPlaying, POLL_INTERVAL_MS);

  window.addEventListener("pagehide", () => {
    window.clearInterval(pollTimer);
    pollTimer = 0;
  });

  window.addEventListener("pageshow", () => {
    if (!pollTimer) pollTimer = window.setInterval(refreshNowPlaying, POLL_INTERVAL_MS);
    refreshNowPlaying();
  });

  refreshNowPlaying();
})();
