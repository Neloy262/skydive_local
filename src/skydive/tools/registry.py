"""Central ToolRegistry combining all 18 structured macOS tool handlers."""

from __future__ import annotations

import subprocess
from pathlib import Path
from typing import Any

from skydive.bridge import MacBridge
from skydive.tools.apps import AppToolsMixin
from skydive.tools.browser import BrowserToolsMixin
from skydive.tools.schemas import get_tool_schemas
from skydive.tools.system import SystemToolsMixin
from skydive.tools.ui import UIToolsMixin


class ToolRegistry(AppToolsMixin, BrowserToolsMixin, UIToolsMixin, SystemToolsMixin):
    def __init__(self, bridge: MacBridge) -> None:
        self.bridge = bridge
        self.ui_cache: dict[int, dict[str, Any]] = {}
        self.ui_cache_pid: int | None = None
        self.ui_cache_app: str = ""
        self.ui_cache_window_title: str = ""
        self.ui_cache_web_url: str = ""
        self.ui_cache_timestamp: float = 0.0
        self.last_target_app: str = ""
        self.last_target_pid: int | None = None
        self.last_browser: str = ""
        self._active_browser_in_turn: str | None = None
        self._browser_focused_via_open_app: str | None = None

    def _is_remote(self) -> bool:
        return getattr(self.bridge, "is_remote", False) is True

    def _user_home(self) -> str:
        if self._is_remote() and hasattr(self.bridge, "get_remote_home"):
            return str(self.bridge.get_remote_home())
        return str(Path.home())

    def _run_cmd(
        self,
        argv: list[str],
        *,
        input_text: str | None = None,
        timeout: float = 10.0,
        cwd: str | None = None,
    ) -> subprocess.CompletedProcess[str]:
        if self._is_remote() and hasattr(self.bridge, "run_os_command"):
            return self.bridge.run_os_command(
                argv, input_text=input_text, timeout=timeout, cwd=cwd
            )
        return subprocess.run(
            argv,
            input=input_text,
            cwd=cwd,
            capture_output=True,
            text=True,
            timeout=timeout,
        )

    def _run_osascript(
        self, script: str, argv: list[str] | None = None, timeout: float = 15.0
    ) -> subprocess.CompletedProcess[str]:
        return self._run_cmd(
            ["/usr/bin/osascript", "-e", script, *(argv or [])],
            timeout=timeout,
        )

    def reset_turn_state(self) -> None:
        self._active_browser_in_turn = None
        self._browser_focused_via_open_app = None

    def get_tool_schemas(self) -> list[dict[str, Any]]:
        """Return OpenAI function-calling schemas for all 18 macOS tools."""
        return get_tool_schemas()

    def execute(self, name: str, arguments: dict[str, Any]) -> dict[str, Any]:
        handlers = {
            "open_app": self._open_app,
            "search_in_app": self._search_in_app,
            "quit_app": self._quit_app,
            "open_url": self._open_url,
            "web_search": self._web_search,
            "system_control": self._system_control,
            "find_files": self._find_files,
            "create_note": self._create_note,
            "list_ui_elements": self._list_ui_elements,
            "inspect_screen_ocr": self._inspect_screen_ocr,
            "scroll_view": self._scroll_view,
            "browser_control": self._browser_control,
            "window_control": self._window_control,
            "click_ui_element": self._click_ui_element,
            "keyboard_input": self._keyboard_input,
            "app_menu": self._app_menu,
            "run_applescript": self._run_applescript,
            "run_shell": self._run_shell,
        }
        handler = handlers.get(name)
        if handler is None:
            return {"ok": False, "error": f"Unknown tool: {name}"}
        try:
            return handler(**arguments)
        except TypeError as exc:
            return {"ok": False, "error": f"Invalid arguments for {name}: {exc}"}
        except Exception as exc:
            return {"ok": False, "error": f"Tool {name} failed: {exc}"}
