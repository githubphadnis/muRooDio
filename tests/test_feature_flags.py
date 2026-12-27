"""Tests for the shared rule-based feature flag engine."""

from __future__ import annotations

import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from common.feature_flags import (  # noqa: E402
    DEFAULT_FLAG_VALUES,
    FeatureContext,
    all_flags,
    config_status,
    describe_features,
    evaluate_flag,
    is_enabled,
    load_context,
    load_flags_config,
)


def _write_config(tmp_path: Path, flags: dict) -> Path:
    path = tmp_path / "features.json"
    path.write_text(json.dumps({"schema_version": 1, "flags": flags}), encoding="utf-8")
    return path


def test_missing_config_fails_closed(tmp_path: Path) -> None:
    missing = tmp_path / "does-not-exist.json"
    config = load_flags_config(path=missing)
    assert set(config) == set(DEFAULT_FLAG_VALUES)
    assert all(spec["default"] is False for spec in config.values())
    flags = all_flags(environ={})
    assert all(value is True for value in flags.values())
    env = {"MUROODIO_FEATURES_FILE": str(missing)}
    assert all_flags(environ=env) == {name: False for name in DEFAULT_FLAG_VALUES}
    summary = describe_features(env)
    assert summary["config_loaded"] is False
    assert "not found" in summary["config_error"]
    assert all(value is False for value in summary["flags"].values())
    loaded, error = config_status(env)
    assert loaded is False
    assert error and str(missing) in error


def test_context_defaults_and_env_overrides() -> None:
    default_ctx = load_context({})
    assert default_ctx == FeatureContext(plan="selfhosted", user="local")
    ctx = load_context({"MUROODIO_PLAN": " Enterprise ", "MUROODIO_USER": "Admin"})
    assert ctx == FeatureContext(plan="enterprise", user="admin")


def test_rule_matching_plan_user_and_last_match_wins(tmp_path: Path) -> None:
    path = _write_config(
        tmp_path,
        {
            "radio.live_dj": {
                "default": False,
                "rules": [
                    {"when": {"plan": ["free"]}, "enabled": False},
                    {"when": {"plan": ["pro", "enterprise"]}, "enabled": True},
                    {"when": {"plan": ["pro"], "user": ["vip"]}, "enabled": False},
                ],
            },
            "radio.enabled": {
                "default": True,
                "rules": [{"when": {"plan": "free"}, "enabled": False}],
            },
        },
    )
    cfg = load_flags_config(path=path)
    assert evaluate_flag("radio.live_dj", config=cfg, context=FeatureContext("free", "local")) is False
    assert evaluate_flag("radio.live_dj", config=cfg, context=FeatureContext("pro", "local")) is True
    assert evaluate_flag("radio.live_dj", config=cfg, context=FeatureContext("pro", "vip")) is False
    assert evaluate_flag("radio.live_dj", config=cfg, context=FeatureContext("enterprise", "vip")) is True
    assert evaluate_flag("radio.enabled", config=cfg, context=FeatureContext("free", "local")) is False
    assert evaluate_flag("radio.enabled", config=cfg, context=FeatureContext("pro", "local")) is True


def test_env_file_and_context_integration(tmp_path: Path) -> None:
    path = _write_config(
        tmp_path,
        {
            "radio.jingles": {
                "default": True,
                "rules": [{"when": {"plan": ["free"]}, "enabled": False}],
            }
        },
    )
    env = {
        "MUROODIO_FEATURES_FILE": str(path),
        "MUROODIO_PLAN": "free",
        "MUROODIO_USER": "someone",
    }
    assert is_enabled("radio.jingles", environ=env) is False
    summary = describe_features(env)
    assert summary["plan"] == "free"
    assert summary["user"] == "someone"
    assert summary["flags"]["radio.jingles"] is False
    assert summary["flags"]["radio.enabled"] is True


def test_invalid_config_and_directory_path_fail_closed(tmp_path: Path) -> None:
    bad = tmp_path / "bad.json"
    bad.write_text("{not json", encoding="utf-8")
    cfg = load_flags_config(path=bad)
    assert all(spec["default"] is False for spec in cfg.values())
    bad.write_text(json.dumps({"flags": {"radio.enabled": {"default": "yes"}}}), encoding="utf-8")
    cfg = load_flags_config(path=bad)
    assert cfg["radio.enabled"]["default"] is False
    directory = tmp_path / "features-dir"
    directory.mkdir()
    cfg = load_flags_config(path=directory)
    assert all(spec["default"] is False for spec in cfg.values())
    loaded, error = config_status({"MUROODIO_FEATURES_FILE": str(directory)})
    assert loaded is False
    assert error and "not found" in error


def test_unknown_flag_is_disabled() -> None:
    assert evaluate_flag("does.not.exist", config={"radio.enabled": {"default": True}}, context=FeatureContext()) is False


def test_repo_config_disables_all_flags_for_disabled_plan() -> None:
    env = {
        "MUROODIO_FEATURES_FILE": str(ROOT / "config" / "features.json"),
        "MUROODIO_PLAN": "disabled",
    }
    flags = all_flags(environ=env)
    assert flags == {name: False for name in DEFAULT_FLAG_VALUES}
    assert all(value is True for value in all_flags(environ={"MUROODIO_PLAN": "selfhosted", "MUROODIO_FEATURES_FILE": env["MUROODIO_FEATURES_FILE"]}).values())
