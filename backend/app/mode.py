"""Effective server mode: deterministic sample plans or live planning."""

from __future__ import annotations

import os


def env_value(name: str) -> str:
    value = (os.getenv(name) or "").strip()
    if len(value) >= 2 and value[0] == value[-1] and value[0] in "\"'":
        value = value[1:-1].strip()
    return value


def model_key_configured() -> bool:
    return bool(env_value("LLM_API_KEY") or env_value("SECONDARY_LLM_API_KEY"))


def demo_mode_status() -> tuple[bool, str]:
    configured = os.getenv("DEMO_MODE")
    if configured is not None:
        return configured.strip().lower() in {"1", "true"}, "env"
    if model_key_configured():
        return False, "auto: model keys"
    return True, "auto: no model keys"


def demo_mode_enabled() -> bool:
    return demo_mode_status()[0]
