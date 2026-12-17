"""Local JSONL action audit log with secret redaction and size-based rotation."""

from __future__ import annotations

import datetime
import json
import re
from pathlib import Path
from typing import Any

_MAX_AUDIT_BYTES = 5 * 1024 * 1024

_SECRET_PATTERNS: list[tuple[re.Pattern[str], str]] = [
    (re.compile(r"\bsk-[A-Za-z0-9_-]{12,}\b"), "[REDACTED_KEY]"),
    (re.compile(r"\bghp_[A-Za-z0-9]{12,}\b"), "[REDACTED_TOKEN]"),
    (
        re.compile(r"(?i)\b(password|passwd|token|secret|api[_-]?key)\s*([:=])\s*\S+"),
        r"\1\2[REDACTED]",
    ),
]


def redact_secrets(text: str) -> str:
    """Mask API keys, tokens, and inline credentials before writing to local logs."""
    cleaned = str(text)
    for pattern, repl in _SECRET_PATTERNS:
        cleaned = pattern.sub(repl, cleaned)
    return cleaned


class AuditLogger:
    """Append-only local JSONL audit trail for executed Skydive commands."""

    def __init__(self, log_path: Path | None, enabled: bool = True) -> None:
        self.log_path = Path(log_path) if log_path is not None else None
        self.enabled = bool(enabled and self.log_path is not None)

    def _rotate_if_needed(self) -> None:
        if self.log_path is None:
            return
        try:
            if self.log_path.exists() and self.log_path.stat().st_size > _MAX_AUDIT_BYTES:
                rotated = self.log_path.with_name(self.log_path.name + ".1")
                self.log_path.replace(rotated)
        except OSError:
            pass

    def record(
        self,
        user_text: str,
        response: str,
        elapsed_ms: float,
        steps: list[Any],
        aborted: bool = False,
    ) -> None:
        if not self.enabled or self.log_path is None:
            return
        entry = {
            "ts": datetime.datetime.now(datetime.timezone.utc).isoformat(timespec="seconds"),
            "user_text": redact_secrets(user_text)[:400],
            "response": redact_secrets(response)[:400],
            "elapsed_ms": round(float(elapsed_ms), 1),
            "aborted": bool(aborted),
            "steps": [
                {
                    "tool": getattr(s, "tool_name", ""),
                    "risk": getattr(getattr(s, "risk", None), "value", str(getattr(s, "risk", "safe"))),
                    "ok": bool(getattr(s, "result", {}).get("ok", True))
                    if isinstance(getattr(s, "result", None), dict)
                    else True,
                }
                for s in steps
            ],
        }
        try:
            self.log_path.parent.mkdir(parents=True, exist_ok=True)
            self._rotate_if_needed()
            with self.log_path.open("a", encoding="utf-8") as fh:
                fh.write(json.dumps(entry, ensure_ascii=False) + "\n")
        except OSError:
            pass

    def read_recent(self, limit: int = 15) -> list[dict[str, Any]]:
        if self.log_path is None or not self.log_path.exists():
            return []
        try:
            lines = self.log_path.read_text(encoding="utf-8").splitlines()
        except OSError:
            return []
        entries: list[dict[str, Any]] = []
        for raw in lines[-max(1, limit) :]:
            raw = raw.strip()
            if not raw:
                continue
            try:
                parsed = json.loads(raw)
                if isinstance(parsed, dict):
                    entries.append(parsed)
            except json.JSONDecodeError:
                continue
        return entries
