"""Rule-based feature flags shared by muRooDio services.

Flags and ordered rules are defined in ``config/features.json`` (baked into images at
``/app/config/features.json``). Runtime context comes from env:

- ``MUROODIO_PLAN`` — plan/tier name (default ``selfhosted``)
- ``MUROODIO_USER`` — optional user/account name (default ``local``)
- ``MUROODIO_FEATURES_FILE`` — override config file path

Rule shape::

    {
      "when": {"plan": ["free", "pro"], "user": ["account-a"]},
      "enabled": true
    }

Every key in ``when`` must match the context (case-insensitive; a value may be a
string or list of strings). Rules run in order and the last matching rule wins.
The flag's ``default`` applies when no rule matches. Unknown flags evaluate to
``False``; a missing or invalid config file fails closed (all flags ``False``)
and is reported by ``config_status``/``describe_features``.
"""

from __future__ import annotations

import json
import logging
import os
from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import Any

log = logging.getLogger("muroodio.features")

# Built-in fallback defaults (current self-hosted deployment: all features ON).
DEFAULT_FLAG_VALUES: dict[str, bool] = {
    "ingest.enabled": True,
    "radio.enabled": True,
    "radio.live_dj": True,
    "radio.jingles": True,
}

DEFAULT_CONFIG_PATH = Path(__file__).resolve().parents[1] / "config" / "features.json"


@dataclass(frozen=True)
class FeatureContext:
    """Runtime context used to evaluate flag rules."""

    plan: str = "selfhosted"
    user: str = "local"


def _default_flags() -> dict[str, dict[str, Any]]:
    return {
        name: {"default": value, "rules": [], "description": ""}
        for name, value in DEFAULT_FLAG_VALUES.items()
    }


def _failed_flags() -> dict[str, dict[str, Any]]:
    return {
        name: {"default": False, "rules": [], "description": ""}
        for name in DEFAULT_FLAG_VALUES
    }


def load_context(environ: Mapping[str, str] | None = None) -> FeatureContext:
    """Read evaluation context from environment (case-insensitive keys/values)."""
    env = os.environ if environ is None else environ
    plan = (env.get("MUROODIO_PLAN") or "selfhosted").strip().lower() or "selfhosted"
    user = (env.get("MUROODIO_USER") or "local").strip().lower() or "local"
    return FeatureContext(plan=plan, user=user)


def resolve_config_path(
    path: Path | str | None = None,
    environ: Mapping[str, str] | None = None,
) -> Path:
    """Return the feature config path from an argument, env override, or default."""
    if path is not None:
        return Path(path)
    env = os.environ if environ is None else environ
    raw = (env.get("MUROODIO_FEATURES_FILE") or "").strip()
    return Path(raw) if raw else DEFAULT_CONFIG_PATH


def _load_flags_config(
    path: Path | str | None = None,
    environ: Mapping[str, str] | None = None,
) -> tuple[dict[str, dict[str, Any]], bool, str | None]:
    resolved = resolve_config_path(path, environ)
    if not resolved.is_file():
        message = f"feature config not found at {resolved}; failing closed"
        log.error(message)
        return _failed_flags(), False, message
    try:
        data = json.loads(resolved.read_text(encoding="utf-8"))
        raw_flags = data.get("flags")
        if not isinstance(raw_flags, dict):
            raise ValueError("top-level 'flags' object is required")
        normalized = _default_flags()
        for name, spec in raw_flags.items():
            if not isinstance(name, str) or not name.strip():
                raise ValueError("flag names must be non-empty strings")
            if not isinstance(spec, dict):
                raise ValueError(f"flag {name!r} must be an object")
            default = spec.get("default", False)
            rules = spec.get("rules", [])
            if not isinstance(default, bool):
                raise ValueError(f"flag {name!r} default must be true/false")
            if not isinstance(rules, list):
                raise ValueError(f"flag {name!r} rules must be a list")
            description = spec.get("description", "")
            if not isinstance(description, str):
                raise ValueError(f"flag {name!r} description must be text")
            normalized[name] = {
                "default": default,
                "rules": rules,
                "description": description,
            }
        return normalized, True, None
    except (OSError, ValueError, json.JSONDecodeError) as exc:
        message = f"invalid feature config {resolved}: {exc}; failing closed"
        log.error(message)
        return _failed_flags(), False, message


def load_flags_config(
    path: Path | str | None = None,
    environ: Mapping[str, str] | None = None,
) -> dict[str, dict[str, Any]]:
    """Load and validate ``features.json``; missing/invalid config fails closed."""
    return _load_flags_config(path, environ)[0]


def config_status(environ: Mapping[str, str] | None = None) -> tuple[bool, str | None]:
    """Return (loaded, error) for the active feature config."""
    _, loaded, error = _load_flags_config(None, environ)
    return loaded, error


def _matches(when: Any, context: FeatureContext) -> bool:
    if not when:
        return True
    if not isinstance(when, Mapping):
        return False
    for key, expected in when.items():
        if not isinstance(key, str):
            return False
        actual = getattr(context, key.strip().lower(), None)
        if actual is None:
            return False
        allowed = expected if isinstance(expected, list) else [expected]
        actual_value = str(actual).strip().lower()
        if not any(str(item).strip().lower() == actual_value for item in allowed):
            return False
    return True


def evaluate_flag(
    name: str,
    *,
    config: Mapping[str, Any] | None = None,
    context: FeatureContext | None = None,
    environ: Mapping[str, str] | None = None,
) -> bool:
    """Evaluate one flag against the ordered rules; last matching rule wins."""
    cfg = config if config is not None else load_flags_config(environ=environ)
    ctx = context if context is not None else load_context(environ)
    spec = cfg.get(name)
    if not isinstance(spec, Mapping):
        return False
    value = bool(spec.get("default", False))
    rules = spec.get("rules", [])
    if not isinstance(rules, list):
        return value
    for rule in rules:
        if not isinstance(rule, Mapping):
            continue
        if _matches(rule.get("when", {}), ctx):
            value = bool(rule.get("enabled", value))
    return value


def is_enabled(
    name: str,
    *,
    context: FeatureContext | None = None,
    environ: Mapping[str, str] | None = None,
) -> bool:
    """Return True when *name* evaluates enabled for the current context."""
    return evaluate_flag(name, context=context, environ=environ)


def all_flags(
    *,
    context: FeatureContext | None = None,
    environ: Mapping[str, str] | None = None,
) -> dict[str, bool]:
    """Return {flag_name: enabled} for every configured flag."""
    cfg = load_flags_config(environ=environ)
    ctx = context if context is not None else load_context(environ)
    return {
        name: evaluate_flag(name, config=cfg, context=ctx, environ=environ)
        for name in cfg
    }


def describe_features(environ: Mapping[str, str] | None = None) -> dict[str, Any]:
    """Public, non-secret summary of plan context, config status and evaluated flags."""
    ctx = load_context(environ)
    cfg, loaded, error = _load_flags_config(None, environ)
    result: dict[str, Any] = {
        "plan": ctx.plan,
        "user": ctx.user,
        "flags": {
            name: evaluate_flag(name, config=cfg, context=ctx, environ=environ)
            for name in cfg
        },
        "config_loaded": loaded,
    }
    if error:
        result["config_error"] = error
    return result
