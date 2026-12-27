"""Tests for the radio playout engine and Liquidsoap/Icecast script renderer."""

from __future__ import annotations

import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from radio_app.engine import (  # noqa: E402
    LiquidsoapConfig,
    PlayItem,
    build_playout,
    load_m3u_playlist,
    normalize_mount,
    render_liquidsoap_script,
    render_m3u,
    scan_libraries,
    scan_library,
    select_jingles,
)


def _touch(path: Path, data: bytes = b"x") -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(data)
    return path


def test_scan_library_sorts_and_excludes(tmp_path: Path) -> None:
    lib = tmp_path / "music"
    _touch(lib / "tracks" / "b.mp3")
    _touch(lib / "tracks" / "a.opus")
    _touch(lib / "jingles" / "jingle.mp3")
    _touch(lib / "cover.jpg")
    files = scan_library(lib, excluded=[lib / "jingles"])
    assert [p.name for p in files] == ["a.opus", "b.mp3"]
    assert scan_library(tmp_path / "missing") == []


def test_scan_library_accepts_mp4_and_scan_libraries_dedupes(tmp_path: Path) -> None:
    root_a = tmp_path / "library-a"
    root_b = tmp_path / "library-b"
    _touch(root_a / "track.mp4")
    _touch(root_a / "notes.json")
    _touch(root_b / "song.mp4")
    _touch(root_b / "track.mp4")  # same name in a different library root
    assert [p.name for p in scan_library(root_a)] == ["track.mp4"]
    combined = scan_libraries([root_a, root_b])
    assert len(combined) == 3
    assert scan_libraries([root_a, root_a]) == scan_library(root_a)


def test_m3u_playlist_order_and_fallback(tmp_path: Path) -> None:
    jingles = tmp_path / "jingles"
    y = _touch(jingles / "y.mp3")
    x = _touch(jingles / "x.mp3")
    _touch(jingles / "notes.txt")
    playlist = jingles / "playlist.m3u"
    playlist.write_text(
        "#EXTM3U\n#EXTINF:-1,ad y\ny.mp3\nmissing.mp3\nx.mp3\ny.mp3\n",
        encoding="utf-8",
    )
    assert load_m3u_playlist(playlist) == [y, x]
    assert select_jingles(jingles, playlist) == [y, x]

    no_playlist = jingles / "absent.m3u"
    assert select_jingles(jingles, no_playlist) == [x, y]

    playlist.write_text("#EXTM3U\n", encoding="utf-8")
    assert select_jingles(jingles, playlist) == []


def test_build_playout_cadence_and_seed() -> None:
    tracks = [Path(f"/music/t{i}.mp3") for i in range(5)]
    jingles = [Path("/music/jingles/j0.mp3"), Path("/music/jingles/j1.mp3")]
    items = build_playout(tracks, jingles, track_count=9, jingle_every=3, seed=7)
    kinds = [item.kind for item in items]
    assert kinds == ["track"] * 3 + ["jingle"] + ["track"] * 3 + ["jingle"] + ["track"] * 3 + ["jingle"]
    assert items == build_playout(tracks, jingles, track_count=9, jingle_every=3, seed=7)
    assert items != build_playout(tracks, jingles, track_count=9, jingle_every=3, seed=8)


def test_build_playout_edge_cases() -> None:
    tracks = [Path("/music/t0.mp3")]
    assert build_playout([], [Path("/music/jingle.mp3")]) == []
    no_jingles = build_playout(tracks, [], track_count=4, jingle_every=3)
    assert [item.kind for item in no_jingles] == ["track"] * 4
    short = build_playout(tracks, [Path("/music/jingle.mp3")], track_count=2, jingle_every=3)
    assert [item.kind for item in short] == ["track", "track"]
    with pytest.raises(ValueError):
        build_playout(tracks, [], track_count=0)
    with pytest.raises(ValueError):
        build_playout(tracks, [], jingle_every=0)


def test_render_m3u(tmp_path: Path) -> None:
    a = tmp_path / "a.mp3"
    j = tmp_path / "j.mp3"
    items = [PlayItem("track", a), PlayItem("jingle", j)]
    assert render_m3u(items) == f"#EXTM3U\n{a}\n{j}\n"
    assert render_m3u([]) == "#EXTM3U\n"


def test_normalize_mount() -> None:
    assert normalize_mount("radio") == "/radio"
    assert normalize_mount(" /live ") == "/live"
    assert normalize_mount("") == "/radio"


def test_render_liquidsoap_script_wiring_and_escaping() -> None:
    cfg = LiquidsoapConfig(
        playlist_path="/data/radio/playlist.m3u",
        harbor_port=8005,
        live_mount="live",
        live_user="source",
        live_password='p"w',
        icecast_host="icecast",
        icecast_port=8000,
        icecast_mount="radio",
        icecast_source_password="src-secret",
        station_name='muRooDio "Radio"',
        station_description="Test internet radio",
    )
    script = render_liquidsoap_script(cfg)
    assert 'input.harbor("live", port=8005, password="p\\"w", user="source", buffer=0.5)' in script
    assert 'automation = playlist("/data/radio/playlist.m3u")' in script
    assert "radio = mksafe(fallback(track_sensitive=false, [live, automation]))" in script
    assert "output.icecast(" in script
    assert "%mp3(bitrate=128)" in script
    assert 'host="icecast"' in script
    assert "port=8000" in script
    assert 'password="src-secret"' in script
    assert 'mount="/radio"' in script
    assert 'name="muRooDio \\"Radio\\""' in script


def test_render_liquidsoap_script_without_live_dj() -> None:
    cfg = LiquidsoapConfig(
        playlist_path="/data/radio/playlist.m3u",
        harbor_port=8005,
        live_mount="live",
        live_user="source",
        live_password="live-secret",
        icecast_host="icecast",
        icecast_port=8000,
        icecast_mount="/radio",
        icecast_source_password="src-secret",
        station_name="Radio",
        station_description="Test internet radio",
        enable_live=False,
    )
    script = render_liquidsoap_script(cfg)
    assert "input.harbor" not in script
    assert "settings.harbor" not in script
    assert "live = " not in script
    assert "radio = mksafe(automation)" in script
    assert 'automation = playlist("/data/radio/playlist.m3u")' in script
    assert "output.icecast(" in script
