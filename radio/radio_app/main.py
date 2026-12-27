"""muRooDio radio service — playout planner, Liquidsoap renderer, UI/API."""

from __future__ import annotations

import asyncio
import hmac
import json
import logging
import os
import tempfile
import threading
import time
from contextlib import asynccontextmanager
from dataclasses import dataclass
from pathlib import Path
from typing import Any, AsyncIterator

import httpx
from fastapi import FastAPI, HTTPException, Query, Request, WebSocket, WebSocketDisconnect
from fastapi.responses import HTMLResponse, JSONResponse, PlainTextResponse
from fastapi.staticfiles import StaticFiles
from fastapi.templating import Jinja2Templates

from common.assets import static_asset_version
from common.feature_flags import all_flags, config_status, describe_features, is_enabled
from .broadcast import build_ffmpeg_command, input_format_for, relay_audio
from .engine import (
    LiquidsoapConfig,
    PlayItem,
    build_playout,
    normalize_mount,
    render_liquidsoap_script,
    render_m3u,
    scan_libraries,
    select_jingles,
)

LOG_LEVEL = os.getenv("LOG_LEVEL", "INFO").upper()
logging.basicConfig(
    level=getattr(logging, LOG_LEVEL, logging.INFO),
    format="%(asctime)s %(levelname)s %(name)s %(message)s",
)
log = logging.getLogger("muroodio.radio")


def _env_int(name: str, default: int) -> int:
    raw = os.getenv(name)
    if raw is None or not raw.strip():
        return default
    try:
        return int(raw)
    except ValueError:
        log.warning("invalid %s=%r; using %s", name, raw, default)
        return default


def _env_path(name: str, default: str) -> Path:
    raw = os.getenv(name)
    return Path(raw) if raw and raw.strip() else Path(default)


@dataclass(frozen=True)
class RadioSettings:
    """Runtime settings from environment variables (secret values never exposed)."""

    port: int
    library_dirs: tuple[Path, ...]
    jingles_dir: Path
    jingles_playlist: Path
    jingle_every: int
    track_count: int
    data_dir: Path
    playlist_path: Path
    script_path: Path
    harbor_port: int
    live_host: str
    live_mount: str
    live_user: str
    live_password: str
    icecast_host: str
    icecast_port: int
    icecast_mount: str
    icecast_source_password: str
    station_name: str
    station_description: str
    public_stream_url: str
    public_icecast_port: int
    control_token: str
    scan_cache_seconds: int


def load_settings() -> RadioSettings:
    data_dir = _env_path("RADIO_DATA_DIR", "/data/radio")
    library_dir = _env_path("RADIO_LIBRARY_DIR", "/music")
    raw_dirs = (os.getenv("RADIO_LIBRARY_DIRS") or "").strip()
    if raw_dirs:
        library_dirs = tuple(
            Path(part.strip()) for part in raw_dirs.split(",") if part.strip()
        )
    else:
        library_dirs = (library_dir,)
    return RadioSettings(
        port=_env_int("RADIO_PORT", 8091),
        library_dirs=library_dirs,
        jingles_dir=_env_path("RADIO_JINGLES_DIR", "/music/jingles"),
        jingles_playlist=_env_path(
            "RADIO_JINGLES_PLAYLIST", "/music/jingles/playlist.m3u"
        ),
        jingle_every=max(1, _env_int("RADIO_JINGLE_EVERY", 3)),
        track_count=max(1, _env_int("RADIO_TRACK_COUNT", 24)),
        data_dir=data_dir,
        playlist_path=_env_path("RADIO_PLAYLIST_PATH", str(data_dir / "playlist.m3u")),
        script_path=_env_path(
            "RADIO_LIQUIDSOAP_SCRIPT", str(data_dir / "liquidsoap.liq")
        ),
        harbor_port=_env_int("RADIO_LIVE_PORT", 8005),
        live_host=os.getenv("RADIO_LIVE_HOST", "liquidsoap").strip() or "liquidsoap",
        live_mount=os.getenv("RADIO_LIVE_MOUNT", "live").strip() or "live",
        live_user=os.getenv("RADIO_LIVE_USER", "source").strip() or "source",
        live_password=os.getenv("RADIO_LIVE_PASSWORD", "change-me-live-password"),
        icecast_host=os.getenv("RADIO_ICECAST_HOST", "icecast").strip() or "icecast",
        icecast_port=_env_int("RADIO_ICECAST_PORT", 8000),
        icecast_mount=normalize_mount(os.getenv("RADIO_ICECAST_MOUNT", "/radio")),
        icecast_source_password=os.getenv(
            "ICECAST_SOURCE_PASSWORD", "change-me-icecast-source"
        ),
        station_name=os.getenv("RADIO_STATION_NAME", "Radio Station"),
        station_description=os.getenv(
            "RADIO_STATION_DESCRIPTION", "Self-hosted internet radio"
        ),
        public_stream_url=(os.getenv("RADIO_PUBLIC_STREAM_URL") or "").strip(),
        public_icecast_port=_env_int("RADIO_PUBLIC_ICECAST_PORT", 8001),
        control_token=(os.getenv("RADIO_CONTROL_TOKEN") or "").strip(),
        scan_cache_seconds=max(0, _env_int("RADIO_SCAN_CACHE_SECONDS", 60)),
    )


_scan_cache_lock = threading.Lock()
_scan_cache: dict[str, Any] = {}
_regen_lock = threading.Lock()
_write_lock = threading.Lock()


def _inventory(
    settings: RadioSettings, *, force: bool = False
) -> tuple[list[Path], list[Path]]:
    """Scan all library roots + jingles, with a short cache for slow network volumes."""
    key = (
        tuple(str(p) for p in settings.library_dirs),
        str(settings.jingles_dir),
        str(settings.jingles_playlist),
    )
    now = time.monotonic()
    ttl = settings.scan_cache_seconds
    if not force and ttl > 0:
        with _scan_cache_lock:
            cached = _scan_cache.get("inventory")
            if cached and cached["key"] == key and now - cached["at"] < ttl:
                return cached["tracks"], cached["jingles"]
    tracks = scan_libraries(settings.library_dirs, excluded=[settings.jingles_dir])
    jingles = select_jingles(settings.jingles_dir, settings.jingles_playlist)
    if ttl > 0:
        with _scan_cache_lock:
            _scan_cache["inventory"] = {
                "key": key,
                "at": now,
                "tracks": tracks,
                "jingles": jingles,
            }
    return tracks, jingles


def _require_radio_enabled() -> None:
    if not is_enabled("radio.enabled"):
        raise HTTPException(status_code=404, detail="Feature disabled: radio.enabled")


def _require_live_dj_enabled() -> None:
    if not is_enabled("radio.live_dj"):
        raise HTTPException(status_code=404, detail="Feature disabled: radio.live_dj")


def _require_control_token(settings: RadioSettings, provided: str | None) -> None:
    expected = settings.control_token
    if not expected or expected.startswith("change-me-"):
        raise HTTPException(status_code=403, detail="Control API disabled")
    if not provided:
        raise HTTPException(
            status_code=401,
            detail="Control token required",
            headers={"WWW-Authenticate": "X-Radio-Control-Token"},
        )
    if not hmac.compare_digest(provided.encode("utf-8"), expected.encode("utf-8")):
        raise HTTPException(status_code=403, detail="Invalid control token")


def _live_password_configured(settings: RadioSettings) -> bool:
    value = settings.live_password.strip()
    return bool(value) and not value.startswith("change-me-")


class _FailureLimiter:
    """Tiny in-memory failed-attempt limiter for the public broadcast endpoint."""

    def __init__(self, max_attempts: int = 5, window_seconds: float = 60.0) -> None:
        self.max_attempts = max_attempts
        self.window_seconds = window_seconds
        self._lock = threading.Lock()
        self._failures: dict[str, list[float]] = {}

    def _recent(self, key: str, now: float) -> list[float]:
        cutoff = now - self.window_seconds
        recent = [stamp for stamp in self._failures.get(key, []) if stamp > cutoff]
        if recent:
            self._failures[key] = recent
        else:
            self._failures.pop(key, None)
        return recent

    def blocked(self, key: str) -> bool:
        with self._lock:
            return len(self._recent(key, time.monotonic())) >= self.max_attempts

    def fail(self, key: str) -> None:
        with self._lock:
            now = time.monotonic()
            recent = self._recent(key, now)
            recent.append(now)
            self._failures[key] = recent

    def reset(self, key: str) -> None:
        with self._lock:
            self._failures.pop(key, None)

    def clear(self) -> None:
        with self._lock:
            self._failures.clear()


_broadcast_limiter = _FailureLimiter()


def _broadcast_client_key(websocket: WebSocket) -> str:
    headers = websocket.headers
    forwarded = (headers.get("cf-connecting-ip") or "").strip()
    if not forwarded:
        forwarded = (headers.get("x-forwarded-for") or "").split(",", 1)[0].strip()
    if forwarded:
        return forwarded
    return websocket.client.host if websocket.client else "unknown"


async def _websocket_error(websocket: WebSocket, message: str) -> None:
    try:
        await websocket.send_json({"type": "error", "message": message})
    except Exception:
        pass
    try:
        await websocket.close(code=1008)
    except Exception:
        pass


def _collect(
    settings: RadioSettings,
    *,
    track_count: int | None = None,
    seed: int = 0,
    force: bool = False,
) -> tuple[list[Path], list[Path], list[PlayItem]]:
    tracks, raw_jingles = _inventory(settings, force=force)
    jingles = raw_jingles if is_enabled("radio.jingles") else []
    items = build_playout(
        tracks,
        jingles,
        track_count=track_count if track_count is not None else settings.track_count,
        jingle_every=settings.jingle_every,
        seed=seed,
    )
    return tracks, jingles, items


def _write_atomic(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with _write_lock:
        tmp: Path | None = None
        try:
            with tempfile.NamedTemporaryFile(
                "w",
                encoding="utf-8",
                newline="\n",
                dir=path.parent,
                prefix=f".{path.name}.",
                suffix=".tmp",
                delete=False,
            ) as handle:
                tmp = Path(handle.name)
                handle.write(text)
            os.chmod(tmp, 0o644)  # Liquidsoap runs as a different non-root user.
            tmp.replace(path)
        except Exception:
            if tmp is not None:
                tmp.unlink(missing_ok=True)
            raise


def regenerate(settings: RadioSettings, *, seed: int = 0) -> dict[str, Any]:
    """Scan library/jingles, build the playout, and write playlist + Liquidsoap script."""
    with _regen_lock:
        tracks, jingles, items = _collect(settings, seed=seed, force=True)
        playlist_text = render_m3u(items)
        script_text = render_liquidsoap_script(
            LiquidsoapConfig(
                playlist_path=str(settings.playlist_path),
                harbor_port=settings.harbor_port,
                live_mount=settings.live_mount,
                live_user=settings.live_user,
                live_password=settings.live_password,
                icecast_host=settings.icecast_host,
                icecast_port=settings.icecast_port,
                icecast_mount=settings.icecast_mount,
                icecast_source_password=settings.icecast_source_password,
                station_name=settings.station_name,
                station_description=settings.station_description,
                enable_live=is_enabled("radio.live_dj"),
            )
        )
        _write_atomic(settings.playlist_path, playlist_text)
        _write_atomic(settings.script_path, script_text)
        return {
            "status": "ok",
            "tracks": len(tracks),
            "jingles": len(jingles),
            "items": [item.to_dict() for item in items],
            "playlist": str(settings.playlist_path),
            "liquidsoap_script": str(settings.script_path),
        }


@asynccontextmanager
async def lifespan(_app: FastAPI) -> AsyncIterator[None]:
    settings = load_settings()
    if not is_enabled("radio.enabled"):
        log.warning("radio.enabled is off; skipping initial playout render")
        yield
        return
    try:
        summary = regenerate(settings)
        log.info(
            "radio ready roots=%s jingles=%s items=%s playlist=%s",
            len(settings.library_dirs),
            summary["jingles"],
            len(summary["items"]),
            summary["playlist"],
        )
    except OSError as exc:
        log.warning("initial playout render failed: %s", exc)
    yield


app = FastAPI(title="muRooDio Radio", version="0.1.0", lifespan=lifespan)
templates = Jinja2Templates(directory=str(Path(__file__).parent / "templates"))
static_dir = Path(__file__).parent / "static"
templates.env.globals["asset_v"] = static_asset_version(static_dir)
app.mount("/static", StaticFiles(directory=str(static_dir)), name="static")


def _public_station(settings: RadioSettings, tracks: int, jingles: int) -> dict[str, Any]:
    return {
        "station_name": settings.station_name,
        "station_description": settings.station_description,
        "tracks": tracks,
        "jingles": jingles,
        "jingle_every": settings.jingle_every,
        "icecast_mount": settings.icecast_mount,
        "icecast_port": settings.icecast_port,
        "public_stream_url": settings.public_stream_url or None,
        "live_input": {
            "port": settings.harbor_port,
            "mount": settings.live_mount,
            "user": settings.live_user,
            "password_configured": bool(settings.live_password),
        },
        "feature_flags": all_flags(),
    }


def _fetch_icecast_status(settings: RadioSettings) -> dict[str, Any] | None:
    """Read mount status from Icecast; None when Icecast is unreachable."""
    target = normalize_mount(settings.icecast_mount)
    url = f"http://{settings.icecast_host}:{settings.icecast_port}/status-json.xsl"
    try:
        response = httpx.get(url, timeout=1.5)
        response.raise_for_status()
        payload = response.json()
    except (httpx.HTTPError, ValueError):
        return None
    icestats = payload.get("icestats") if isinstance(payload, dict) else None
    if not isinstance(icestats, dict):
        return None
    sources = icestats.get("source")
    if isinstance(sources, dict):
        sources = [sources]
    if not isinstance(sources, list):
        return None
    for source in sources:
        if not isinstance(source, dict):
            continue
        mount = str(source.get("mount") or "").strip().rstrip("/")
        listenurl = str(source.get("listenurl") or "").strip().rstrip("/")
        if mount == target or listenurl.endswith(target):
            try:
                listeners = int(source.get("listeners") or 0)
            except (TypeError, ValueError):
                listeners = 0
            return {
                "online": True,
                "listeners": listeners,
                "title": source.get("title") or None,
                "artist": source.get("artist") or None,
                "server_name": source.get("server_name") or None,
            }
    return {
        "online": False,
        "listeners": 0,
        "title": None,
        "artist": None,
        "server_name": None,
    }


@app.get("/health/live")
def health_live() -> dict[str, str]:
    return {"status": "ok"}


@app.get("/health/ready")
def health_ready() -> JSONResponse:
    config_loaded, _config_error = config_status()
    if not config_loaded:
        return JSONResponse(
            {"status": "degraded", "error": "feature config unavailable", "config_loaded": False},
            status_code=503,
        )
    if not is_enabled("radio.enabled"):
        return JSONResponse(
            {"status": "disabled", "feature": "radio.enabled"},
            status_code=503,
        )
    settings = load_settings()
    live_ok = not is_enabled("radio.live_dj") or _live_password_configured(settings)
    tracks, raw_jingles = _inventory(settings)
    jingles = raw_jingles if is_enabled("radio.jingles") else []
    library_states = {str(root): root.is_dir() for root in settings.library_dirs}
    playlist_ok = settings.playlist_path.is_file()
    script_ok = settings.script_path.is_file()
    healthy = (
        any(library_states.values())
        and bool(tracks)
        and playlist_ok
        and script_ok
        and live_ok
    )
    body: dict[str, Any] = {
        "status": "ok" if healthy else "degraded",
        "library_dirs": library_states,
        "tracks": len(tracks),
        "jingles": len(jingles),
        "playlist_written": playlist_ok,
        "liquidsoap_script_written": script_ok,
        "jingle_every": settings.jingle_every,
        "live_password_configured": live_ok,
    }
    if not healthy:
        body["hint"] = (
            "Ensure the mapped library folders have audio/video files, the NFS/SMB mount "
            "is reachable, the radio service wrote its generated playlist/script under "
            "RADIO_DATA_DIR, and RADIO_LIVE_PASSWORD is a real secret (not the placeholder)."
        )
    return JSONResponse(body, status_code=200 if healthy else 503)


@app.get("/api/features")
def api_features() -> dict[str, Any]:
    return describe_features()


@app.get("/api/now-playing")
def api_now_playing() -> dict[str, Any]:
    _require_radio_enabled()
    settings = load_settings()
    status = _fetch_icecast_status(settings)
    if status is None:
        status = {
            "online": False,
            "reachable": False,
            "listeners": 0,
            "title": None,
            "artist": None,
            "server_name": None,
        }
    else:
        status["reachable"] = True
    return {
        "station_name": settings.station_name,
        "icecast_mount": settings.icecast_mount,
        "public_stream_url": settings.public_stream_url or None,
        "feature_flags": all_flags(),
        **status,
    }


@app.get("/", response_class=HTMLResponse)
def index(request: Request) -> HTMLResponse:
    _require_radio_enabled()
    settings = load_settings()
    error: str | None = None
    tracks: list[Path] = []
    jingles: list[Path] = []
    items: list[PlayItem] = []
    try:
        tracks, raw_jingles, items = _collect(
            settings, track_count=min(settings.track_count, 12)
        )
        jingles = raw_jingles
    except OSError as exc:
        error = str(exc)
    live_dj_enabled = is_enabled("radio.live_dj")
    client_config = {
        "stationName": settings.station_name,
        "streamUrl": settings.public_stream_url,
        "icecastPort": settings.public_icecast_port,
        "icecastMount": normalize_mount(settings.icecast_mount),
        "nowPlayingUrl": "/api/now-playing",
    }
    return templates.TemplateResponse(
        request,
        "index.html",
        {
            "station_name": settings.station_name,
            "station_description": settings.station_description,
            "tracks": len(tracks),
            "jingles": len(jingles),
            "items": items,
            "jingle_every": settings.jingle_every,
            "icecast_mount": settings.icecast_mount,
            "icecast_port": settings.icecast_port,
            "stream_url": settings.public_stream_url,
            "live_dj_enabled": live_dj_enabled,
            "live_port": settings.harbor_port,
            "live_mount": settings.live_mount,
            "live_user": settings.live_user,
            "feature_flags": all_flags(),
            "client_config": client_config,
            "error": error,
        },
    )


@app.get("/broadcast", response_class=HTMLResponse)
def broadcast_page(request: Request) -> HTMLResponse:
    _require_radio_enabled()
    _require_live_dj_enabled()
    settings = load_settings()
    return templates.TemplateResponse(
        request,
        "broadcast.html",
        {
            "station_name": settings.station_name,
            "stream_url": settings.public_stream_url,
        },
    )


@app.websocket("/broadcast/ws")
async def broadcast_ws(websocket: WebSocket) -> None:
    await websocket.accept()
    if not is_enabled("radio.enabled"):
        await _websocket_error(websocket, "Feature disabled: radio.enabled")
        return
    if not is_enabled("radio.live_dj"):
        await _websocket_error(websocket, "Feature disabled: radio.live_dj")
        return
    client_key = _broadcast_client_key(websocket)
    if _broadcast_limiter.blocked(client_key):
        await _websocket_error(websocket, "Too many failed attempts. Try again shortly.")
        return
    try:
        raw = await asyncio.wait_for(websocket.receive_text(), timeout=10)
    except (asyncio.TimeoutError, WebSocketDisconnect):
        await _websocket_error(websocket, "Broadcast start timed out.")
        return
    try:
        hello = json.loads(raw)
    except (TypeError, ValueError):
        await _websocket_error(websocket, "Invalid broadcast start message.")
        return
    if not isinstance(hello, dict) or hello.get("type") != "start":
        await _websocket_error(websocket, "Invalid broadcast start message.")
        return
    settings = load_settings()
    if not _live_password_configured(settings):
        await _websocket_error(websocket, "Live broadcast password is not configured.")
        return
    password = hello.get("password")
    if (
        not isinstance(password, str)
        or not hmac.compare_digest(password.encode("utf-8"), settings.live_password.encode("utf-8"))
    ):
        _broadcast_limiter.fail(client_key)
        await _websocket_error(websocket, "Invalid live access password.")
        return
    _broadcast_limiter.reset(client_key)
    mime_type = str(hello.get("mimeType") or "")
    command = build_ffmpeg_command(
        mime_type=mime_type,
        live_host=settings.live_host,
        live_port=settings.harbor_port,
        live_mount=settings.live_mount,
        live_user=settings.live_user,
        live_password=settings.live_password,
    )
    if command is None:
        await _websocket_error(websocket, "Unsupported microphone audio format.")
        return
    await relay_audio(websocket, command, live_password=settings.live_password)


@app.get("/api/station")
def api_station() -> dict[str, Any]:
    _require_radio_enabled()
    settings = load_settings()
    tracks, raw_jingles = _inventory(settings)
    jingles = raw_jingles if is_enabled("radio.jingles") else []
    return _public_station(settings, len(tracks), len(jingles))


@app.get("/api/playout")
def api_playout(
    track_count: int | None = Query(default=None, ge=1, le=500),
    seed: int = Query(default=0),
) -> dict[str, Any]:
    _require_radio_enabled()
    settings = load_settings()
    tracks, jingles, items = _collect(settings, track_count=track_count, seed=seed)
    return {
        **_public_station(settings, len(tracks), len(jingles)),
        "seed": seed,
        "items": [item.to_dict() for item in items],
    }


@app.post("/api/refresh")
def api_refresh(request: Request, seed: int = Query(default=0)) -> dict[str, Any]:
    _require_radio_enabled()
    settings = load_settings()
    _require_control_token(settings, request.headers.get("X-Radio-Control-Token"))
    return regenerate(settings, seed=seed)


@app.get("/playlist.m3u")
def playlist_m3u() -> PlainTextResponse:
    _require_radio_enabled()
    settings = load_settings()
    if not settings.playlist_path.is_file():
        regenerate(settings)
    return PlainTextResponse(
        settings.playlist_path.read_text(encoding="utf-8"),
        media_type="audio/x-mpegurl",
    )


def main() -> None:
    import uvicorn

    settings = load_settings()
    uvicorn.run("radio_app.main:app", host="0.0.0.0", port=settings.port, log_level=LOG_LEVEL.lower())


if __name__ == "__main__":
    main()
