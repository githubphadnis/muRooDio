# AGENTS.md — muRooDio

muRooDio is self-hosted multiroom audio plus an operator-run internet radio product. It ships
no music and no station identity: whoever operates a deployment maps their own library, chooses
the station name and description, and owns the branding. Docker Compose deploys the stack.

## Stack

| Layer | Choice |
|-------|--------|
| Multiroom sync | Snapcast (`snapserver` + clients) |
| AirPlay + Spotify → Snapcast | Combined image with shairport-sync + librespot |
| Library UI | Navidrome |
| Ingest | FastAPI glue: gated yt-dlp + ffmpeg loudnorm + filename scrub; ownership checkbox required |
| Radio | FastAPI radio service (playout planner + UI/API + `/broadcast`), Icecast stream, Liquidsoap automation with live DJ Harbor input |
| Frontend | FastAPI + Jinja templates, plain CSS, vanilla JS, system fonts and inline SVG/CSS only |
| Deploy | Docker Compose; radio, ingest and snapcast images built by GitHub Actions → GHCR |
| Out of scope | Home Assistant (later), DRM circumvention |

## Repo map

| Path | Purpose |
|------|---------|
| `README.md` | Product overview, setup, settings reference, repo links |
| `site/` | Static GitHub Pages site (overview, guide, technical notes, credits) |
| `radio/` | Radio FastAPI app + tests (library/jingles scan, playout preview, generated Liquidsoap config, `/broadcast`) |
| `ingest/` | Gated ingest FastAPI app + tests |
| `common/` | Shared feature-flag engine and static asset versioning |
| `config/` | `features.json` (feature flags) and `snapserver.conf` (Snapcast config) |
| `snapcast/` | Snapcast image Dockerfile |
| `tests/` | Shared tests (feature flags) |
| `scripts/` | `smoke-health.sh` health probe helper |
| `docker-compose.yml`, `portainer-*.y*ml` | Compose stack (local build + published GHCR images) |
| `DESIGN.md` | Visual system + design-finesse standard |
| `CHANGELOG.md` | Notable product changes |
| `LICENSE` | MIT license |
| `.github/workflows/` | Image publish and GitHub Pages deploy |
| `~/.config/opencode/` (global) | OC Baseline framework (agents, commands, skills, verification gate); no repo `.opencode/` copy |

Internal operator docs live outside this repository.

## Commands (Windows: cmd.exe or Git Bash only — never PowerShell)

```bat
python -m venv .venv
.venv\Scripts\python.exe -m pip install -r requirements-dev.txt
.venv\Scripts\python.exe -m pytest -q
.venv\Scripts\python.exe %USERPROFILE%/.config/opencode/oc-baseline/verify.py --json
```

- Deterministic verification gate: `python %USERPROFILE%/.config/opencode/oc-baseline/verify.py --json`
  from the repo root (prefers `.venv`). Exit 0 only when every planned step passed; `no_steps` /
  exit 2 is NOT verified.
- The root `tests/` directory makes the built-in Python adapter detect tests automatically;
  `pytest -q` discovers `tests/`, `ingest/tests/`, and `radio/tests/`.
- Do not run Docker locally on a workstation; container smoke checks run on the target Linux host.
- Health smoke from a machine that can reach the host: `./scripts/smoke-health.sh <host>`.

## Configuration

- `.env.example` documents env names; `.env` is gitignored. Never commit values.
- Host binds: `HOST_MUSIC_PATH`, `HOST_NAVIDROME_DATA`, `HOST_INGEST_DATA`, `HOST_PIPES_PATH`.
- Ingest: `INGEST_MUSIC_DIR`, `INGEST_JOBS_DIR`, `INGEST_MAX_JOBS`, `INGEST_TIMEOUT_SEC`.
- Radio: `RADIO_PORT`/`RADIO_HOST_PORT`, `RADIO_LIBRARY_DIRS`, `RADIO_JINGLES_DIR`,
  `RADIO_JINGLES_PLAYLIST`, `RADIO_JINGLE_EVERY`, `RADIO_STATION_NAME`,
  `RADIO_STATION_DESCRIPTION`, `RADIO_PUBLIC_STREAM_URL`, `RADIO_LIVE_*`, `RADIO_CONTROL_TOKEN`
  (optional `POST /api/refresh` token), `RADIO_ICECAST_MOUNT`, `ICECAST_*`. Optional read-only
  library NFS volume uses `LIBRARY_NFS_HOST` / `LIBRARY_NFS_PATH`. Passwords are secrets — set
  them in the deployment environment only.
- Feature config is baked into images at `/app/config/features.json`; missing/invalid config fails
  closed. `RADIO_LIVE_PASSWORD` must not remain a `change-me-*` placeholder.
- Jingles/ads: drop audio files into the jingles folder (default `/music/jingles`); an optional
  `playlist.m3u` there restricts/orders them.

## Legal / safety (non-negotiable)

- Ingest is only for content you **own** or are **legally allowed** to download for personal use.
- Ingest UI **and API** must require ownership/personal-use confirmation; never start a download
  without it.
- **Scrub** sanitizes filenames/metadata for filesystem safety — it is **not** stripping
  copyright and does not bypass DRM.

## Feature flags (all product features)

- Every new/changed product feature must be gated through the shared rule engine
  (`common/feature_flags.py`, config `config/features.json`, env context `MUROODIO_PLAN` /
  `MUROODIO_USER`). Current flags: `ingest.enabled`, `radio.enabled`, `radio.live_dj`,
  `radio.jingles` (all default `true` for the self-hosted deployment).
- Document new flags + defaults in `config/features.json`, `.env.example`, README, and tests
  covering on/off plus at least one rule-based plan context case. Feature flags support ordered
  tier rules (`when` rules on plan/user; last match wins).
- `/api/features` on ingest and radio shows the evaluated `plan`, `user`, and flags (no secrets).

## Configuration baked into images

- Config files are baked into images (`config/features.json` → `/app/config/features.json` in
  radio/ingest; `config/snapserver.conf` in the snapcast image); avoid relative host config
  mounts that container platforms resolve unpredictably.
- AirPlay/Spotify mDNS expects a Linux Docker host with `network_mode: host` (not Docker Desktop
  on Windows). Spotify Connect requires Spotify Premium.

## Code style, scope and constraints

- Keep changes scoped; match the surrounding architecture, naming, typing, error handling and
  formatting. Do not refactor unrelated code.
- Prefer clear, modern, idiomatic code; validate inputs at boundaries, handle errors explicitly,
  avoid silent fallbacks, and keep security and observability in mind.
- Add or update focused tests for new behavior and failure paths. Never weaken, delete, or skip
  existing tests, lint rules, or type checks to make a check pass.
- Do not add dependencies without a concrete reason. Standard library and existing project
  helpers come first; no external fonts, images, CDN scripts, or emoji icons in the UI.
- Never hardcode secrets, credentials, or machine-specific host paths; use env names from
  `.env.example`.
- Update `README.md`, `site/`, `.env.example` and `CHANGELOG.md` when behavior or configuration
  changes. Report anything not verified locally as `UNVERIFIED: [what + why]`.
- Do not commit or push unless asked. Never force-push shared branches or skip hooks.

## Public repository hygiene

- This repository is public-facing: no secrets, tokens, passwords, private hostnames, LAN IPs,
  personal paths, or deployment-specific production details in code, docs, compose files, env
  examples, changelog or issues. Use generic placeholders (`example.com`, `nas.local`,
  `/srv/...`, `change-me-*`).
- Station name, description, content and branding belong to the operator; default examples stay
  neutral (`Radio Station`, `Self-hosted internet radio`).

## Design finesse standard

- Any UI work must read `DESIGN.md` and load the `unslop` + `impeccable` skills (and `oil-ui`
  when direction exploration helps) before designing. The default skin is the ornate diya/mandala
  world on warm paper; it is replaceable by an operator's own visual identity.
- Verify rendered screenshots at **1440px and 390px**, **light and dark**, before finishing.
- System/local fonts and inline SVG/CSS only: no external fonts, images, CDN scripts, or emoji
  icons. Ship honest states and keep feature flags for product behavior.
