"""System settings, volume, clipboard, notifications, screenshots, AppleScript, and shell tools."""

from __future__ import annotations

import datetime
import re
import shutil
import subprocess
from typing import Any

from skydive.safety import strip_chatml_tokens
from skydive.tools.common import _SETTINGS_PANES


class SystemToolsMixin:
    def _system_control(self, action: str, value: str = "") -> dict[str, Any]:
        act = action.strip().lower()
        if act == "status":
            def _safe_run(cmd: list[str], timeout: float = 3.0) -> tuple[int, str, str]:
                try:
                    p = self._run_cmd(cmd, timeout=timeout)
                    return p.returncode, p.stdout.strip(), p.stderr.strip()
                except subprocess.TimeoutExpired:
                    return -1, "", "timeout"
                except OSError as exc:
                    return -1, "", str(exc)

            vol_rc, vol_out, vol_err = _safe_run(
                ["/usr/bin/osascript", "-e", "get volume settings"], timeout=3.0
            )
            batt_rc, batt_out, batt_err = _safe_run(["/usr/bin/pmset", "-g", "batt"], timeout=3.0)
            dark_rc, dark_out, _ = _safe_run(
                ["/usr/bin/defaults", "read", "-g", "AppleInterfaceStyle"], timeout=2.0
            )
            dark_mode = "true" if (dark_rc == 0 and dark_out.lower() == "dark") else "false"
            if self._is_remote() and hasattr(self.bridge, "get_disk_usage"):
                free_gb, total_gb = self.bridge.get_disk_usage()
            else:
                disk = shutil.disk_usage("/")
                free_gb = round(disk.free / (1024**3), 1)
                total_gb = round(disk.total / (1024**3), 1)
            return {
                "ok": True,
                "volume": vol_out if vol_rc == 0 else vol_err,
                "battery": " | ".join(line.strip() for line in batt_out.splitlines() if line.strip())
                if batt_rc == 0
                else batt_err,
                "dark_mode": dark_mode,
                "local_time": datetime.datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
                "disk_free_gb": free_gb,
                "disk_total_gb": total_gb,
            }

        if act == "set_volume":
            try:
                vol = max(0, min(100, int(float(value))))
            except (TypeError, ValueError):
                return {"ok": False, "error": f"Invalid volume value: {value!r} (expected 0-100)"}
            script = (
                "on run argv\n"
                "  set volume output volume (item 1 of argv as integer)\n"
                "end run"
            )
            proc = self._run_osascript(script, [str(vol)], timeout=5.0)
            if proc.returncode != 0:
                return {"ok": False, "error": proc.stderr.strip()}
            return {"ok": True, "volume": vol}

        if act == "mute":
            proc = self._run_cmd(
                ["/usr/bin/osascript", "-e", "set volume with output muted"],
                timeout=5.0,
            )
            return {"ok": proc.returncode == 0, "muted": True, "error": proc.stderr.strip()}

        if act == "unmute":
            proc = self._run_cmd(
                ["/usr/bin/osascript", "-e", "set volume without output muted"],
                timeout=5.0,
            )
            return {"ok": proc.returncode == 0, "muted": False, "error": proc.stderr.strip()}

        if act in {"dark_mode_on", "dark_mode_off", "toggle_dark_mode"}:
            if act == "dark_mode_on":
                expr = "true"
            elif act == "dark_mode_off":
                expr = "false"
            else:
                expr = "not dark mode"
            script = f'tell application "System Events" to tell appearance preferences to set dark mode to {expr}'
            try:
                proc = self._run_cmd(["/usr/bin/osascript", "-e", script], timeout=3.0)
            except subprocess.TimeoutExpired:
                return {
                    "ok": False,
                    "action": act,
                    "error": "System Events AppleScript timed out (macOS Automation permission required)",
                }
            return {"ok": proc.returncode == 0, "action": act, "error": proc.stderr.strip()}

        if act == "get_clipboard":
            proc = self._run_cmd(["/usr/bin/pbpaste"], timeout=5.0)
            text = strip_chatml_tokens(proc.stdout[:3000])
            return {"ok": proc.returncode == 0, "clipboard": text, "truncated": len(proc.stdout) > 3000}

        if act == "set_clipboard":
            proc = self._run_cmd(["/usr/bin/pbcopy"], input_text=value, timeout=5.0)
            return {"ok": proc.returncode == 0, "length": len(value)}

        if act == "get_selected_text":
            try:
                state = self.bridge.get_state()
                sel = strip_chatml_tokens(str(state.get("selected_text", "")).strip())
            except Exception as exc:
                return {"ok": False, "error": f"Failed to read selected text: {exc}"}
            return {"ok": True, "selected_text": sel}

        if act == "notify":
            msg = value.strip() or "Done"
            script = (
                "on run argv\n"
                '  display notification (item 1 of argv) with title "Skydive"\n'
                "end run"
            )
            proc = self._run_osascript(script, [msg], timeout=5.0)
            return {"ok": proc.returncode == 0, "notified": msg, "error": proc.stderr.strip()}

        if act == "screenshot":
            ts = datetime.datetime.now().strftime("%Y%m%d_%H%M%S")
            home_dir = self._user_home().rstrip("/")
            out_path = f"{home_dir}/Desktop/Skydive_Screenshot_{ts}.png"
            proc = self._run_cmd(["/usr/sbin/screencapture", "-x", out_path], timeout=10.0)
            return {"ok": proc.returncode == 0, "path": out_path, "error": proc.stderr.strip()}

        if act == "open_settings":
            pane_key = re.sub(r"[^a-z0-9]+", "", value.strip().lower())
            pane_url = _SETTINGS_PANES.get(pane_key)
            if pane_url:
                proc = self._run_cmd(["/usr/bin/open", pane_url], timeout=10.0)
                return {"ok": proc.returncode == 0, "pane": pane_key, "url": pane_url}
            return self._open_app("System Settings")

        return {"ok": False, "error": f"Unknown system_control action: {action}"}

    def _run_applescript(self, script: str) -> dict[str, Any]:
        proc = self._run_cmd(["/usr/bin/osascript", "-e", script], timeout=15.0)
        return {
            "ok": proc.returncode == 0,
            "returncode": proc.returncode,
            "stdout": proc.stdout.strip()[:3000],
            "stderr": proc.stderr.strip()[:1000],
        }

    def _run_shell(self, command: str) -> dict[str, Any]:
        cwd = self._user_home()
        proc = self._run_cmd(["/bin/zsh", "-lc", command], cwd=cwd, timeout=20.0)
        return {
            "ok": proc.returncode == 0,
            "returncode": proc.returncode,
            "stdout": proc.stdout[:4000],
            "stderr": proc.stderr[:2000],
        }
