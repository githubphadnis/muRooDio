"""Tests for the radio FastAPI UI/API service."""

from __future__ import annotations

import json
import os
import re
import sys
import threading
from html.parser import HTMLParser
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

import radio_app.main as radio_main  # noqa: E402
from common.assets import static_asset_version  # noqa: E402
from radio_app.main import app  # noqa: E402

LIVE_SECRET = "secret-live-password"
SOURCE_SECRET = "secret-source-password"
CONTROL_SECRET = "secret-control-token"


def _refresh(client: TestClient, *, seed: int | None = None):
    params = {"seed": seed} if seed is not None else None
    return client.post(
        "/api/refresh",
        params=params,
        headers={"X-Radio-Control-Token": CONTROL_SECRET},
    )


def _touch(path: Path, data: bytes = b"x") -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(data)
    return path


@pytest.fixture
def env(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> dict[str, Path]:
    lib = tmp_path / "music"
    jingles = lib / "jingles"
    _touch(lib / "youtube" / "track-a.mp3")
    _touch(lib / "track-b.opus")
    _touch(jingles / "ad-1.mp3")
    _touch(jingles / "id-2.mp3")
    data_dir = tmp_path / "data" / "radio"
    values = {
        "RADIO_LIBRARY_DIR": str(lib),
        "RADIO_JINGLES_DIR": str(jingles),
        "RADIO_JINGLES_PLAYLIST": str(jingles / "playlist.m3u"),
        "RADIO_JINGLE_EVERY": "2",
        "RADIO_TRACK_COUNT": "6",
        "RADIO_DATA_DIR": str(data_dir),
        "RADIO_PLAYLIST_PATH": str(data_dir / "playlist.m3u"),
        "RADIO_LIQUIDSOAP_SCRIPT": str(data_dir / "liquidsoap.liq"),
        "RADIO_LIVE_PORT": "8005",
        "RADIO_LIVE_MOUNT": "live",
        "RADIO_LIVE_USER": "source",
        "RADIO_LIVE_PASSWORD": LIVE_SECRET,
        "RADIO_ICECAST_HOST": "icecast",
        "RADIO_ICECAST_PORT": "8000",
        "RADIO_ICECAST_MOUNT": "/radio",
        "ICECAST_SOURCE_PASSWORD": SOURCE_SECRET,
        "RADIO_STATION_NAME": "Test Radio",
        "RADIO_STATION_DESCRIPTION": "Test internet radio",
        "RADIO_PUBLIC_STREAM_URL": "https://stream.example.test/radio",
        "RADIO_CONTROL_TOKEN": CONTROL_SECRET,
    }
    for key, value in values.items():
        monkeypatch.setenv(key, value)
    return {"lib": lib, "jingles": jingles, "data_dir": data_dir}


@pytest.fixture
def client(env: dict[str, Path]):
    with TestClient(app) as test_client:
        yield test_client


def test_health_live_and_ready(client: TestClient) -> None:
    live = client.get("/health/live")
    assert live.status_code == 200
    assert live.json() == {"status": "ok"}

    ready = client.get("/health/ready")
    assert ready.status_code == 200
    body = ready.json()
    assert body["status"] == "ok"
    assert body["tracks"] == 2
    assert body["jingles"] == 2
    assert body["playlist_written"] is True
    assert body["liquidsoap_script_written"] is True


def test_health_ready_degraded_without_library(
    client: TestClient, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    monkeypatch.setenv("RADIO_LIBRARY_DIR", str(tmp_path / "empty"))
    res = client.get("/health/ready")
    assert res.status_code == 503
    assert res.json()["status"] == "degraded"


def test_health_ready_rejects_placeholder_live_password(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("RADIO_LIVE_PASSWORD", "change-me-live-password")
    res = client.get("/health/ready")
    assert res.status_code == 503
    body = res.json()
    assert body["status"] == "degraded"
    assert body["live_password_configured"] is False


def test_missing_feature_config_fails_closed(
    client: TestClient, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    monkeypatch.setenv("MUROODIO_FEATURES_FILE", str(tmp_path / "missing.json"))
    assert client.get("/").status_code == 404
    ready = client.get("/health/ready")
    assert ready.status_code == 503
    assert ready.json()["config_loaded"] is False
    features = client.get("/api/features").json()
    assert features["config_loaded"] is False
    assert all(value is False for value in features["flags"].values())


def test_write_atomic_concurrent_unique_temps(tmp_path: Path) -> None:
    target = tmp_path / "playlist.m3u"
    errors: list[Exception] = []

    def writer(index: int) -> None:
        try:
            radio_main._write_atomic(target, f"line-{index}\n")
        except Exception as exc:  # pragma: no cover - assertion reports it
            errors.append(exc)

    threads = [threading.Thread(target=writer, args=(index,)) for index in range(8)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()
    assert not errors
    assert target.read_text(encoding="utf-8").startswith("line-")
    if os.name == "posix":
        assert (target.stat().st_mode & 0o777) == 0o644
    assert not list(tmp_path.glob(".playlist.m3u.*.tmp"))


def test_index_and_api_hide_secrets(client: TestClient) -> None:
    page = client.get("/")
    assert page.status_code == 200
    text = page.text
    assert "Test Radio" in text
    assert '<span class="brand-word" aria-hidden="true">Test Radio</span>' in text
    assert 'aria-label="Test Radio home"' in text
    assert "muRooDio" not in text
    assert "Coming up" in text
    assert 'id="radio-audio"' in text
    assert 'id="play-button"' in text
    assert "https://stream.example.test/radio" in text
    assert "Coming up" in text
    for removed in (
        "Live broadcasts",
        "How to listen",
        "Station health",
        "Station info",
        "Now playing API",
        "Open stream",
        "Copy stream link",
        "Playlist (.m3u)",
        "Stream URL",
        "Next items in the automation queue",
        "Jingles/ads are inserted",
        "/api/playout",
    ):
        assert removed not in text, removed
    assert 'href="#live"' not in text
    assert LIVE_SECRET not in text
    assert SOURCE_SECRET not in text

    station = client.get("/api/station")
    assert station.status_code == 200
    body = station.json()
    assert body["station_name"] == "Test Radio"
    assert body["tracks"] == 2
    assert body["jingles"] == 2
    assert body["jingle_every"] == 2
    assert body["icecast_mount"] == "/radio"
    assert body["live_input"] == {
        "port": 8005,
        "mount": "live",
        "user": "source",
        "password_configured": True,
    }
    assert LIVE_SECRET not in station.text
    assert SOURCE_SECRET not in station.text


def test_api_playout_preview(client: TestClient) -> None:
    res = client.get("/api/playout", params={"track_count": 4, "seed": 3})
    assert res.status_code == 200
    body = res.json()
    assert body["seed"] == 3
    kinds = [item["kind"] for item in body["items"]]
    assert kinds == ["track", "track", "jingle", "track", "track", "jingle"]
    assert body == client.get("/api/playout", params={"track_count": 4, "seed": 3}).json()
    assert LIVE_SECRET not in res.text
    assert SOURCE_SECRET not in res.text
    assert client.get("/api/playout", params={"track_count": 0}).status_code == 422


def test_refresh_writes_playlist_and_script(client: TestClient, env: dict[str, Path]) -> None:
    res = _refresh(client)
    assert res.status_code == 200
    body = res.json()
    assert body["status"] == "ok"
    assert body["tracks"] == 2
    assert body["jingles"] == 2
    assert LIVE_SECRET not in res.text
    assert SOURCE_SECRET not in res.text

    playlist = env["data_dir"] / "playlist.m3u"
    script = env["data_dir"] / "liquidsoap.liq"
    assert playlist.is_file()
    assert script.is_file()
    playlist_text = playlist.read_text(encoding="utf-8")
    assert playlist_text.startswith("#EXTM3U\n")
    assert "track-a.mp3" in playlist_text
    script_text = script.read_text(encoding="utf-8")
    assert 'input.harbor("live", port=8005' in script_text
    assert "mksafe(fallback(track_sensitive=false, [live, automation]))" in script_text
    assert 'mount="/radio"' in script_text
    assert LIVE_SECRET in script_text
    assert SOURCE_SECRET in script_text

    m3u = client.get("/playlist.m3u")
    assert m3u.status_code == 200
    assert m3u.text == playlist_text


def test_refresh_requires_control_token(client: TestClient, monkeypatch: pytest.MonkeyPatch) -> None:
    assert client.post("/api/refresh").status_code == 401
    assert client.post(
        "/api/refresh", headers={"X-Radio-Control-Token": "wrong"}
    ).status_code == 403
    monkeypatch.setenv("RADIO_CONTROL_TOKEN", "")
    assert client.post(
        "/api/refresh", headers={"X-Radio-Control-Token": CONTROL_SECRET}
    ).status_code == 403
    monkeypatch.setenv("RADIO_CONTROL_TOKEN", "change-me-control-token")
    assert client.post(
        "/api/refresh", headers={"X-Radio-Control-Token": "change-me-control-token"}
    ).status_code == 403


def test_form_refresh_removed(client: TestClient) -> None:
    assert client.post("/refresh", follow_redirects=False).status_code == 404


def _feature_config(tmp_path: Path, flags: dict) -> Path:
    path = tmp_path / "features.json"
    path.write_text(json.dumps({"schema_version": 1, "flags": flags}), encoding="utf-8")
    return path


def test_radio_enabled_flag_off_gates_ui_api_and_ready(
    client: TestClient, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    config = _feature_config(tmp_path, {"radio.enabled": {"default": False, "rules": []}})
    monkeypatch.setenv("MUROODIO_FEATURES_FILE", str(config))
    assert client.get("/").status_code == 404
    assert client.get("/api/station").status_code == 404
    assert client.get("/api/playout").status_code == 404
    assert client.get("/api/now-playing").status_code == 404
    assert client.post("/api/refresh").status_code == 404
    assert client.post("/refresh", follow_redirects=False).status_code == 404
    assert client.get("/playlist.m3u").status_code == 404
    ready = client.get("/health/ready")
    assert ready.status_code == 503
    assert ready.json() == {"status": "disabled", "feature": "radio.enabled"}
    live = client.get("/health/live")
    assert live.status_code == 200
    features = client.get("/api/features")
    assert features.status_code == 200
    assert features.json()["flags"]["radio.enabled"] is False


def test_live_dj_flag_off_omits_harbor_from_script_and_ui(
    client: TestClient,
    env: dict[str, Path],
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    config = _feature_config(tmp_path, {"radio.live_dj": {"default": False, "rules": []}})
    monkeypatch.setenv("MUROODIO_FEATURES_FILE", str(config))
    res = _refresh(client)
    assert res.status_code == 200
    assert res.json()["status"] == "ok"
    script = (env["data_dir"] / "liquidsoap.liq").read_text(encoding="utf-8")
    assert "input.harbor" not in script
    assert "radio = mksafe(automation)" in script
    assert client.get("/broadcast").status_code == 404
    station = client.get("/api/station")
    assert station.json()["feature_flags"]["radio.live_dj"] is False


def test_jingles_flag_off_removes_jingles_from_playout(
    client: TestClient,
    env: dict[str, Path],
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    config = _feature_config(tmp_path, {"radio.jingles": {"default": False, "rules": []}})
    monkeypatch.setenv("MUROODIO_FEATURES_FILE", str(config))
    res = client.get("/api/playout", params={"track_count": 4, "seed": 1})
    assert res.status_code == 200
    body = res.json()
    assert body["jingles"] == 0
    assert [item["kind"] for item in body["items"]] == ["track"] * 4
    assert body["feature_flags"]["radio.jingles"] is False
    refresh = _refresh(client)
    assert refresh.status_code == 200
    playlist = (env["data_dir"] / "playlist.m3u").read_text(encoding="utf-8")
    assert "ad-1.mp3" not in playlist
    assert "id-2.mp3" not in playlist


def test_now_playing_handles_unreachable_icecast(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(radio_main, "_fetch_icecast_status", lambda _settings: None)
    res = client.get("/api/now-playing")
    assert res.status_code == 200
    body = res.json()
    assert body["online"] is False
    assert body["reachable"] is False
    assert body["listeners"] == 0
    assert body["station_name"] == "Test Radio"
    assert body["public_stream_url"] == "https://stream.example.test/radio"
    assert LIVE_SECRET not in res.text
    assert SOURCE_SECRET not in res.text


def test_now_playing_returns_icecast_status(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(
        radio_main,
        "_fetch_icecast_status",
        lambda _settings: {
            "online": True,
            "listeners": 7,
            "title": "Track 001",
            "artist": "Test Artist",
            "server_name": "Test Radio",
        },
    )
    res = client.get("/api/now-playing")
    assert res.status_code == 200
    body = res.json()
    assert body["online"] is True
    assert body["reachable"] is True
    assert body["listeners"] == 7
    assert body["title"] == "Track 001"
    assert body["artist"] == "Test Artist"


def test_fetch_icecast_status_parses_source(
    env: dict[str, Path], monkeypatch: pytest.MonkeyPatch
) -> None:
    class Resp:
        def raise_for_status(self) -> None:
            return None

        def json(self) -> dict:
            return {
                "icestats": {
                    "source": {
                        "listenurl": "http://icecast:8000/radio",
                        "listeners": "4",
                        "title": "Track A",
                        "artist": "Test Artist",
                        "server_name": "Test",
                    }
                }
            }

    monkeypatch.setattr(radio_main.httpx, "get", lambda *_args, **_kwargs: Resp())
    status = radio_main._fetch_icecast_status(radio_main.load_settings())
    assert status == {
        "online": True,
        "listeners": 4,
        "title": "Track A",
        "artist": "Test Artist",
        "server_name": "Test",
    }


def test_multi_library_dirs_include_mapped_nas_paths(
    client: TestClient,
    env: dict[str, Path],
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    library_a = tmp_path / "shared_media" / "library-a"
    library_b = tmp_path / "shared_media" / "library-b"
    _touch(library_a / "talk.mp4")
    _touch(library_b / "music" / "song.mp4")
    monkeypatch.setenv("RADIO_LIBRARY_DIRS", f"{library_a},{library_b}")
    refresh = _refresh(client)
    assert refresh.status_code == 200
    assert refresh.json()["tracks"] == 2
    station = client.get("/api/station").json()
    assert station["tracks"] == 2
    ready = client.get("/health/ready").json()
    assert ready["status"] == "ok"
    assert ready["tracks"] == 2
    assert set(ready["library_dirs"]) == {str(library_a), str(library_b)}
    page = client.get("/")
    assert "talk" in page.text
    assert "song" in page.text


def test_plan_rules_disable_flag_via_env_context(
    client: TestClient, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    config = _feature_config(
        tmp_path,
        {
            "radio.enabled": {
                "default": True,
                "rules": [{"when": {"plan": ["free"]}, "enabled": False}],
            }
        },
    )
    monkeypatch.setenv("MUROODIO_FEATURES_FILE", str(config))
    monkeypatch.setenv("MUROODIO_PLAN", "free")
    res = client.get("/api/station")
    assert res.status_code == 404
    features = client.get("/api/features").json()
    assert features["plan"] == "free"
    assert features["flags"]["radio.enabled"] is False


class _PageParser(HTMLParser):
    """Minimal rendered-HTML inspector for landing-page contract tests."""

    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.tags: list[tuple[str, dict[str, str]]] = []
        self.scripts: list[str] = []
        self._in_script = False

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        self.tags.append((tag, {key: value or "" for key, value in attrs}))
        if tag == "script":
            self._in_script = True
            self.scripts.append("")

    def handle_endtag(self, tag: str) -> None:
        if tag == "script":
            self._in_script = False

    def handle_data(self, data: str) -> None:
        if self._in_script and self.scripts:
            self.scripts[-1] += data

    def tags_named(self, name: str) -> list[dict[str, str]]:
        return [attrs for tag, attrs in self.tags if tag == name]

    def elements_by_id(self, element_id: str) -> list[tuple[str, dict[str, str]]]:
        return [(tag, attrs) for tag, attrs in self.tags if attrs.get("id") == element_id]


REQUIRED_PAGE_IDS = (
    "listen",
    "upcoming",
    "about",
    "on-air-pill",
    "on-air-text",
    "listener-count",
    "play-button",
    "play-icon",
    "now-title",
    "now-subtitle",
    "player-status",
    "player-card",
    "radio-audio",
    "volume",
    "volume-value",
)


def _parse_page(text: str) -> _PageParser:
    parser = _PageParser()
    parser.feed(text)
    parser.close()
    return parser


def test_index_landmarks_core_ids_and_allowed_assets(client: TestClient) -> None:
    res = client.get("/")
    assert res.status_code == 200
    page = _parse_page(res.text)

    html_tags = page.tags_named("html")
    assert len(html_tags) == 1
    assert html_tags[0].get("lang") == "en"

    for landmark in ("header", "main", "footer", "nav"):
        assert page.tags_named(landmark), f"missing <{landmark}>"
    navs = [attrs for attrs in page.tags_named("nav") if attrs.get("aria-label") == "Page sections"]
    assert len(navs) == 1

    h1s = page.tags_named("h1")
    assert len(h1s) == 1
    assert h1s[0].get("id") == "hero-heading"
    for heading_id in (
        "hero-heading",
        "upcoming-heading",
        "about-heading",
    ):
        assert len(page.elements_by_id(heading_id)) == 1, heading_id

    for required_id in REQUIRED_PAGE_IDS:
        matches = page.elements_by_id(required_id)
        assert len(matches) == 1, f"id={required_id} rendered {len(matches)} times"

    pill = page.elements_by_id("on-air-pill")[0][1]
    assert pill.get("role") == "status"
    assert pill.get("aria-atomic") == "true"
    player_status = page.elements_by_id("player-status")[0][1]
    assert player_status.get("role") == "status"
    assert player_status.get("aria-live") == "polite"
    assert not [attrs for _, attrs in page.tags if attrs.get("role") == "alert"]

    skip_links = [attrs for attrs in page.tags_named("a") if attrs.get("class") == "skip-link"]
    assert len(skip_links) == 1
    assert skip_links[0].get("href") == "#listen"

    listen = page.elements_by_id("listen")[0][1]
    assert listen.get("tabindex") == "-1"

    asset_v = radio_main.templates.env.globals["asset_v"]
    assert isinstance(asset_v, str) and len(asset_v) >= 8
    assert re.fullmatch(r"[0-9a-f]+", asset_v)
    links = page.tags_named("link")
    assert [attrs.get("href") for attrs in links] == [
        f"/static/favicon.svg?v={asset_v}",
        f"/static/apple-touch-icon.png?v={asset_v}",
        f"/static/style.css?v={asset_v}",
    ]
    assert links[0].get("rel") == "icon"
    assert links[0].get("type") == "image/svg+xml"
    assert links[1].get("rel") == "apple-touch-icon"
    assert [attrs.get("src") for attrs in page.tags_named("script") if attrs.get("src")] == [
        f"/static/app.js?v={asset_v}"
    ]
    assert any(body.strip() for body in page.scripts), "inline client config script missing"
    assert not page.tags_named("img")

    for tag in ("link", "script", "img", "audio", "source", "video", "iframe"):
        for attrs in page.tags_named(tag):
            for key in ("href", "src"):
                value = attrs.get(key, "")
                assert not value.startswith(("http://", "https://", "//")), (
                    f"external asset {tag} {key}={value}"
                )

    theme_metas = [attrs for attrs in page.tags_named("meta") if attrs.get("name") == "theme-color"]
    assert len(theme_metas) == 2
    assert {attrs.get("media") for attrs in theme_metas} == {
        "(prefers-color-scheme: light)",
        "(prefers-color-scheme: dark)",
    }

    lowered = res.text.lower()
    for forbidden in ("fonts.googleapis", "fonts.gstatic", "cdnjs.", "jsdelivr", "unpkg.com"):
        assert forbidden not in lowered

    css = client.get("/static/style.css")
    assert css.status_code == 200
    assert css.headers["content-type"].startswith("text/css")
    assert "prefers-color-scheme: dark" in css.text
    assert "prefers-reduced-motion: reduce" in css.text
    assert "@import" not in css.text
    assert "url(http" not in css.text
    assert ".site-header .brand-mark" in css.text
    brand_live = css.text.split("body.is-stream-live .site-header .brand-mark", 1)[1].split("}", 1)[0]
    assert "animation: brand-flame-flicker" in brand_live
    flicker = css.text.split("@keyframes brand-flame-flicker", 1)[1].split("@keyframes", 1)[0]
    for token in ("drop-shadow(", "brightness(", "saturate(", "scale(", "rotate("):
        assert token in flicker, token
    reduced = css.text.split("@media (prefers-reduced-motion: reduce)", 1)[1]
    assert "animation: none !important;" in reduced
    assert "transition: none !important;" in reduced

    js = client.get("/static/app.js")
    assert js.status_code == 200
    assert '"use strict"' in js.text
    assert (
        'document.body.classList.toggle("is-stream-live", kind === "status-live");'
        in js.text
    )


def test_static_icon_assets_served(client: TestClient) -> None:
    favicon = client.get("/static/favicon.svg")
    assert favicon.status_code == 200
    assert favicon.headers["content-type"].startswith("image/svg+xml")
    assert "<svg" in favicon.text
    assert "https://" not in favicon.text and "href=" not in favicon.text
    assert "diya" in favicon.text.lower()

    touch = client.get("/static/apple-touch-icon.png")
    assert touch.status_code == 200
    assert touch.headers["content-type"].startswith("image/png")
    assert touch.content[:8] == b"\x89PNG\r\n\x1a\n"


def test_static_asset_version_changes_with_content(tmp_path: Path) -> None:
    css = tmp_path / "style.css"
    css.write_text("body { color: #111; }", encoding="utf-8")
    first = static_asset_version(tmp_path)
    assert len(first) == 12
    css.write_text("body { color: #222; }", encoding="utf-8")
    assert static_asset_version(tmp_path) != first
    css.unlink()
    assert len(static_asset_version(tmp_path)) == 12


def test_index_alert_and_empty_state_on_collect_error(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    def _fail_collect(*_args, **_kwargs):
        raise OSError("library unavailable")

    monkeypatch.setattr(radio_main, "_collect", _fail_collect)
    res = client.get("/")
    assert res.status_code == 200
    text = res.text
    assert 'role="alert"' in text
    assert "library unavailable" in text
    assert "No audio files found yet." in text
    assert "Please check back soon." in text
    assert "/api/playout" not in text
    assert LIVE_SECRET not in text
    assert SOURCE_SECRET not in text


def test_index_empty_library_renders_empty_state(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(radio_main, "_collect", lambda *_args, **_kwargs: ([], [], []))
    res = client.get("/")
    assert res.status_code == 200
    text = res.text
    assert "No audio files found yet." in text
    assert "Please check back soon." in text
    assert "queue-item" not in text
    assert "/api/playout" not in text
    assert 'role="alert"' not in text


def test_index_omits_removed_extra_cards(client: TestClient) -> None:
    res = client.get("/")
    assert res.status_code == 200
    text = res.text
    for removed in ("Jingles / Ads", "Jingle cadence", "Automated stream"):
        assert removed not in text
    page = _parse_page(text)
    classes = {cls for attrs in page.tags for cls in attrs[1].get("class", "").split()}
    assert "kicker" not in classes
    assert "station-facts" not in classes
    assert not any(cls.startswith("fact-") for cls in classes)
    assert "<dt>Tracks</dt>" not in text
    hero_copy = [attrs for attrs in page.tags_named("div") if "hero-copy" in attrs.get("class", "")]
    assert len(hero_copy) == 1
    assert 'id="hero-heading"' in text
    assert 'class="lede"' in text


def test_index_escapes_queue_titles(client: TestClient, env: dict[str, Path]) -> None:
    _touch(env["lib"] / "youtube" / "talk & song.mp3")
    assert _refresh(client).status_code == 200
    res = client.get("/")
    assert res.status_code == 200
    assert "talk &amp; song" in res.text
    assert "talk & song" not in res.text
