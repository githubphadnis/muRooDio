# DESIGN.md — internet radio visual system & design-finesse benchmark

The finish level for the radio + ingest UI: a warm **mandala + lit diya** world on warm paper.
This diya/mandala skin is the **default visual system** and is replaceable — an operator can
substitute their own station identity and styling while keeping the craft, accessibility and
honesty rules below. Public brand text is the operator-configured station name
(`RADIO_STATION_NAME`, set in the deployment environment); `muRooDio` is the internal
project/service name and must not appear in public UI.
This file is the visual standard for the landing page, the `/broadcast` "On-Air Lamp" desk, and
the ingest operator UI; read it before any UI change. The design reference images used to set
the bar are **not** copied into the repo.

## Reference benchmark

**Ref 1 — ivory square card with medallion player**

- Ivory square card field carrying an ornate concentric circular medallion: terracotta / copper /
  brass rings, beaded and dotted bands, thin gold outlines, petal and leaf arches, diamond
  accents, and filigree scrollwork in the corners.
- A lit **diya lamp** sits at top center, overlapping the ring.
- Center: a terracotta / burnt-orange **play button** with a crisp white triangle and soft warm
  glow.
- Symmetric **copper waveform bars** flank the play button.
- Quiet centered caption: `Tap to play live stream`.

**Ref 2 — standalone lit diya icon**

- Crisp self-contained diya: brass / terracotta bowl, two-tone flame (outer warm amber, inner
  pale gold) with a soft warm glow.

**Why this sets the bar:** layered geometry and micro-detail (bead, fillet, thin gold line, petal
arch) rather than one flat ring; radial symmetry and precision; a restrained warm palette
(ivory / terracotta / copper / gold); one dominant focal object (play button inside the
medallion, diya above it); glow confined to the emblem (never a wash over the page); quiet
typographic voice; and a self-contained icon that reads cleanly at small size.

## Direction / world

- Warm paper: ivory `--bg` / `--surface` sheets, ink-brown type, terracotta accents,
  copper and gold ornament. No cool grays, no neon, no dark-mode "tech" inversion.
- Automatic light/dark via `prefers-color-scheme` (no JS toggle). Dark keeps the same world:
  deep warm brown paper with the same terracotta/gold metal.
- Geometry is authored inline SVG (rings, beads, petal arches, diamonds, diya flame/bowl) and CSS;
  the ornament is part of the markup, not an image asset.

## Tokens (match `radio/radio_app/static/style.css`)

| Token | Light | Dark | Role |
|-------|-------|------|------|
| `--bg` | `#fbf6ec` | `#17120d` | warm paper page field |
| `--surface` | `#fffdf8` | `#211a13` | card / panel sheet |
| `--surface-soft` | `#faf4e8` | `#2a2118` | quiet inset band |
| `--ink` | `#24170d` | `#f4ebdd` | primary text |
| `--muted` | `#7b6755` | `#b9a890` | captions, quiet labels |
| `--accent` | `#a8431a` | `#e8925a` | terracotta / burnt orange (play disc, accents) |
| `--accent-strong` | `#833214` | `#f3b186` | link / pressed accent |
| `--accent-soft` | `#f7e8da` | `#332216` | accent tint |
| `--gold` | `#c08a4c` | `#d8ac6b` | gold outline / ornament |
| `--gold-soft` | `#f0dfc4` | `#3a2c1c` | gold fill / selection |
| `--line` | `#e9decc` | `#362b20` | hairline rule |
| `--line-strong` | `#dbc7ab` | `#4c3d2c` | stronger rule / control edge |

- **Type:** system/local stacks only — display serif (`Iowan Old Style`, `Palatino Linotype`,
  `Palatino`, `Book Antiqua`, `Georgia`, `Noto Serif Devanagari`, `serif`), body
  (`system-ui`, `Segoe UI`, `Roboto`, `Helvetica Neue`, `Arial`, `Noto Sans`,
  `Noto Sans Devanagari`, `sans-serif`), mono (`ui-monospace`, `SFMono-Regular`, `Menlo`,
  `Consolas`, `Liberation Mono`, `monospace`). Linux/Windows fallback fonts are expected and
  must not break the layout; no webfonts, no CDN requests, no emoji as icons.
- **Rhythm:** 4px spacing grid; radii from the existing scale; one focal size per screen.

## Signature details

- **Diya mark:** two-tone flame (amber outer, pale gold inner) on a brass/terracotta bowl with
  thin rim line and warm glow — used in the brand mark and the medallion top-center.
- **Layered medallion:** multiple concentric rings with beads/dots, gold hairline fillets, petal
  or leaf arches and diamond accents; stays crisp when scaled from 320px to 1440px.
- **Play button in the medallion:** terracotta disc, crisp white play triangle, soft warm glow
  confined to the emblem; authored SVG play/pause glyphs (no Unicode glyph buttons).
- **Waveform inside the player:** symmetric copper bars flanking or beneath the play disc,
  reflecting play state; dimmed honestly when off-air/checking.
- **Quiet status pills:** compact live/listener and station pills with plain honest states
  (`CHECKING` / `LIVE` / `OFF AIR` / `Unavailable`), readable label sizes, calm motion.

## What to translate / time to keep

- Keep the **focal craft** (ornate medallion, lit diya, play disc), radial **symmetry** and
  geometric **precision**, and the **restrained warm palette**.
- Translate the reference's square-card composition into the responsive page: ornate emblem +
  player on mobile (390px) and desktop (1440px), light and dark, with honest live/off-air states.
- Keep fallback font stacks working on Linux and Windows; keep reduced-motion and focus rings.
- Operators may replace the default diya/mandala skin with their own visual identity; keep the
  same state honesty, accessibility, spacing discipline and no-external-assets rules.
- No new dependencies, no external images/fonts/CDNs, no icon fonts.

## Hard no's

- No AI-slop gradients, glassmorphism, glossy 3D blobs, purple/blue SaaS palettes, gradient text,
  glow washes beyond the emblem, or generic card grids/template look.
- Do not copy unrelated reference motifs (stock mandalas, real deity photos, clip-art).
- No external assets: no webfonts, image files, CDN scripts, or emoji icons.
- No fake state, no invented metadata, no placeholder-only controls.

## Shared icons and operator surfaces

- Favicon / touch icons (`radio/radio_app/static/` and `ingest/app/static/`): a standalone diya
  SVG on a warm ivory tile (readable at 16px), with PNG renders for `apple-touch-icon.png`
  (180px), `icon-192.png`, and `icon-512.png`; linked from every page head. No external assets.
- `/broadcast` ("On-Air Lamp" desk): two-column lamp hero + controls panel. The ornate lamp
  (rings, sunburst, brass bowl, flame) glows via CSS state classes (`is-offline`, `is-checking`,
  `is-live`) driven by the existing broadcast state updates; off air dims the flame and aura.
  Every existing element ID/hook and the WebSocket/relay behavior stay intact.
- Ingest operator UI shares the same tokens, type stacks, diya header mark, panels, focus rings,
  light/dark schemes, and reduced-motion rules, with ownership confirmation kept prominent.

## Definition of done for future UI work

1. Load the `unslop` + `impeccable` skills (and `oil-ui` when direction exploration helps) and
   read this file before designing.
2. Implement the smallest coherent change; keep markup inline SVG/CSS, system fonts only.
3. Render real screenshots at **1440px and 390px**, **light and dark**, and check medallion/diya
   ornament craft, visual hierarchy, 4px spacing, alignment, contrast, focus-visible, reduced
   motion, and no overflow or clipping.
4. Confirm no external network assets, run focused tests plus the verification gate, and iterate
   at most 3 pass-and-check rounds before reporting residual issues.
