"""Tests for the browser live-broadcast relay."""

from __future__ import annotations

import asyncio
import json
import logging
import re
import sys
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

import radio_app.broadcast as broadcast  # noqa: E402
import radio_app.main as radio_main  # noqa: E402
from radio_app.main import app  # noqa: E402

LIVE_SECRET = "secret-live-password"


@pytest.fixture
def env(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> dict[str, Path]:
    data_dir = tmp_path / "data" / "radio"
    values = {
        "RADIO_DATA_DIR": str(data_dir),
        "RADIO_PLAYLIST_PATH": str(data_dir / "playlist.m3u"),
        "RADIO_LIQUIDSOAP_SCRIPT": str(data_dir / "liquidsoap.liq"),
        "RADIO_LIVE_PORT": "8005",
        "RADIO_LIVE_HOST": "liquidsoap",
        "RADIO_LIVE_MOUNT": "live",
        "RADIO_LIVE_USER": "source",
        "RADIO_LIVE_PASSWORD": LIVE_SECRET,
        "RADIO_PUBLIC_STREAM_URL": "https://stream.example.test/radio",
        "RADIO_STATION_NAME": "Test Radio",
    }
    for key, value in values.items():
        monkeypatch.setenv(key, value)
    return {"data_dir": data_dir}


@pytest.fixture
def client(env: dict[str, Path]):
    with TestClient(app) as test_client:
        yield test_client


@pytest.fixture(autouse=True)
def _reset_broadcast_limiter():
    radio_main._broadcast_limiter.clear()
    yield
    radio_main._broadcast_limiter.clear()


def _feature_config(tmp_path: Path, flags: dict) -> Path:
    path = tmp_path / "features.json"
    path.write_text(json.dumps({"schema_version": 1, "flags": flags}), encoding="utf-8")
    return path


def test_input_format_and_ffmpeg_command_encodes_password() -> None:
    assert broadcast.input_format_for("audio/webm;codecs=opus") == "webm"
    assert broadcast.input_format_for("audio/ogg; codecs=opus") == "ogg"
    assert broadcast.input_format_for("audio/mp4") == "mp4"
    assert broadcast.input_format_for("audio/mpeg") is None

    command = broadcast.build_ffmpeg_command(
        mime_type="audio/webm;codecs=opus",
        live_host="liquidsoap",
        live_port=8005,
        live_mount="//live",
        live_user="source",
        live_password="p@ss:w/rd#%",
    )
    assert command is not None
    assert command[:8] == [
        "ffmpeg",
        "-hide_banner",
        "-loglevel",
        "error",
        "-f",
        "webm",
        "-i",
        "pipe:0",
    ]
    assert "libmp3lame" in command
    assert "128k" in command
    assert "-content_type" in command
    assert "audio/mpeg" in command
    assert command[-3:] == ["-f", "mp3", "icecast://source:p%40ss%3Aw%2Frd%23%25@liquidsoap:8005/live"]
    assert (
        broadcast.build_ffmpeg_command(
            mime_type="audio/unknown",
            live_host="liquidsoap",
            live_port=8005,
            live_mount="live",
            live_user="source",
            live_password="x",
        )
        is None
    )


def test_broadcast_page_and_link_do_not_expose_secret(client: TestClient) -> None:
    page = client.get("/broadcast")
    assert page.status_code == 200
    assert "Go live on Test Radio" in page.text
    assert 'aria-label="Test Radio home"' in page.text
    assert '<span class="brand-name">Test Radio</span>' in page.text
    assert "muRooDio" not in page.text
    assert 'id="broadcast-form"' in page.text
    assert "/static/broadcast.js" in page.text
    assert LIVE_SECRET not in page.text
    home = client.get("/")
    assert 'href="/broadcast"' not in home.text
    assert "muRooDio" not in home.text

    js = client.get("/static/broadcast.js")
    assert js.status_code == 200
    assert "MediaRecorder" in js.text
    assert "getUserMedia" in js.text
    assert LIVE_SECRET not in js.text


def test_broadcast_page_ids_icons_and_lamp(client: TestClient) -> None:
    page = client.get("/broadcast")
    assert page.status_code == 200
    text = page.text
    for required in (
        'id="broadcast-main"',
        'id="broadcast-heading"',
        'id="broadcast-form"',
        'id="live-password"',
        'id="start-broadcast"',
        'id="stop-broadcast"',
        'id="broadcast-status"',
        'id="broadcast-state-text"',
        'id="broadcast-state-pill"',
        'id="broadcast-pill"',
        'id="broadcast-pill-text"',
        'id="broadcast-error"',
        'id="level-meter"',
        'id="level-fill"',
        'id="on-air-lamp"',
        'role="meter"',
        'aria-valuenow="0"',
    ):
        assert required in text, required
    assert text.count("<h1") == 1
    asset_v = radio_main.templates.env.globals["asset_v"]
    assert asset_v and f"?v={asset_v}" in text
    assert (
        f'<link rel="icon" type="image/svg+xml" href="/static/favicon.svg?v={asset_v}" />'
        in text
    )
    assert (
        f'<link rel="apple-touch-icon" href="/static/apple-touch-icon.png?v={asset_v}" />' in text
    )
    assert f'href="/static/broadcast.css?v={asset_v}"' in text
    assert f'href="/static/style.css?v={asset_v}"' in text
    assert "<img" not in text
    assert not re.search(r'<(?:link|script|img)[^>]+(?:href|src)="https?://', text)
    assert "fonts.googleapis" not in text

    lamp_css = client.get("/static/broadcast.css")
    assert lamp_css.status_code == 200
    assert lamp_css.headers["content-type"].startswith("text/css")
    assert ".lamp-stage.is-live" in lamp_css.text
    live_aura = lamp_css.text.split(".lamp-stage.is-live .lamp-aura", 1)[1].split("}", 1)[0]
    assert "animation: lamp-breathe" in live_aura
    live_flame = lamp_css.text.split(".lamp-stage.is-live .lamp-flame-group", 1)[1].split("}", 1)[0]
    assert "animation: lamp-flicker" in live_flame
    flicker = lamp_css.text.split("@keyframes lamp-flicker", 1)[1].split("@keyframes", 1)[0]
    for token in ("scale(", "rotate(", "skewX(", "drop-shadow(", "opacity:"):
        assert token in flicker, token
    checking_flame = lamp_css.text.split(".lamp-stage.is-checking .lamp-flame-group", 1)[1].split("}", 1)[0]
    assert "animation: lamp-flutter" in checking_flame
    assert "prefers-reduced-motion" in client.get("/static/style.css").text

    js = client.get("/static/broadcast.js")
    assert '"use strict"' in js.text
    assert "on-air-lamp" in js.text


def test_broadcast_gated_by_live_dj_flag(
    client: TestClient, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    config = _feature_config(tmp_path, {"radio.live_dj": {"default": False, "rules": []}})
    monkeypatch.setenv("MUROODIO_FEATURES_FILE", str(config))
    assert client.get("/broadcast").status_code == 404
    with client.websocket_connect("/broadcast/ws") as websocket:
        message = websocket.receive_json()
        assert message == {"type": "error", "message": "Feature disabled: radio.live_dj"}


def test_broadcast_ws_rejects_placeholder_password(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("RADIO_LIVE_PASSWORD", "change-me-live-password")
    with client.websocket_connect("/broadcast/ws") as websocket:
        websocket.send_json(
            {
                "type": "start",
                "password": "change-me-live-password",
                "mimeType": "audio/webm;codecs=opus",
            }
        )
        assert websocket.receive_json() == {
            "type": "error",
            "message": "Live broadcast password is not configured.",
        }


def test_broadcast_ws_rate_limits_failed_passwords(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(radio_main._broadcast_limiter, "max_attempts", 2)
    for _ in range(2):
        with client.websocket_connect("/broadcast/ws") as websocket:
            websocket.send_json(
                {"type": "start", "password": "wrong", "mimeType": "audio/webm;codecs=opus"}
            )
            assert websocket.receive_json() == {
                "type": "error",
                "message": "Invalid live access password.",
            }
    with client.websocket_connect("/broadcast/ws") as websocket:
        websocket.send_json(
            {"type": "start", "password": LIVE_SECRET, "mimeType": "audio/webm;codecs=opus"}
        )
        assert websocket.receive_json() == {
            "type": "error",
            "message": "Too many failed attempts. Try again shortly.",
        }


def test_broadcast_ws_rejects_bad_password_and_format(client: TestClient) -> None:
    with client.websocket_connect("/broadcast/ws") as websocket:
        websocket.send_json(
            {"type": "start", "password": "wrong", "mimeType": "audio/webm;codecs=opus"}
        )
        assert websocket.receive_json() == {
            "type": "error",
            "message": "Invalid live access password.",
        }

    with client.websocket_connect("/broadcast/ws") as websocket:
        websocket.send_json(
            {"type": "start", "password": LIVE_SECRET, "mimeType": "audio/unknown"}
        )
        assert websocket.receive_json() == {
            "type": "error",
            "message": "Unsupported microphone audio format.",
        }


def test_broadcast_ws_starts_relay_with_matching_password(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    calls: list[tuple[list[str], str]] = []

    async def fake_relay(websocket, command, *, live_password):
        calls.append((command, live_password))
        await websocket.send_json({"type": "ready"})

    monkeypatch.setattr(radio_main, "relay_audio", fake_relay)
    with client.websocket_connect("/broadcast/ws") as websocket:
        websocket.send_json(
            {"type": "start", "password": LIVE_SECRET, "mimeType": "audio/webm;codecs=opus"}
        )
        assert websocket.receive_json() == {"type": "ready"}

    assert len(calls) == 1
    command, used_password = calls[0]
    assert used_password == LIVE_SECRET
    assert command[-1].endswith("@liquidsoap:8005/live")
    assert command[0] == "ffmpeg"


class _FakeStdin:
    def __init__(self, fail_write: bool = False) -> None:
        self.data = bytearray()
        self.closed = False
        self.fail_write = fail_write

    def write(self, data: bytes) -> None:
        if self.fail_write:
            raise BrokenPipeError("encoder closed")
        self.data.extend(data)

    async def drain(self) -> None:
        return None

    def close(self) -> None:
        self.closed = True

    async def wait_closed(self) -> None:
        return None


class _FakeStderr:
    def __init__(self, lines: list[bytes] | None = None) -> None:
        self.lines = list(lines or [])

    async def readline(self) -> bytes:
        return self.lines.pop(0) if self.lines else b""


class _FakeProcess:
    def __init__(self, *, fail_write: bool = False, stderr_lines: list[bytes] | None = None) -> None:
        self.stdin = _FakeStdin(fail_write=fail_write)
        self.stderr = _FakeStderr(stderr_lines)
        self.returncode: int | None = None
        self.terminated = False
        self.killed = False

    async def wait(self) -> int:
        if self.returncode is None:
            self.returncode = 0
        return self.returncode

    def terminate(self) -> None:
        self.terminated = True
        self.returncode = -15

    def kill(self) -> None:
        self.killed = True
        self.returncode = -9


class _FakeWebSocket:
    def __init__(self, messages: list[dict]) -> None:
        self.messages = list(messages)
        self.sent: list[dict] = []

    async def send_json(self, payload: dict) -> None:
        self.sent.append(payload)

    async def receive(self) -> dict:
        if not self.messages:
            return {"type": "websocket.disconnect"}
        return self.messages.pop(0)


def test_relay_pipes_chunks_and_closes_encoder(monkeypatch: pytest.MonkeyPatch) -> None:
    process = _FakeProcess()
    seen: dict = {}

    async def fake_exec(*args, **kwargs):
        seen["args"] = args
        seen["kwargs"] = kwargs
        return process

    monkeypatch.setattr(broadcast.asyncio, "create_subprocess_exec", fake_exec)
    websocket = _FakeWebSocket(
        [
            {"type": "websocket.receive", "bytes": b"chunk-1"},
            {"type": "websocket.receive", "bytes": b"chunk-2"},
            {"type": "websocket.receive", "text": '{"type":"stop"}'},
        ]
    )
    command = ["ffmpeg", "-f", "webm", "-i", "pipe:0", "icecast://source:pw@liquidsoap:8005/live"]
    asyncio.run(broadcast.relay_audio(websocket, command, live_password="pw"))

    assert seen["args"] == tuple(command)
    assert bytes(process.stdin.data) == b"chunk-1chunk-2"
    assert process.stdin.closed is True
    assert process.returncode == 0
    assert websocket.sent == [{"type": "ready"}]


def test_relay_reports_encoder_failure_without_leaking_password(
    monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    process = _FakeProcess(
        fail_write=True,
        stderr_lines=[f"error opening icecast://source:{LIVE_SECRET}@liquidsoap:8005/live\n".encode()],
    )

    async def fake_exec(*_args, **_kwargs):
        return process

    monkeypatch.setattr(broadcast.asyncio, "create_subprocess_exec", fake_exec)
    websocket = _FakeWebSocket([{"type": "websocket.receive", "bytes": b"audio"}])
    with caplog.at_level(logging.WARNING, logger="muroodio.radio.broadcast"):
        asyncio.run(
            broadcast.relay_audio(
                websocket,
                ["ffmpeg", f"icecast://source:{LIVE_SECRET}@liquidsoap:8005/live"],
                live_password=LIVE_SECRET,
            )
        )

    assert websocket.sent[0] == {"type": "ready"}
    assert websocket.sent[-1]["type"] == "error"
    assert LIVE_SECRET not in caplog.text
    assert "***" in caplog.text
