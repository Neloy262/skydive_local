"""Controller for the native macOS floating frosted-glass status HUD pill."""

from __future__ import annotations

import atexit
import json
import subprocess
import threading
from pathlib import Path
from typing import Any


class HudController:
    """Manages a lazy background `mac_bridge hud` subprocess over JSON-lines stdin."""

    def __init__(self, bridge_binary: Path | None, enabled: bool = True) -> None:
        self.bridge_binary = Path(bridge_binary) if bridge_binary is not None else None
        self.enabled = bool(enabled and self.bridge_binary is not None)
        self._proc: subprocess.Popen[str] | None = None
        self._lock = threading.Lock()
        self._closed = False
        atexit.register(self.close)

    def _ensure_started(self) -> subprocess.Popen[str] | None:
        if not self.enabled or self._closed or self.bridge_binary is None:
            return None
        if self._proc is not None and self._proc.poll() is None:
            return self._proc
        if not self.bridge_binary.exists():
            return None
        try:
            self._proc = subprocess.Popen(
                [str(self.bridge_binary), "hud"],
                stdin=subprocess.PIPE,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                text=True,
            )
            return self._proc
        except OSError:
            self.enabled = False
            self._proc = None
            return None

    def _send(self, payload: dict[str, Any]) -> None:
        if not self.enabled or self._closed:
            return
        with self._lock:
            proc = self._ensure_started()
            if proc is None or proc.stdin is None:
                return
            try:
                proc.stdin.write(json.dumps(payload, ensure_ascii=False) + "\n")
                proc.stdin.flush()
            except (BrokenPipeError, OSError, ValueError):
                self._proc = None

    def update(
        self,
        state: str,
        title: str,
        subtitle: str = "",
        auto_hide_ms: int = 0,
        badge: str = "",
    ) -> None:
        """Show or update the floating HUD pill."""
        self._send(
            {
                "state": state,
                "title": str(title)[:120],
                "subtitle": str(subtitle)[:160],
                "badge": str(badge)[:24],
                "auto_hide_ms": max(0, int(auto_hide_ms)),
            }
        )

    def hide(self) -> None:
        """Hide the floating HUD pill without terminating its process."""
        if self._proc is None or self._proc.poll() is not None:
            return
        self._send({"hide": True})

    def close(self) -> None:
        """Cleanly shut down the floating HUD subprocess."""
        with self._lock:
            self._closed = True
            proc = self._proc
            self._proc = None
        if proc is None:
            return
        try:
            if proc.poll() is None and proc.stdin is not None:
                try:
                    proc.stdin.write(json.dumps({"quit": True}) + "\n")
                    proc.stdin.flush()
                except (BrokenPipeError, OSError, ValueError):
                    pass
                try:
                    proc.stdin.close()
                except OSError:
                    pass
            try:
                proc.wait(timeout=1.0)
            except subprocess.TimeoutExpired:
                proc.terminate()
                try:
                    proc.wait(timeout=1.0)
                except subprocess.TimeoutExpired:
                    proc.kill()
        except OSError:
            pass
