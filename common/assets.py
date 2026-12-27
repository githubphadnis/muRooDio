"""Content-hash cache-busting tokens for static assets."""

from __future__ import annotations

import hashlib
from pathlib import Path


def static_asset_version(static_dir: Path) -> str:
    """Short sha256 over static file names + bytes, for `?v=` query busting."""
    digest = hashlib.sha256()
    for path in sorted(p for p in static_dir.iterdir() if p.is_file()):
        digest.update(path.name.encode("utf-8"))
        try:
            digest.update(path.read_bytes())
        except OSError:
            continue
    return digest.hexdigest()[:12]
