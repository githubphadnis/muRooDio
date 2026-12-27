"""Radio playout engine and Liquidsoap/Icecast config renderer."""

from __future__ import annotations

import json
import random
from dataclasses import dataclass
from pathlib import Path
from typing import Iterable, Iterator, Sequence

AUDIO_EXTENSIONS = frozenset(
    {".mp3", ".opus", ".ogg", ".flac", ".m4a", ".aac", ".wav", ".mp4", ".m4v", ".webm", ".mkv", ".mov"}
)


def is_audio_file(path: Path) -> bool:
    """Return True when *path* is a supported audio file."""
    return path.is_file() and path.suffix.lower() in AUDIO_EXTENSIONS


def scan_library(root: Path, *, excluded: Iterable[Path] = ()) -> list[Path]:
    """Recursively list audio files under *root*, sorted for deterministic previews.

    Any directory passed in *excluded* (for example the jingles folder) is skipped
    along with its descendants.
    """
    root = Path(root)
    if not root.is_dir():
        return []
    root_resolved = root.resolve()
    exclusions = [Path(item).resolve() for item in excluded]
    files: list[Path] = []
    for path in root_resolved.rglob("*"):
        if not is_audio_file(path):
            continue
        resolved = path.resolve()
        if any(resolved == ex or ex in resolved.parents for ex in exclusions):
            continue
        files.append(resolved)
    files.sort(key=lambda p: p.relative_to(root_resolved).as_posix().casefold())
    return files


def scan_libraries(roots: Sequence[Path], *, excluded: Iterable[Path] = ()) -> list[Path]:
    """List audio files across multiple library roots, deduplicated by path."""
    seen: set[str] = set()
    files: list[Path] = []
    for root in roots:
        for path in scan_library(Path(root), excluded=excluded):
            key = str(path).casefold()
            if key in seen:
                continue
            seen.add(key)
            files.append(path)
    return files


def load_m3u_playlist(playlist_path: Path) -> list[Path]:
    """Parse an M3U playlist, keeping existing audio files in listed order."""
    playlist_path = Path(playlist_path)
    if not playlist_path.is_file():
        return []
    base = playlist_path.resolve().parent
    entries: list[Path] = []
    seen: set[str] = set()
    for raw in playlist_path.read_text(encoding="utf-8-sig", errors="replace").splitlines():
        line = raw.strip()
        if not line or line.startswith("#"):
            continue
        candidate = Path(line)
        if not candidate.is_absolute():
            candidate = (base / candidate).resolve()
        else:
            candidate = candidate.resolve()
        if not is_audio_file(candidate):
            continue
        key = str(candidate).casefold()
        if key in seen:
            continue
        seen.add(key)
        entries.append(candidate)
    return entries


def select_jingles(jingles_dir: Path, playlist_file: Path | None = None) -> list[Path]:
    """Return jingles from an explicit M3U playlist when present, else folder scan."""
    if playlist_file is not None and Path(playlist_file).is_file():
        return load_m3u_playlist(Path(playlist_file))
    return scan_library(Path(jingles_dir))


@dataclass(frozen=True)
class PlayItem:
    """One entry in the generated playout: a track or a jingle/ad."""

    kind: str
    path: Path

    @property
    def name(self) -> str:
        return self.path.name

    @property
    def title(self) -> str:
        return self.path.stem

    def to_dict(self) -> dict[str, str]:
        return {"kind": self.kind, "name": self.name, "title": self.title, "path": str(self.path)}


def _cycling(items: Sequence[Path], rng: random.Random) -> Iterator[Path]:
    """Yield a deterministic shuffled cycle, reshuffling without immediate repeats."""
    pool = [Path(item) for item in items]
    last: Path | None = None
    while True:
        order = pool[:]
        rng.shuffle(order)
        if last is not None and len(order) > 1 and order[0] == last:
            order.append(order.pop(0))
        for item in order:
            last = item
            yield item


def build_playout(
    tracks: Sequence[Path],
    jingles: Sequence[Path],
    *,
    track_count: int = 24,
    jingle_every: int = 3,
    seed: int | str | None = 0,
) -> list[PlayItem]:
    """Build a deterministic interleaved playout of tracks and jingle slots.

    One jingle is inserted after every *jingle_every* tracks when jingles exist.
    Missing library tracks produce an empty plan; jingles are optional.
    """
    if track_count < 1:
        raise ValueError("track_count must be at least 1")
    if jingle_every < 1:
        raise ValueError("jingle_every must be at least 1")
    track_list = [Path(item) for item in tracks]
    jingle_list = [Path(item) for item in jingles]
    if not track_list:
        return []

    rng = random.Random(seed)
    track_cycle = _cycling(track_list, rng)
    jingle_cycle = _cycling(jingle_list, rng) if jingle_list else None
    items: list[PlayItem] = []
    for index in range(1, track_count + 1):
        items.append(PlayItem("track", next(track_cycle)))
        if jingle_cycle is not None and index % jingle_every == 0:
            items.append(PlayItem("jingle", next(jingle_cycle)))
    return items


def render_m3u(items: Sequence[PlayItem]) -> str:
    """Render the playout as a plain M3U playlist for Liquidsoap."""
    lines = ["#EXTM3U"]
    lines.extend(str(item.path) for item in items)
    return "\n".join(lines) + "\n"


@dataclass(frozen=True)
class LiquidsoapConfig:
    """Inputs needed to render the Liquidsoap script for Icecast + live Harbor."""

    playlist_path: str
    harbor_port: int
    live_mount: str
    live_user: str
    live_password: str
    icecast_host: str
    icecast_port: int
    icecast_mount: str
    icecast_source_password: str
    station_name: str
    station_description: str
    enable_live: bool = True


def _liq_string(value: str) -> str:
    return json.dumps(value)


def normalize_mount(mount: str) -> str:
    """Ensure an Icecast mount starts with a single leading slash."""
    cleaned = mount.strip() or "/radio"
    return "/" + cleaned.lstrip("/")


def render_liquidsoap_script(config: LiquidsoapConfig) -> str:
    """Render a Liquidsoap script: live Harbor input overrides automation → Icecast.

    The generated file contains configured passwords and must stay in a private
    runtime volume (never commit it).
    """
    mount = normalize_mount(config.icecast_mount)
    lines = ["# Generated by muRooDio radio service. Do not edit by hand; do not commit."]
    if config.enable_live:
        lines.append('settings.harbor.bind_addrs := ["0.0.0.0"]')
        lines.append("")
        lines.append(
            "live = input.harbor("
            f"{_liq_string(config.live_mount)}, port={int(config.harbor_port)}, "
            f"password={_liq_string(config.live_password)}, "
            f"user={_liq_string(config.live_user)}, buffer=0.5)"
        )
    lines.append(f"automation = playlist({_liq_string(config.playlist_path)})")
    if config.enable_live:
        # track_sensitive defaults to true in Liquidsoap and would wait for the current
        # track to end before switching to live; false overrides automation immediately.
        lines.append("radio = mksafe(fallback(track_sensitive=false, [live, automation]))")
    else:
        lines.append("radio = mksafe(automation)")
    lines.extend(
        [
            "",
            "output.icecast(",
            "  %mp3(bitrate=128),",
            f"  host={_liq_string(config.icecast_host)},",
            f"  port={int(config.icecast_port)},",
            f"  password={_liq_string(config.icecast_source_password)},",
            '  user="source",',
            f"  mount={_liq_string(mount)},",
            f"  name={_liq_string(config.station_name)},",
            f"  description={_liq_string(config.station_description)},",
            "  radio)",
        ]
    )
    return "\n".join(lines) + "\n"
