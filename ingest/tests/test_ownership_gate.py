"""Tests for ingest ownership gate and filename scrub."""

from __future__ import annotations

import json
import re
import subprocess
import sys
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

import app.main as ingest_main  # noqa: E402
from app.main import app, scrub_filename, _channel_label  # noqa: E402


client = TestClient(app)


def test_scrub_removes_path_separators() -> None:
    assert "/" not in scrub_filename('a/b\\c:d*e?f"g<h>i|j')
    assert scrub_filename("   ") == "untitled"


def test_health_live() -> None:
    res = client.get("/health/live")
    assert res.status_code == 200
    assert res.json()["status"] == "ok"


def test_ingest_page_ui_shell_and_static_icons(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(ingest_main, "JOBS_DIR", tmp_path / "jobs")
    res = client.get("/")
    assert res.status_code == 200
    text = res.text
    assert text.count("<h1") == 1
    asset_v = ingest_main.templates.env.globals["asset_v"]
    assert asset_v and re.fullmatch(r"[0-9a-f]+", asset_v)
    assert f'href="/static/favicon.svg?v={asset_v}"' in text
    assert f'href="/static/apple-touch-icon.png?v={asset_v}"' in text
    assert f'href="/static/style.css?v={asset_v}"' in text
    assert 'id="diya-mark"' in text
    assert 'method="post" action="/ingest"' in text
    assert 'name="ownership_confirmed"' in text
    assert "required" in text
    assert not re.search(r'<(?:link|script|img)[^>]+(?:href|src)="https?://', text)
    assert "fonts.googleapis" not in text
    assert "<img" not in text

    css = client.get("/static/style.css")
    assert css.status_code == 200
    assert css.headers["content-type"].startswith("text/css")
    assert "@import" not in css.text
    assert "url(http" not in css.text
    assert "prefers-color-scheme: dark" in css.text
    assert "prefers-reduced-motion: reduce" in css.text

    favicon = client.get("/static/favicon.svg")
    assert favicon.status_code == 200
    assert favicon.headers["content-type"].startswith("image/svg+xml")
    touch = client.get("/static/apple-touch-icon.png")
    assert touch.status_code == 200
    assert touch.headers["content-type"].startswith("image/png")
    assert touch.content[:8] == b"\x89PNG\r\n\x1a\n"


def test_ingest_branding_uses_station_name(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(ingest_main, "JOBS_DIR", tmp_path / "jobs")
    monkeypatch.setattr(ingest_main, "STATION_NAME", "Test Radio")
    res = client.get("/")
    assert res.status_code == 200
    text = res.text
    assert "<title>Test Radio — Ingest</title>" in text
    assert 'aria-label="Test Radio ingest home"' in text
    assert '<span class="brand-name">Test Radio</span>' in text
    assert "Test Radio Ingest" in text
    assert "muRooDio" not in text

    rejected = client.post(
        "/ingest", data={"channel": "https://www.youtube.com/@example"}
    )
    assert rejected.status_code == 400
    assert "This tool will not start ingest without that checkbox." in rejected.text
    assert "muRooDio" not in rejected.text


def test_ingest_rejects_without_ownership() -> None:
    res = client.post(
        "/api/ingest",
        data={"channel": "https://www.youtube.com/@example"},
    )
    assert res.status_code == 400
    assert "Ownership" in res.json()["detail"]


def test_ingest_rejects_unchecked_form_value() -> None:
    res = client.post(
        "/api/ingest",
        data={"channel": "https://www.youtube.com/@example", "ownership_confirmed": "false"},
    )
    assert res.status_code == 400


def test_ingest_enabled_flag_off_gates_ui_api_and_ready(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    config = tmp_path / "features.json"
    config.write_text(
        json.dumps({"schema_version": 1, "flags": {"ingest.enabled": {"default": False, "rules": []}}}),
        encoding="utf-8",
    )
    monkeypatch.setenv("MUROODIO_FEATURES_FILE", str(config))
    assert client.get("/").status_code == 404
    assert client.get("/api/jobs").status_code == 404
    assert (
        client.post(
            "/api/ingest",
            data={"channel": "https://www.youtube.com/@example", "ownership_confirmed": "true"},
        ).status_code
        == 404
    )
    ready = client.get("/health/ready")
    assert ready.status_code == 503
    assert ready.json() == {"status": "disabled", "feature": "ingest.enabled"}
    assert client.get("/health/live").status_code == 200
    features = client.get("/api/features")
    assert features.status_code == 200
    assert features.json()["flags"]["ingest.enabled"] is False


def test_missing_feature_config_fails_closed(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    monkeypatch.setenv("MUROODIO_FEATURES_FILE", str(tmp_path / "missing.json"))
    ready = client.get("/health/ready")
    assert ready.status_code == 503
    assert ready.json() == {
        "status": "degraded",
        "error": "feature config unavailable",
        "config_loaded": False,
    }
    features = client.get("/api/features").json()
    assert features["config_loaded"] is False
    assert all(value is False for value in features["flags"].values())


def test_channel_label_ignores_trailing_channel_tabs() -> None:
    assert _channel_label("https://www.youtube.com/@ChannelA/videos", "fallback") == "@ChannelA"
    assert (
        _channel_label("https://www.youtube.com/channel/UC12345678901234567890/streams", "fallback")
        == "UC12345678901234567890"
    )
    assert _channel_label("https://www.youtube.com/watch?v=abc", "fallback") == "fallback"


def test_health_ready_runs_tool_versions(monkeypatch: pytest.MonkeyPatch) -> None:
    calls: list[list[str]] = []

    class Result:
        returncode = 0

    def fake_run(cmd, **_kwargs):
        calls.append(list(cmd))
        return Result()

    monkeypatch.setattr(ingest_main.subprocess, "run", fake_run)
    res = client.get("/health/ready")
    assert res.status_code == 200
    assert res.json()["status"] == "ok"
    assert calls == [["yt-dlp", "--version"], ["ffmpeg", "-version"]]
    assert ingest_main._tool_ok("yt-dlp", "--version") is True


def test_health_ready_reports_broken_tool(monkeypatch: pytest.MonkeyPatch) -> None:
    class Result:
        returncode = 1

    monkeypatch.setattr(ingest_main.subprocess, "run", lambda *_a, **_k: Result())
    res = client.get("/health/ready")
    assert res.status_code == 503
    assert res.json()["yt_dlp"] is False
    assert res.json()["ffmpeg"] is False


def test_run_ingest_timeout_kills_encoder_and_releases_active(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    jobs = tmp_path / "jobs"
    monkeypatch.setattr(ingest_main, "JOBS_DIR", jobs)
    monkeypatch.setattr(ingest_main, "MUSIC_DIR", tmp_path / "music")
    monkeypatch.setattr(ingest_main, "_active", 1)
    ingest_main._write_job({"id": "job1", "channel_label": "chan", "status": "queued"})
    killed: list[object] = []

    class FakeProc:
        returncode = -9

        def communicate(self, timeout=None):
            if timeout is not None:
                raise subprocess.TimeoutExpired(cmd=["yt-dlp"], timeout=timeout)
            return "", ""

    monkeypatch.setattr(ingest_main.subprocess, "Popen", lambda *_a, **_k: FakeProc())
    monkeypatch.setattr(ingest_main, "_terminate_process_group", lambda proc: killed.append(proc))
    ingest_main._run_ingest("job1", "https://www.youtube.com/@chan/videos")
    assert len(killed) == 1
    assert ingest_main._active == 0
    job = ingest_main._read_job("job1")
    assert job is not None
    assert job["status"] == "failed"
    assert job["error"] == "timeout"


def test_run_ingest_missing_job_releases_active(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    monkeypatch.setattr(ingest_main, "JOBS_DIR", tmp_path / "jobs")
    monkeypatch.setattr(ingest_main, "_active", 1)
    ingest_main._run_ingest("missing", "https://www.youtube.com/@chan")
    assert ingest_main._active == 0


def test_api_ingest_setup_failure_releases_active(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    monkeypatch.setattr(ingest_main, "JOBS_DIR", tmp_path / "jobs")
    monkeypatch.setattr(ingest_main, "MAX_JOBS", 1)
    monkeypatch.setattr(ingest_main, "_active", 0)

    def fail_write(_job):
        raise OSError("disk full")

    monkeypatch.setattr(ingest_main, "_write_job", fail_write)
    with pytest.raises(OSError):
        ingest_main.api_ingest(
            channel="https://www.youtube.com/@chan", ownership_confirmed="true"
        )
    assert ingest_main._active == 0
