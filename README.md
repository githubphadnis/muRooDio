# muRooDio

**muRooDio** is a self-hosted **multiroom audio + internet radio** stack you run on your own
hardware. It combines synchronized multiroom playback (Snapcast, AirPlay, Spotify Connect), a
Navidrome music library, an automated internet radio station (Icecast + Liquidsoap) with jingles
and a live DJ input, a browser broadcaster page, a gated YouTube channel ingest tool, and
rule-based feature flags.

muRooDio is a **product**, not a radio station and not a hosted service. It ships **no music**.
Whoever operates a deployment maps their own library, chooses the station name and description,
and is responsible for the music they play. A devotional station is one possible use; any
operator can run their own station with its own name and branding.

- **Public site (GitHub Pages):** [`site/index.html`](site/index.html) · operator guide
  [`site/guide.html`](site/guide.html) · technical notes [`site/tech.html`](site/tech.html) ·
  credits [`site/credits.html`](site/credits.html)
- **License:** [MIT](LICENSE) © muRooDio contributors · **Feedback:**
  <https://github.com/githubphadnis/muRooDio/issues>

## What muRooDio is not

- Not a hosted service or SaaS; you run it on your own server/NAS.
- Not a station brand: station name, description and branding are operator-owned.
- Not a music source: no audio is bundled.
- Not a DRM or copyright workaround: ingest requires an ownership / personal-use confirmation and
  never strips copyright or bypasses DRM.

## Capabilities

| Capability | What it does |
|------------|--------------|
| **Multiroom sync** | Snapcast server with Snapweb UI; Snapclients play synchronized streams on the LAN. |
| **AirPlay + Spotify Connect** | Combined Snapcast image runs shairport-sync and librespot as Snapcast meta-sources (host networking on a Linux Docker host; Spotify Premium required). |
| **Music library** | Navidrome reads the shared `/music` bind mount and serves its web UI/API. |
| **Automated radio** | A FastAPI radio service scans mapped library roots and jingles, builds a deterministic playout, and writes `playlist.m3u` + `liquidsoap.liq` for Liquidsoap, which streams MP3 to Icecast. |
| **Jingles / ads** | Audio or video files in `/music/jingles` (or an explicit `playlist.m3u` there), inserted after every N tracks. |
| **Live DJ** | Browser `/broadcast` desk (microphone → WebSocket → `ffmpeg` → Liquidsoap Harbor) plus any Icecast source client (e.g. B.U.T.T) on the Harbor port; live overrides automation and automation resumes on disconnect. |
| **Listener UI** | Radio landing page/player with live status, now-playing, queue preview, and light/dark design. |
| **Gated ingest** | Operator UI + API to download owned/permitted YouTube channels: yt-dlp → MP3, ffmpeg `loudnorm`, filename scrub, job history. |
| **Feature flags** | Rule-based flags in `config/features.json` with runtime context (`MUROODIO_PLAN`, `MUROODIO_USER`), fail-closed config, and plan kill switch. |

## Architecture

| Service | Image / build | Responsibility |
|---------|---------------|----------------|
| `snapcast` | `snapcast/Dockerfile` (based on `librespot-shairport-snapserver`) | Snapserver + shairport-sync + librespot; host networking; Snapweb `:1780`, stream `:1704`, TCP `:1705`. |
| `navidrome` | `deluan/navidrome:latest` | Music library web UI/API on `NAVIDROME_HOST_PORT` (default `4533`), reads `/music`. |
| `ingest` | `ingest/Dockerfile` (Python 3.12 + pinned yt-dlp + ffmpeg) | Gated ingest FastAPI UI/API on `INGEST_HOST_PORT` (default `8092`), writes `/music/youtube`. |
| `icecast` | `infiniteproject/icecast:latest` | Listener endpoint for the radio stream on `ICECAST_HOST_PORT` (default `8001`), mount `/radio`. |
| `radio` | `radio/Dockerfile` (Python 3.12 + ffmpeg) | Playout planner, listener UI/player, API, `/broadcast` page + WebSocket relay; writes `playlist.m3u` and `liquidsoap.liq`. |
| `liquidsoap` | `savonet/liquidsoap:v2.4.x-latest` | Automation playlist + live Harbor input → Icecast; live overrides automation. |

Data flow:

```
music dirs (local / NAS / NFS) ─► radio scanner ─► playlist.m3u + liquidsoap.liq ─► liquidsoap ─► icecast ─► listeners
music dirs ─► navidrome (library UI/API)          browser /broadcast ─► radio WS ─► ffmpeg ─► liquidsoap Harbor
owned YouTube channels ─► ingest (ownership gate) ─► /music/youtube
```

Full technical detail is on the [technical notes page](site/tech.html).

## Quick start (Docker Compose, any Linux container host)

Prerequisites: a Linux host with Docker Engine + Compose v2, plus storage for music. For AirPlay
and Spotify discovery, the host must allow `network_mode: host`.

```bash
git clone https://github.com/githubphadnis/muRooDio.git
cd muRooDio
cp .env.example .env
# Edit .env: replace every change-me-* placeholder and every deployment-specific default
# (bind paths, library roots, public stream URL, station name/description).
mkdir -p data/music data/music/jingles data/navidrome data/ingest
docker compose up -d --build
```

Then probe the services (replace `<host>` with your server):

```bash
curl -sS http://<host>:8092/health/live    # ingest process
curl -sS http://<host>:8092/health/ready   # ingest + yt-dlp + ffmpeg
curl -sS http://<host>:4533/ping           # navidrome -> pong
curl -sS http://<host>:8091/health/live    # radio process
curl -sS http://<host>:8091/health/ready   # library scanned, files written, live password set
curl -sS --max-time 5 http://<host>:8001/radio | head -c 256 | xxd   # stream bytes
```

| URL | Purpose |
|-----|---------|
| `http://<host>:8091/` | Radio listener page/player, API, `/broadcast` live desk |
| `http://<host>:8001/radio` | Icecast radio stream |
| `http://<host>:8092/` | Ingest operator UI |
| `http://<host>:4533/` | Navidrome |
| `http://<host>:1780/` | Snapweb (Snapcast host network) |

The detailed setup walkthrough, settings reference, troubleshooting and limitations are on the
[operator guide page](site/guide.html) and summarized below.

## Music and storage

muRooDio ships no music. The operator provides files they own or are legally allowed to use and
maps them into the containers:

- **`HOST_MUSIC_PATH`** is bind-mounted at `/music`:
  - `navidrome` reads `/music` (`ND_MUSICFOLDER=/music`) for its library UI.
  - `ingest` writes finished audio to `/music/youtube` (`INGEST_MUSIC_DIR`).
  - `radio` and `liquidsoap` mount it read-only; `RADIO_LIBRARY_DIRS` decides which container
    paths are scanned (default falls back to `RADIO_LIBRARY_DIR`, `/music`).
- **Extra roots** (e.g. an NFS/SMB share on a NAS): mount them read-only into both `radio` and
  `liquidsoap` at the same container path, then add that path to `RADIO_LIBRARY_DIRS`.
  `docker-compose.yml` shows a generic read-only NFS Docker volume example (host + export path
  come from the optional `LIBRARY_NFS_HOST` and `LIBRARY_NFS_PATH` variables, mounted at
  `/media/music`); configure it for your own NAS or delete it.
- **Jingles / ads:** put files in `HOST_MUSIC_PATH/jingles` (container `/music/jingles`). If
  `/music/jingles/playlist.m3u` exists it restricts and orders them (relative paths resolve
  against the playlist folder); otherwise the folder is scanned. The jingles folder is excluded
  from the track scan.
- **Supported media extensions** (library, jingles, playlists):
  `.mp3 .opus .ogg .flac .m4a .aac .wav .mp4 .m4v .webm .mkv .mov`. MP4/WebM/MKV/MOV are decoded
  through Liquidsoap's FFmpeg support.
- **Scan cache:** `RADIO_SCAN_CACHE_SECONDS` (default `60`) caches library/jingles scans for slow
  network volumes; `POST /api/refresh` forces a rescan and rewrites the playout files.

### Gated ingest (owned / permitted content only)

- The UI (`http://<host>:8092/`) and API (`POST /api/ingest`) both require an ownership /
  personal-use confirmation; the API rejects requests without it (`400`).
- Accepts a channel URL, `@handle`, or `UC…` channel ID; runs `yt-dlp` (MP3, loudnorm
  `I=-16:TP=-1.5:LRA=11`, filename scrub, download archive per channel) into `/music/youtube`.
- **Scrub** only sanitizes filenames/metadata for filesystem safety — it does not remove
  copyright or bypass DRM.
- Only download content you own or are legally allowed to download for personal use.

## Live broadcast

- **Browser desk:** `http://<host>:8091/broadcast` (or your public HTTPS URL + `/broadcast`).
  Enter `RADIO_LIVE_PASSWORD`, allow microphone access, press Go live. Audio is captured with
  `MediaRecorder` and sent over a same-origin WebSocket; the radio service transcodes it with
  `ffmpeg` to MP3 128 kbps stereo and pushes it to Liquidsoap's Harbor input. Keep the page in the
  foreground and the screen awake while live.
- **Icecast source client (optional):** e.g. B.U.T.T — server type Icecast2, host `<host>`, port
  `RADIO_LIVE_HOST_PORT` (default `8005`), mount `RADIO_LIVE_MOUNT` (`/live`), user
  `RADIO_LIVE_USER` (`source`), password `RADIO_LIVE_PASSWORD`.
- While a source is connected listeners hear live audio on the same stream URL; when it
  disconnects, automation resumes. Both paths are gated by `radio.live_dj`.

## Settings reference

All settings are environment variables read at startup. Replace every `change-me-*` placeholder
before deploying. Defaults below are the code/compose defaults unless noted.

### Host mounts

| Variable | Default / example | Purpose |
|----------|-------------------|---------|
| `HOST_MUSIC_PATH` | `./data/music` (set an absolute host path in production) | Bind root mounted at `/music` in `navidrome`, `ingest` (rw), `radio` and `liquidsoap` (ro). Put audio you own here; jingles go in `jingles/`. |
| `HOST_NAVIDROME_DATA` | `./data/navidrome` | Navidrome data directory (`/data`): database, config, cache. |
| `HOST_INGEST_DATA` | `./data/ingest` | Ingest job state directory (`/data`): job JSON files and logs. |
| `HOST_PIPES_PATH` | — (optional) | Shared FIFO directory for split audio-source setups; declared in `.env.example`, not wired in the default compose file. |
| `LIBRARY_NFS_HOST`, `LIBRARY_NFS_PATH` | `nas.local`, `/volume1/music` | Optional read-only NFS Docker volume example in `docker-compose.yml` (mounted into `radio` and `liquidsoap` at `/media/music`); point them at your NAS export or remove the volume. |

### Ports

| Variable | Default | Purpose |
|----------|---------|---------|
| `INGEST_HOST_PORT` | `8092` | Host port → ingest container `8090`. |
| `NAVIDROME_HOST_PORT` | `4533` | Host port → Navidrome `4533`. |
| `RADIO_HOST_PORT` | `8091` | Host port → radio service `8091`. |
| `ICECAST_HOST_PORT` | `8001` | Host port → Icecast container `8000`. |
| `RADIO_LIVE_HOST_PORT` | `8005` | Host port → Liquidsoap Harbor live input (for Icecast source clients). |
| `INGEST_PORT` | `8090` | Container-internal ingest port; keep in sync with the compose mapping. |
| `RADIO_PORT` | `8091` | Container-internal radio port; keep in sync with the compose mapping. |

Snapcast uses host networking and fixed ports from `config/snapserver.conf`: `1780` (Snapweb),
`1704` (stream), `1705` (TCP), plus AirPlay ports (`5000`/`7000` referenced in the image/config).
`TZ` (default `UTC`) is passed to the snapcast container.

### Navidrome

| Variable | Default | Purpose |
|----------|---------|---------|
| `ND_MUSICFOLDER` | `/music` | Library folder inside the Navidrome container. |
| `ND_DATAFOLDER` | `/data` | Navidrome data folder inside the container. |
| `ND_SCANSCHEDULE` | `@every 1h` | Library rescan schedule. |
| `ND_LOGLEVEL` | `info` | Navidrome log level. |
| `ND_INITIAL_USER` | — (commented, optional) | Optional first admin username; otherwise create the admin in the Navidrome UI on first run. Not forwarded by the default compose file — add it to the `navidrome` service environment to use it. |
| `ND_INITIAL_PASSWORD` | `change-me` (commented, optional) | Optional first admin password (placeholder; use a real secret). Same forwarding note as `ND_INITIAL_USER`. |

The compose file also sets `ND_SESSIONTIMEOUT=24h` directly on the Navidrome service.

### Ingest

| Variable | Default | Purpose |
|----------|---------|---------|
| `INGEST_PORT` | `8090` | Ingest HTTP port inside the container. |
| `INGEST_MUSIC_DIR` | `/music/youtube` | Output directory for finished audio; must be under the shared music mount. |
| `INGEST_JOBS_DIR` | `/data/jobs` | Job JSON state directory. |
| `INGEST_MAX_JOBS` | `1` | Max concurrent yt-dlp jobs; extra requests return `429`. |
| `INGEST_TIMEOUT_SEC` | `21600` | Per-job yt-dlp timeout in seconds (code default; add to the compose environment to override). |
| `LOG_LEVEL` | `INFO` | Log level for ingest and radio. |
| `RADIO_STATION_NAME` | `Radio Station` (example) | Station name shown in the ingest UI. |

### Radio

| Variable | Default | Purpose |
|----------|---------|---------|
| `RADIO_PORT` | `8091` | Radio HTTP port inside the container. |
| `RADIO_LIBRARY_DIR` | `/music` | Fallback single library root when `RADIO_LIBRARY_DIRS` is empty. |
| `RADIO_LIBRARY_DIRS` | unset in code → `RADIO_LIBRARY_DIR` (`/music`); the compose file sets an example list | Comma-separated library roots scanned recursively for supported media. Set it to your own roots (e.g. `/music,/media/nas/library`). |
| `RADIO_SCAN_CACHE_SECONDS` | `60` | Cache TTL for library/jingles scans (`0` disables the cache). |
| `RADIO_JINGLES_DIR` | `/music/jingles` | Jingles/ads folder; excluded from the track scan. |
| `RADIO_JINGLES_PLAYLIST` | `/music/jingles/playlist.m3u` | Optional M3U that restricts/orders jingles when present. |
| `RADIO_JINGLE_EVERY` | `3` | Insert one jingle after every N tracks (minimum 1). |
| `RADIO_TRACK_COUNT` | `24` | Tracks per generated playout cycle (minimum 1). |
| `RADIO_DATA_DIR` | `/data/radio` | Shared volume for generated files. |
| `RADIO_PLAYLIST_PATH` | `/data/radio/playlist.m3u` | Generated M3U path read by Liquidsoap. |
| `RADIO_LIQUIDSOAP_SCRIPT` | `/data/radio/liquidsoap.liq` | Generated Liquidsoap script path. |
| `RADIO_ICECAST_MOUNT` | `/radio` | Stream mount name (also the public stream path). |
| `RADIO_PUBLIC_STREAM_URL` | — (empty) | Public stream URL used by the listener page/API. When empty, the browser falls back to `http(s)://<page-host>:<RADIO_PUBLIC_ICECAST_PORT><RADIO_ICECAST_MOUNT>`. |
| `RADIO_PUBLIC_ICECAST_PORT` | `8001` (compose sets it from `ICECAST_HOST_PORT`) | Public Icecast port used in that fallback URL. |
| `RADIO_ICECAST_HOST` | `icecast` | Internal Icecast hostname radio uses for status queries. |
| `RADIO_ICECAST_PORT` | `8000` | Internal Icecast port. |
| `RADIO_STATION_NAME` | `Radio Station` (example) | Public station name: listener page, `/broadcast`, ingest UI, Icecast source name, generated Liquidsoap script. |
| `RADIO_STATION_DESCRIPTION` | `Self-hosted internet radio` (example) | Station description in the listener meta/about copy and Icecast source metadata. |

### Icecast

| Variable | Default | Purpose |
|----------|---------|---------|
| `ICECAST_HOST_PORT` | `8001` | Host port for the Icecast listener endpoint. |
| `ICECAST_HOSTNAME` | `localhost` | Icecast hostname setting. |
| `ICECAST_SOURCE_PASSWORD` | `change-me-icecast-source` | Shared source password; must match between the `icecast` service and the radio service (written into `liquidsoap.liq`). |
| `ICECAST_ADMIN_PASSWORD` | `change-me-icecast-admin` | Icecast admin password. |
| `ICECAST_RELAY_PASSWORD` | `change-me-icecast-relay` | Icecast relay password. |
| `ICECAST_MAX_CLIENTS` | `100` | Listener connection limit. |
| `ICECAST_MAX_SOURCES` | `4` | Source connection limit. |

### Live DJ / Liquidsoap Harbor

| Variable | Default | Purpose |
|----------|---------|---------|
| `RADIO_LIVE_HOST_PORT` | `8005` | Host port for the Harbor live input (for Icecast source clients on the LAN/Tailscale; not required for the browser relay, which connects internally). |
| `RADIO_LIVE_HOST` | `liquidsoap` | Internal hostname radio uses for the Harbor input. |
| `RADIO_LIVE_MOUNT` | `live` | Harbor mount (Icecast source client mount `/live`). |
| `RADIO_LIVE_USER` | `source` | Harbor source username. |
| `RADIO_LIVE_PASSWORD` | `change-me-live-password` | Live password for `/broadcast` and Icecast source clients. Must not be empty or start with `change-me-`; otherwise radio readiness degrades (`503`) and the broadcaster refuses to start. |
| `RADIO_LIVE_PORT` | `8005` | Container-internal Harbor port (Liquidsoap and radio relay). |
| `RADIO_CONTROL_TOKEN` | — (empty = disabled) | Optional secret enabling `POST /api/refresh` via header `X-Radio-Control-Token`. Empty or `change-me-*` values disable the endpoint (`403`). |

### Snapcast / device names

| Variable | Default | Purpose |
|----------|---------|---------|
| `SNAPCAST_DEVICE_NAME` | `muRooDio` | Declared in `.env.example` for the Snapcast device name. The default compose file passes only `TZ` to the snapcast service and the shipped `config/snapserver.conf` sets device names to `muRooDio` — change `config/snapserver.conf` and rebuild the snapcast image to rename discovery. |
| `AIRPLAY_NAME` | unset (defaults to `SNAPCAST_DEVICE_NAME`) | Optional AirPlay discovery name declared in `.env.example` (not forwarded by the default compose file). |
| `SPOTIFY_NAME` | unset (defaults to `SNAPCAST_DEVICE_NAME`) | Optional Spotify Connect discovery name declared in `.env.example` (not forwarded by the default compose file). |
| `TZ` | `UTC` | Timezone passed to the snapcast container. |

### Feature flags and context

| Variable | Default | Purpose |
|----------|---------|---------|
| `MUROODIO_PLAN` | `selfhosted` | Plan/tier context value matched by rules in `config/features.json`. Set `disabled` to use the shipped kill-switch rule and turn every flag off. |
| `MUROODIO_USER` | `local` | User/account context value matched by rules. |
| `MUROODIO_FEATURES_FILE` | `/app/config/features.json` (image default) | Optional override path for the feature config file inside the container. |

## Feature flags

Every product feature is gated by the shared rule engine (`common/feature_flags.py`), config
`config/features.json` (baked into the radio and ingest images at `/app/config/features.json`),
and the runtime context from `MUROODIO_PLAN` / `MUROODIO_USER`.

| Flag | Gates | Default |
|------|-------|---------|
| `ingest.enabled` | Ingest UI, jobs API, `/api/ingest`, ingest readiness | `true` |
| `radio.enabled` | Radio UI/API, playout generation, playlist endpoint, radio readiness | `true` |
| `radio.live_dj` | Harbor live input in the generated Liquidsoap script, listener live section, `/broadcast` page + WebSocket relay | `true` |
| `radio.jingles` | Jingle selection and insertion in the playout | `true` |

- **Rule schema:** each flag has a `default` boolean and ordered `rules`:
  `{"when": {"plan": ["free", "pro"], "user": ["account-name"]}, "enabled": true}`. Every key in
  `when` must match (case-insensitive; string or list of strings). Rules run in order and the
  **last matching rule wins**. Unknown flags evaluate to `false`.
- **Fail closed:** a missing or invalid config (or invalid JSON/schema) makes every flag `false`,
  reports `config_loaded: false` on `/api/features`, and makes readiness return `503`.
- **Kill switch:** the shipped config sets every flag to `false` when `MUROODIO_PLAN=disabled`;
  the default `selfhosted` context keeps all flags on.
- **Inspect state (no secrets):** `GET :8091/api/features` (radio) and `GET :8092/api/features`
  (ingest).
- **When a flag is off:** that service's UI/API returns `404` with `Feature disabled: …` and its
  `/health/ready` returns `503` `{"status":"disabled","feature":"…"}`; `/health/live` stays `200`.
- There is no in-app admin UI for flags; edit `config/features.json` in your fork and rebuild the
  radio/ingest images, or point `MUROODIO_FEATURES_FILE` at a mounted config file.

## Branding and assets

- **Station name / description:** set `RADIO_STATION_NAME` and `RADIO_STATION_DESCRIPTION` in
  your environment and restart/redeploy so the radio/ingest services and generated Liquidsoap
  script pick them up. There is no admin UI for this.
- **Logo, favicon and icons:** the web UIs ship a diya vector favicon and PNG touch icons in
  `radio/radio_app/static/` and `ingest/app/static/` (`favicon.svg`, `apple-touch-icon.png`,
  `icon-192.png`, `icon-512.png`). Replace those files in your fork and rebuild the images.
- **Public GitHub Pages site:** `site/` is self-contained with `site/assets/favicon.svg`,
  `site/assets/diya.svg` and `site/assets/mandala.svg`; replace those vector files to rebrand the
  site. No external fonts, images, scripts or CDNs are used.
- **Snapcast discovery names** live in `config/snapserver.conf` (rebuild the snapcast image).
- **Design system:** the UIs and site follow [`DESIGN.md`](DESIGN.md) (warm ivory paper,
  terracotta/copper/gold, inline SVG/CSS, system fonts, light/dark via `prefers-color-scheme`,
  reduced-motion support).

## Security, secrets and backups

- Replace every `change-me-*` placeholder: Icecast source/admin/relay passwords,
  `RADIO_LIVE_PASSWORD`, and (if used) `ND_INITIAL_PASSWORD`. Set `RADIO_CONTROL_TOKEN` to a
  random secret only if you need the refresh API.
- `.env` is gitignored — never commit it. Keep generated `playlist.m3u`/`liquidsoap.liq` private:
  they are written to the shared radio config volume and `liquidsoap.liq` contains configured
  passwords.
- The ingest UI/API and browser broadcaster have no user accounts beyond the ownership
  confirmation and the live password; the broadcast relay rate-limits failed password attempts
  (5 per 60 s per client). Expose only what you intend through a TLS-terminating reverse proxy and
  restrict operator pages at the network/proxy layer.
- If you put the radio behind a domain, route the stream mount path to Icecast and everything
  else to the radio service; evaluate the stream-path rule **before** any catch-all root rule, and
  set `RADIO_PUBLIC_STREAM_URL` to the public stream URL.
- **Backups are operator-owned:** back up your music library, `HOST_NAVIDROME_DATA`,
  `HOST_INGEST_DATA` (job history, optional), and the radio config volume (contains the generated
  script with secrets — store securely). The Spotify cache volume is regenerable.

## Limitations (verified from the code)

- No in-app settings/admin UI: configuration is environment variables + restart/redeploy; feature
  flags and Snapcast config are baked into images; UI icons/logo are files you replace and
  rebuild.
- No music is bundled; the library is whatever you mount and have rights to use.
- No DRM circumvention or copyright stripping; ingest is gated by an ownership/personal-use
  confirmation only (a confirmation, not a rights check). Ingest depends on yt-dlp and pinned
  versions; rebuild with a newer yt-dlp release/checksum if a source changes.
- Spotify Connect via librespot requires **Spotify Premium**.
- AirPlay/Spotify mDNS discovery expects a Linux Docker host with host networking; it is not
  reliable under Docker Desktop on Windows.
- Browser broadcast: one `ffmpeg` relay per WebSocket connection, transcodes to MP3 128 kbps
  stereo; keep the page open/foreground; microphone capture requires a secure context (HTTPS or
  localhost). No recording, scheduling or stream history is stored.
- Playout is a deterministic shuffled cycle regenerated at startup or via refresh with jingles
  inserted every N tracks — not a clock/calendar scheduler.
- One station per deployment (single Icecast mount, station name/description and live input).
- PWA/offline support and Home Assistant integration are not implemented; Volumio is a non-goal.
- Live playback/container behavior is verified on the operator's host; unit tests cover the
  playout engine, auth gating, broadcaster relay, feature flags and rendered UI contracts.

## Development and checks

```bat
python -m venv .venv
.venv\Scripts\python.exe -m pip install -r requirements-dev.txt
.venv\Scripts\python.exe -m pytest -q
.venv\Scripts\python.exe %USERPROFILE%/.config/opencode/oc-baseline/verify.py --json --keep-going
```

The deterministic verification gate runs syntax checks and the pytest suite (`tests/`,
`ingest/tests/`, `radio/tests/`). GitHub Actions runs `pytest -q` and publishes container images
for radio, ingest and snapcast to GHCR on pushes to `master`/`main` touching relevant paths.

Repo map:

| Path | Purpose |
|------|---------|
| `radio/` | Radio FastAPI app (planner, UI/API, `/broadcast`, engine, relay) + tests |
| `ingest/` | Gated ingest FastAPI app + tests |
| `common/` | Shared feature-flag engine and static asset versioning |
| `config/` | `features.json` (feature flags) and `snapserver.conf` (Snapcast config) |
| `snapcast/` | Snapcast image Dockerfile |
| `docker-compose.yml` | Self-contained Compose stack (builds images locally) |
| `site/` | Static GitHub Pages site (relative links only, no external assets) |
| `scripts/smoke-health.sh` | Health probe helper (`./scripts/smoke-health.sh <host>`) |
| `.github/workflows/` | Image publish workflow and GitHub Pages deployment for `site/` |
| `DESIGN.md` | Visual system and design benchmark |
| `CHANGELOG.md` | Notable changes |
| `LICENSE` | MIT license |

## Public site (GitHub Pages)

`site/` is deployed by `.github/workflows/pages.yml` on pushes to `master`/`main` affecting
`site/**` (or manual dispatch). Pages:

- [Home / overview](site/index.html) — what muRooDio is and is not, capabilities, roles
- [Operator guide](site/guide.html) — deployment, music, ingest, live broadcast, full settings
  reference, branding, flags, security, limitations, troubleshooting
- [Technical notes](site/tech.html) — services, data flow, endpoints, media formats, config model,
  dev/test stack, repo structure
- [About, credits and license](site/credits.html)

## Legal notice

Use ingest only for content you **own** or are **legally allowed** to download for personal use.
Both the ingest UI and API require an ownership / personal-use confirmation before any download
starts. **Scrub** sanitizes filenames and metadata for filesystem safety — it is **not** stripping
copyright and does **not** bypass DRM.

## Credits and license

muRooDio is released under the [MIT License](LICENSE) © muRooDio contributors. It builds on
third-party open-source components (Snapcast, Navidrome, Icecast, Liquidsoap, yt-dlp, ffmpeg,
FastAPI, Uvicorn, Jinja2 and others); see [credits](site/credits.html) for the factual list.
Feedback and issues: <https://github.com/githubphadnis/muRooDio/issues>.

---

muRooDio — self-hosted multiroom audio and internet radio. Station name, content and branding
belong to whoever operates the deployment.
