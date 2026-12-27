# Changelog

All notable changes to this project will be documented in this file.

The format is based on [Keep a Changelog](https://keepachangelog.com/en/1.1.0/),
and this project adheres to [Semantic Versioning](https://semver.org/spec/v2.0.0.html).

## [Unreleased]

### Added

- Public README and static GitHub Pages site (`site/`: overview, operator guide, technical
  notes, credits and license) deployed by `.github/workflows/pages.yml`.
- Station-name-driven branding across the radio landing page, `/broadcast` and ingest UI:
  `RADIO_STATION_NAME` and `RADIO_STATION_DESCRIPTION` drive titles, header brand, aria labels
  and stream metadata; examples and defaults stay neutral (`Radio Station`,
  `Self-hosted internet radio`).
- Ornate diya/mandala design system for the listener player, live `/broadcast` "On-Air Lamp"
  desk and ingest operator UI: warm paper/ink/terracotta/gold tokens, system font stacks,
  inline SVG ornament, automatic light/dark `prefers-color-scheme`, focus-visible and
  reduced-motion support.
- Live lamp and header diya animations driven by stream state classes (`is-offline`,
  `is-checking`, `is-live`), with reduced-motion respected.
- Shared static icons: standalone diya `favicon.svg` plus rendered `apple-touch-icon.png`
  (180px), `icon-192.png` and `icon-512.png` linked from every page.
- Content-hash asset cache-busting (`?v=<sha256[:12]>`) for CSS, JS and icons in radio and
  ingest, so deployments bypass stale browser/proxy caches for same-named assets.
- Browser live broadcaster `/broadcast` with a WebSocket relay to the Liquidsoap Harbor input:
  microphone capture, level meter, password-gated access (validated server-side), ffmpeg
  transcoding, feature-gated by `radio.live_dj`.
- Design standard in `DESIGN.md` and developer guide in `AGENTS.md`.

### Changed

- Radio landing page rebuilt as a mobile-first one-tap player with honest live/off-air states,
  accessible controls, Media Session metadata and no external assets.
- Operator UIs share the diya/mandala visual system; ingest keeps ownership confirmation
  prominent and drops the external font import.
- README, settings reference and public site synced to current configuration; internal
  operator documentation removed from the public repository.

## [0.1.0]

### Added

- Multiroom audio stack: Snapcast server + Snapweb, combined AirPlay (shairport-sync) and
  Spotify Connect (librespot) image, Navidrome library service, and Docker Compose wiring.
- Gated ingest FastAPI app: ownership confirmation in UI and API, yt-dlp download, ffmpeg
  loudnorm, filename scrub, job state and `/health/live` / `/health/ready` endpoints.
- Radio FastAPI app (playout planner + UI/API): multi-root library and jingle scan, optional
  M3U jingle playlist, deterministic playout preview, generated Liquidsoap script, Icecast
  stream, live DJ Harbor input and health endpoints.
- Shared rule-based feature flags (`common/feature_flags.py`, `config/features.json`) gating
  ingest, radio, live DJ and jingles, with `/api/features` introspection and tests.
- Container images built and published by GitHub Actions for radio, ingest and snapcast.
- Environment template (`.env.example`) and initial README.
