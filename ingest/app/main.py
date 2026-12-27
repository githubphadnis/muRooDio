"""muRooDio ingest service — gated YouTube channel download + loudnorm + scrub."""

from __future__ import annotations

import json
import logging
import os
import re
import signal
import subprocess
import threading
import uuid
from contextlib import asynccontextmanager
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, AsyncIterator
from urllib.parse import unquote, urlparse

from fastapi import FastAPI, Form, HTTPException, Request
from fastapi.responses import HTMLResponse, JSONResponse, RedirectResponse
from fastapi.staticfiles import StaticFiles
from fastapi.templating import Jinja2Templates

from common.assets import static_asset_version
from common.feature_flags import config_status, describe_features, is_enabled

LOG_LEVEL = os.getenv("LOG_LEVEL", "INFO").upper()
logging.basicConfig(
    level=getattr(logging, LOG_LEVEL, logging.INFO),
    format="%(asctime)s %(levelname)s %(name)s %(message)s",
)
log = logging.getLogger("muroodio.ingest")

PORT = int(os.getenv("INGEST_PORT", "8090"))
MUSIC_DIR = Path(os.getenv("INGEST_MUSIC_DIR", "/music/youtube"))
JOBS_DIR = Path(os.getenv("INGEST_JOBS_DIR", "/data/jobs"))
MAX_JOBS = int(os.getenv("INGEST_MAX_JOBS", "1"))
STATION_NAME = os.getenv("RADIO_STATION_NAME", "Radio Station")

# Sanitize for filesystem — NOT copyright removal.
_UNSAFE = re.compile(r'[<>:"/\\|?*\x00-\x1f]')
_WS = re.compile(r"\s+")
_TRAILING_CHANNEL_SECTIONS = frozenset(
    {"videos", "streams", "shorts", "playlists", "about", "featured", "live", "community", "posts"}
)
_NON_CHANNEL_ROOTS = frozenset({"watch", "playlist", "results", "feed", "embed", "shorts"})

_lock = threading.Lock()
_active = 0


@asynccontextmanager
async def lifespan(_app: FastAPI) -> AsyncIterator[None]:
    MUSIC_DIR.mkdir(parents=True, exist_ok=True)
    JOBS_DIR.mkdir(parents=True, exist_ok=True)
    log.info("ingest ready music=%s jobs=%s", MUSIC_DIR, JOBS_DIR)
    yield


app = FastAPI(title="muRooDio Ingest", version="0.1.0", lifespan=lifespan)
templates = Jinja2Templates(directory=str(Path(__file__).parent / "templates"))
static_dir = Path(__file__).parent / "static"
templates.env.globals["asset_v"] = static_asset_version(static_dir)
app.mount("/static", StaticFiles(directory=str(static_dir)), name="static")


def _utc_now() -> str:
    return datetime.now(timezone.utc).isoformat()


def scrub_filename(name: str, max_len: int = 120) -> str:
    """Sanitize a title for safe filesystem use (scrub ≠ strip copyright)."""
    cleaned = _UNSAFE.sub("", name).strip()
    cleaned = _WS.sub(" ", cleaned).strip(" .")
    if not cleaned:
        cleaned = "untitled"
    return cleaned[:max_len]


def _tool_ok(binary: str, *args: str) -> bool:
    try:
        proc = subprocess.run(
            [binary, *args],
            capture_output=True,
            text=True,
            check=False,
            timeout=5,
        )
    except (OSError, subprocess.TimeoutExpired):
        return False
    return proc.returncode == 0


def _channel_label(channel_url: str, fallback: str) -> str:
    parsed = urlparse(channel_url)
    parts = [part for part in parsed.path.split("/") if part]
    if parts and parts[-1].lower() in _TRAILING_CHANNEL_SECTIONS:
        parts.pop()
    label = unquote(parts[-1]) if parts else ""
    if not label or (parts and parts[0].lower() in _NON_CHANNEL_ROOTS):
        label = fallback
    return scrub_filename(label)


def _terminate_process_group(proc: subprocess.Popen[str]) -> None:
    if os.name == "posix":
        try:
            os.killpg(proc.pid, signal.SIGKILL)
            return
        except (ProcessLookupError, OSError):
            pass
    proc.kill()


def _read_job_safe(job_id: str, fallback: dict[str, Any] | None = None) -> dict[str, Any]:
    try:
        job = _read_job(job_id)
    except (OSError, json.JSONDecodeError):
        job = None
    return job or fallback or {"id": job_id}


def _job_path(job_id: str) -> Path:
    return JOBS_DIR / f"{job_id}.json"


def _write_job(job: dict[str, Any]) -> None:
    JOBS_DIR.mkdir(parents=True, exist_ok=True)
    path = _job_path(job["id"])
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(job, indent=2), encoding="utf-8")
    tmp.replace(path)


def _read_job(job_id: str) -> dict[str, Any] | None:
    path = _job_path(job_id)
    if not path.is_file():
        return None
    return json.loads(path.read_text(encoding="utf-8"))


def list_jobs(limit: int = 50) -> list[dict[str, Any]]:
    JOBS_DIR.mkdir(parents=True, exist_ok=True)
    jobs: list[dict[str, Any]] = []
    for path in sorted(JOBS_DIR.glob("*.json"), key=lambda p: p.stat().st_mtime, reverse=True):
        try:
            jobs.append(json.loads(path.read_text(encoding="utf-8")))
        except (json.JSONDecodeError, OSError) as exc:
            log.warning("skip corrupt job file %s: %s", path, exc)
        if len(jobs) >= limit:
            break
    return jobs


def _normalize_channel_input(raw: str) -> str:
    value = raw.strip()
    if not value:
        raise ValueError("Channel URL or ID is required")
    # Accept full URLs or bare channel IDs / handles
    if value.startswith("http://") or value.startswith("https://"):
        return value
    if value.startswith("@"):
        return f"https://www.youtube.com/{value}"
    if value.startswith("UC") and len(value) >= 20:
        return f"https://www.youtube.com/channel/{value}"
    return f"https://www.youtube.com/{value}"


def _run_ingest(job_id: str, channel_url: str) -> None:
    global _active
    job: dict[str, Any] | None = None
    try:
        job = _read_job(job_id)
        if job is None:
            log.error("job %s missing at start", job_id)
            return
        job["status"] = "running"
        job["updated_at"] = _utc_now()
        _write_job(job)

        out_root = MUSIC_DIR / scrub_filename(job.get("channel_label") or job_id)
        out_root.mkdir(parents=True, exist_ok=True)
        archive = out_root / "archive.txt"

        # yt-dlp: audio extract → then loudnorm via ffmpeg postprocessor where possible
        cmd = [
            "yt-dlp",
            "--ignore-errors",
            "--no-overwrites",
            "--download-archive",
            str(archive),
            "-x",
            "--audio-format",
            "mp3",
            "--audio-quality",
            "0",
            "--postprocessor-args",
            "ffmpeg:-af loudnorm=I=-16:TP=-1.5:LRA=11",
            "-o",
            str(out_root / "%(uploader)s - %(title)s [%(id)s].%(ext)s"),
            "--restrict-filenames",
            channel_url,
        ]

        log.info("job %s starting: %s", job_id, channel_url)
        popen_kwargs: dict[str, Any] = {}
        if os.name == "posix":
            popen_kwargs["start_new_session"] = True
        proc = subprocess.Popen(
            cmd,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            **popen_kwargs,
        )
        try:
            stdout, stderr = proc.communicate(
                timeout=int(os.getenv("INGEST_TIMEOUT_SEC", "21600"))
            )
        except subprocess.TimeoutExpired:
            _terminate_process_group(proc)
            proc.communicate()
            raise

        job = _read_job_safe(job_id, job)
        job["returncode"] = proc.returncode
        job["stdout_tail"] = (stdout or "")[-4000:]
        job["stderr_tail"] = (stderr or "")[-4000:]
        job["output_dir"] = str(out_root)
        job["status"] = "completed" if proc.returncode == 0 else "failed"
        job["updated_at"] = _utc_now()
        _write_job(job)
        log.info("job %s finished status=%s code=%s", job_id, job["status"], proc.returncode)
    except subprocess.TimeoutExpired:
        job = _read_job_safe(job_id, job)
        job["status"] = "failed"
        job["error"] = "timeout"
        job["updated_at"] = _utc_now()
        try:
            _write_job(job)
        except OSError:
            log.exception("job %s could not persist timeout state", job_id)
        log.error("job %s timed out", job_id)
    except Exception as exc:  # noqa: BLE001 — surface into job record
        job = _read_job_safe(job_id, job)
        job["status"] = "failed"
        job["error"] = str(exc)
        job["updated_at"] = _utc_now()
        try:
            _write_job(job)
        except OSError:
            log.exception("job %s could not persist failure state", job_id)
        log.exception("job %s crashed", job_id)
    finally:
        with _lock:
            _active = max(0, _active - 1)


@app.get("/health/live")
def health_live() -> dict[str, str]:
    return {"status": "ok"}


def _require_ingest_enabled() -> None:
    if not is_enabled("ingest.enabled"):
        raise HTTPException(status_code=404, detail="Feature disabled: ingest.enabled")


@app.get("/api/features")
def api_features() -> dict[str, Any]:
    return describe_features()


@app.get("/health/ready")
def health_ready() -> JSONResponse:
    config_loaded, _config_error = config_status()
    if not config_loaded:
        return JSONResponse(
            {"status": "degraded", "error": "feature config unavailable", "config_loaded": False},
            status_code=503,
        )
    if not is_enabled("ingest.enabled"):
        return JSONResponse(
            {"status": "disabled", "feature": "ingest.enabled"},
            status_code=503,
        )
    yt = _tool_ok("yt-dlp", "--version")
    ff = _tool_ok("ffmpeg", "-version")
    body = {"status": "ok" if yt and ff else "degraded", "yt_dlp": yt, "ffmpeg": ff}
    code = 200 if yt and ff else 503
    if not yt or not ff:
        body["hint"] = "Rebuild ingest image; yt-dlp and ffmpeg must run successfully"
    return JSONResponse(body, status_code=code)


def _index_context(request: Request, error: str | None = None) -> dict[str, Any]:
    return {
        "request": request,
        "jobs": list_jobs(),
        "error": error,
        "station_name": STATION_NAME,
    }


@app.get("/", response_class=HTMLResponse)
def index(request: Request) -> HTMLResponse:
    _require_ingest_enabled()
    return templates.TemplateResponse("index.html", _index_context(request))


@app.get("/api/jobs")
def api_jobs() -> dict[str, Any]:
    _require_ingest_enabled()
    return {"jobs": list_jobs()}


@app.get("/api/jobs/{job_id}")
def api_job(job_id: str) -> dict[str, Any]:
    _require_ingest_enabled()
    job = _read_job(job_id)
    if job is None:
        raise HTTPException(status_code=404, detail="job not found")
    return job


@app.post("/api/ingest")
def api_ingest(
    channel: str = Form(...),
    ownership_confirmed: str | None = Form(None),
) -> dict[str, Any]:
    """Start an ingest job. ownership_confirmed must be truthy — enforced server-side."""
    _require_ingest_enabled()
    confirmed = (ownership_confirmed or "").lower() in {"1", "true", "on", "yes"}
    if not confirmed:
        raise HTTPException(
            status_code=400,
            detail=(
                "Ownership / personal-use confirmation is required. "
                "Only download content you own or are legally allowed to use."
            ),
        )

    try:
        channel_url = _normalize_channel_input(channel)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc

    with _lock:
        global _active
        if _active >= MAX_JOBS:
            raise HTTPException(status_code=429, detail="Too many active ingest jobs")
        _active += 1

    try:
        job_id = uuid.uuid4().hex[:12]
        job: dict[str, Any] = {
            "id": job_id,
            "channel_input": channel.strip(),
            "channel_url": channel_url,
            "channel_label": _channel_label(channel_url, job_id),
            "ownership_confirmed": True,
            "status": "queued",
            "created_at": _utc_now(),
            "updated_at": _utc_now(),
        }
        _write_job(job)
        thread = threading.Thread(target=_run_ingest, args=(job_id, channel_url), daemon=True)
        thread.start()
    except Exception:
        with _lock:
            _active = max(0, _active - 1)
        raise
    return {"job": job}


@app.post("/ingest", response_class=HTMLResponse)
def form_ingest(
    request: Request,
    channel: str = Form(...),
    ownership_confirmed: str | None = Form(None),
) -> HTMLResponse:
    _require_ingest_enabled()
    confirmed = (ownership_confirmed or "").lower() in {"1", "true", "on", "yes"}
    if not confirmed:
        return templates.TemplateResponse(
            "index.html",
            _index_context(
                request,
                "You must confirm ownership or personal legal use before download. "
                "This tool will not start ingest without that checkbox.",
            ),
            status_code=400,
        )
    try:
        api_ingest(channel=channel, ownership_confirmed=ownership_confirmed)
    except HTTPException as exc:
        return templates.TemplateResponse(
            "index.html",
            _index_context(request, exc.detail),
            status_code=exc.status_code,
        )
    return RedirectResponse(url="/", status_code=303)


def main() -> None:
    import uvicorn

    uvicorn.run("app.main:app", host="0.0.0.0", port=PORT, log_level=LOG_LEVEL.lower())


if __name__ == "__main__":
    main()
