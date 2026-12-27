"""Minimal web-broadcaster relay: browser MediaRecorder -> ffmpeg -> Harbor."""

from __future__ import annotations

import asyncio
import logging
from collections import deque
from urllib.parse import quote

from starlette.websockets import WebSocketDisconnect

log = logging.getLogger("muroodio.radio.broadcast")

_MIME_FORMATS = {
    "audio/webm": "webm",
    "audio/ogg": "ogg",
    "audio/mp4": "mp4",
}


def input_format_for(mime_type: str) -> str | None:
    """Map a browser MediaRecorder MIME type to an ffmpeg input format."""
    normalized = (mime_type or "").split(";", 1)[0].strip().lower()
    return _MIME_FORMATS.get(normalized)


def build_ffmpeg_command(
    *,
    mime_type: str,
    live_host: str,
    live_port: int,
    live_mount: str,
    live_user: str,
    live_password: str,
) -> list[str] | None:
    """Build the ffmpeg command that transcodes browser audio to Harbor MP3."""
    input_format = input_format_for(mime_type)
    if input_format is None:
        return None
    mount = "/" + live_mount.strip().lstrip("/")
    url = (
        f"icecast://{quote(live_user, safe='')}:{quote(live_password, safe='')}"
        f"@{live_host}:{int(live_port)}{mount}"
    )
    return [
        "ffmpeg",
        "-hide_banner",
        "-loglevel",
        "error",
        "-f",
        input_format,
        "-i",
        "pipe:0",
        "-vn",
        "-c:a",
        "libmp3lame",
        "-b:a",
        "128k",
        "-ar",
        "44100",
        "-ac",
        "2",
        "-content_type",
        "audio/mpeg",
        "-f",
        "mp3",
        url,
    ]


def _redact(text: str, password: str) -> str:
    if not password:
        return text
    return text.replace(password, "***").replace(quote(password, safe=""), "***")


async def _drain_stderr(stream: asyncio.StreamReader | None, lines: deque[str]) -> None:
    if stream is None:
        return
    while True:
        line = await stream.readline()
        if not line:
            return
        text = line.decode("utf-8", "replace").strip()
        if text:
            lines.append(text)


async def _close_encoder(proc: asyncio.subprocess.Process) -> None:
    if proc.stdin is not None:
        try:
            proc.stdin.close()
            await proc.stdin.wait_closed()
        except (BrokenPipeError, ConnectionResetError, OSError):
            pass
    try:
        await asyncio.wait_for(proc.wait(), timeout=3)
    except asyncio.TimeoutError:
        proc.terminate()
        try:
            await asyncio.wait_for(proc.wait(), timeout=2)
        except asyncio.TimeoutError:
            proc.kill()
            await proc.wait()


async def relay_audio(
    websocket: object, command: list[str], *, live_password: str
) -> None:
    """Pipe WebSocket audio chunks into ffmpeg for the lifetime of the connection."""
    # shortcut: password is passed to ffmpeg's Icecast URL (visible to container root
    # via process args); move auth into a Python socket relay if hosts become multi-tenant.
    proc = await asyncio.create_subprocess_exec(
        *command,
        stdin=asyncio.subprocess.PIPE,
        stdout=asyncio.subprocess.DEVNULL,
        stderr=asyncio.subprocess.PIPE,
    )
    stderr_lines: deque[str] = deque(maxlen=20)
    stderr_task = asyncio.create_task(_drain_stderr(proc.stderr, stderr_lines))
    log.info("web broadcast started")
    failed = False
    try:
        await websocket.send_json({"type": "ready"})
        while True:
            message = await websocket.receive()
            if message.get("type") == "websocket.disconnect":
                break
            data = message.get("bytes")
            if data:
                if proc.stdin is None:
                    raise BrokenPipeError("encoder stdin unavailable")
                proc.stdin.write(data)
                await proc.stdin.drain()
            elif message.get("text"):
                break
    except (WebSocketDisconnect, BrokenPipeError, ConnectionResetError, OSError):
        failed = True
    finally:
        await _close_encoder(proc)
        await stderr_task
        status = proc.returncode
        if failed or status not in (0, None):
            detail = _redact(" | ".join(stderr_lines), live_password)
            log.warning(
                "web broadcast ended: status=%s detail=%s", status, detail or "no encoder output"
            )
        else:
            log.info("web broadcast ended: status=%s", status)
    if failed:
        try:
            await websocket.send_json(
                {"type": "error", "message": "Broadcast encoder stopped — please try again."}
            )
        except Exception:
            pass
