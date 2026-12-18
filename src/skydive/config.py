"""Central configuration for Skydive."""

from __future__ import annotations

import os
from dataclasses import dataclass, field
from pathlib import Path


def _default_project_root() -> Path:
    # src/skydive/config.py -> repo root is two levels above src/skydive
    return Path(__file__).resolve().parents[2]


@dataclass
class SkydiveConfig:
    stt_model: str = field(
        default_factory=lambda: os.getenv(
            "SKYDIVE_STT_MODEL", "mlx-community/whisper-small.en-mlx"
        )
    )
    llm_model: str = field(
        default_factory=lambda: os.getenv(
            "SKYDIVE_LLM_MODEL", "mlx-community/Qwen3-4B-Instruct-2507-4bit"
        )
    )
    supervisor_enabled: bool = field(
        default_factory=lambda: os.getenv("SKYDIVE_SUPERVISOR", "1") != "0"
    )
    supervisor_mode: str = field(
        default_factory=lambda: os.getenv("SKYDIVE_SUPERVISOR_MODE", "on_stop").strip().lower()
        or "on_stop"
    )
    supervisor_model: str = field(
        default_factory=lambda: os.getenv(
            "SKYDIVE_SUPERVISOR_MODEL", "mlx-community/Qwen3-4B-Instruct-2507-4bit"
        )
    )
    supervisor_max_tokens: int = field(
        default_factory=lambda: int(os.getenv("SKYDIVE_SUPERVISOR_MAX_TOKENS", "256"))
    )
    supervisor_temperature: float = field(
        default_factory=lambda: float(os.getenv("SKYDIVE_SUPERVISOR_TEMP", "0.0"))
    )
    max_steps: int = field(
        default_factory=lambda: int(os.getenv("SKYDIVE_MAX_STEPS", "8"))
    )
    max_tokens: int = field(
        default_factory=lambda: int(os.getenv("SKYDIVE_MAX_TOKENS", "512"))
    )
    temperature: float = field(
        default_factory=lambda: float(os.getenv("SKYDIVE_TEMP", "0.0"))
    )
    voice_mode: str = field(
        default_factory=lambda: os.getenv("SKYDIVE_VOICE_MODE", "ptt")
    )
    history_turns: int = field(
        default_factory=lambda: int(os.getenv("SKYDIVE_HISTORY_TURNS", "5"))
    )
    history_ttl_sec: float = field(
        default_factory=lambda: float(os.getenv("SKYDIVE_HISTORY_TTL_SEC", "600.0"))
    )
    speak_responses: bool = False
    earcons: bool = True
    hud_enabled: bool = field(
        default_factory=lambda: os.getenv("SKYDIVE_NO_HUD", "0") != "1"
    )
    audit_log_enabled: bool = field(
        default_factory=lambda: os.getenv("SKYDIVE_NO_AUDIT", "0") != "1"
        and "PYTEST_CURRENT_TEST" not in os.environ
    )
    bridge_daemon: bool = field(
        default_factory=lambda: os.getenv("SKYDIVE_BRIDGE_DAEMON", "1") != "0"
    )
    auto_approve_all: bool = False
    ssh_target: str | None = field(
        default_factory=lambda: os.getenv("SKYDIVE_SSH_TARGET", "").strip() or None
    )
    project_root: Path = field(default_factory=_default_project_root)

    @property
    def bridge_binary(self) -> Path:
        return self.project_root / "bin" / "mac_bridge"

    @property
    def bridge_source(self) -> Path:
        return self.project_root / "macos" / "MacBridge"

    @property
    def default_audit_log_path(self) -> Path:
        custom = os.getenv("SKYDIVE_AUDIT_LOG", "").strip()
        if custom:
            return Path(custom).expanduser()
        return self.project_root / ".skydive" / "audit.jsonl"
