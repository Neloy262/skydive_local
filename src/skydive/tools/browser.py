"""Browser navigation, search, and tab control tools."""

from __future__ import annotations

import subprocess
import time
from typing import Any
from urllib.parse import quote_plus, urlparse

from skydive.tools.common import (
    _BROWSER_APPS,
    _CHROMIUM_BROWSER_ALLOWLIST,
    _SEARCH_ENGINES,
    _UI_NEXT_STEP_HINT,
    _is_blank_or_same_host_tab,
    _norm_app_key,
    resolve_app_name,
)


class BrowserToolsMixin:
    def _navigate_existing_browser_tab(self, browser: str, url: str) -> bool:
        """Navigate the active tab of an already-opened browser in-place to avoid duplicate tabs."""
        if browser == "Safari":
            script = (
                "on run argv\n"
                '  tell application "Safari"\n'
                "    activate\n"
                "    if (count of windows) > 0 then\n"
                "      set URL of current tab of front window to (item 1 of argv)\n"
                "    else\n"
                "      make new document with properties {URL:(item 1 of argv)}\n"
                "    end if\n"
                "  end tell\n"
                "end run"
            )
            try:
                proc = self._run_osascript(script, [url], timeout=2.5)
                return proc.returncode == 0
            except (subprocess.TimeoutExpired, OSError):
                return False

        if browser in _CHROMIUM_BROWSER_ALLOWLIST:
            # Literal allowlisted browser name is required so AppleScript resolves Chromium's `active tab` dictionary at compile time.
            script = (
                "on run argv\n"
                "  set targetUrl to item 1 of argv\n"
                f'  tell application "{browser}"\n'
                "    activate\n"
                "    if (count of windows) > 0 then\n"
                "      set URL of active tab of front window to targetUrl\n"
                "    else\n"
                "      open location targetUrl\n"
                "    end if\n"
                "  end tell\n"
                "end run"
            )
            try:
                proc = self._run_osascript(script, [url], timeout=3.0)
                if proc.returncode == 0:
                    return True
            except (subprocess.TimeoutExpired, OSError):
                pass

        # Accessibility fallback (works without macOS Automation permission for AppleScript): Cmd+L -> type URL + Enter
        browser_pid: int | None = None
        try:
            st = self.bridge.get_state()
            if isinstance(st, dict):
                if _norm_app_key(str(st.get("frontmost_app", ""))) == _norm_app_key(browser):
                    raw_p = st.get("pid")
                    if isinstance(raw_p, int) and raw_p > 0:
                        browser_pid = raw_p
                if browser_pid is None:
                    for entry in st.get("running_app_list", []) or []:
                        if (
                            isinstance(entry, dict)
                            and _norm_app_key(str(entry.get("name", ""))) == _norm_app_key(browser)
                        ):
                            raw_p = entry.get("pid")
                            if isinstance(raw_p, int) and raw_p > 0:
                                browser_pid = raw_p
                                break
        except Exception:
            browser_pid = None

        if isinstance(browser_pid, int) and browser_pid > 0:
            hk = self.bridge.press_hotkey("cmd+l", pid=browser_pid)
            if isinstance(hk, dict) and hk.get("ok") is True:
                time.sleep(0.08)
                ty = self.bridge.type_text(url, submit=True, pid=browser_pid)
                return isinstance(ty, dict) and ty.get("ok") is True

        return False

    def _wait_for_web_page_elements(self, url: str, browser: str) -> dict[str, Any]:
        """Adaptively poll browser focus + DOM/AXWebArea population and return UI preview info."""
        if browser:
            target_norm = _norm_app_key(browser)
            deadline = time.monotonic() + 4.0
            while time.monotonic() < deadline:
                try:
                    state = self.bridge.get_state()
                except Exception:
                    break
                if _norm_app_key(str(state.get("frontmost_app", ""))) == target_norm:
                    break
                time.sleep(0.08)

        low_url = url.lower()
        is_youtube = "youtube.com" in low_url
        is_local = "127.0.0.1" in low_url or "localhost" in low_url
        initial_wait = 0.45 if is_youtube else (0.15 if is_local else 0.25)
        time.sleep(initial_wait)

        expected_host = (urlparse(url).hostname or "").lower().removeprefix("www.")
        tree: dict[str, Any] = {}
        for attempt in range(10):
            try:
                tree = self.bridge.get_ui_tree(max_elements=55)
            except Exception:
                break
            if not tree.get("ok"):
                break
            tree_url = str(tree.get("web_url", "")).strip()
            actual_host = (urlparse(tree_url).hostname or "").lower().removeprefix("www.")
            if (
                expected_host
                and actual_host
                and expected_host != actual_host
                and expected_host not in actual_host
                and actual_host not in expected_host
            ):
                time.sleep(0.25)
                continue
            elements = tree.get("elements", [])
            link_count = sum(1 for el in elements if el.get("role") == "AXLink")
            if is_local and len(elements) >= 1:
                break
            if is_youtube:
                has_watch = any(
                    "youtube.com/watch" in str(el.get("url", "")).lower()
                    or str(el.get("url", "")).lower().startswith("/watch?v=")
                    for el in elements
                )
                if has_watch or link_count >= 3 or (attempt >= 3 and len(elements) >= 6):
                    break
            elif link_count >= 3 or (attempt >= 2 and len(elements) >= 6):
                break
            time.sleep(0.25)

        extra: dict[str, Any] = {}
        if isinstance(tree, dict) and tree.get("ok") is True:
            elements = self._store_ui_tree(tree)
            if elements:
                extra["window_title"] = tree.get("window_title", "")
                extra["element_count"] = len(elements)
                extra["ui_elements_preview"] = self._format_ui_lines(elements, limit=40)
                extra["next_step_hint"] = _UI_NEXT_STEP_HINT
            else:
                extra["ui_elements_empty"] = True
                extra["next_step_hint"] = (
                    "Page has 0 Accessibility elements (custom canvas/WebGL). "
                    "Call inspect_screen_ocr() to detect clickable text on screen, then click_ui_element."
                )
        elif isinstance(tree, dict) and tree.get("error") == "accessibility_denied":
            extra["accessibility_warning"] = (
                "Page opened, but clicking links/videos on the page requires enabling Rex "
                "(and Rex Server) in System Settings -> Privacy & Security -> Accessibility."
            )
        return extra

    def _open_url(self, url: str, browser: str = "") -> dict[str, Any]:
        normalized = url.strip()
        if not normalized.lower().startswith(("http://", "https://")):
            normalized = f"https://{normalized}"
        resolved_browser = resolve_app_name(browser) if browser.strip() else ""
        if not resolved_browser and self.last_browser:
            try:
                st = self.bridge.get_state()
                running = st.get("running_apps", []) if isinstance(st, dict) else []
                if any(_norm_app_key(str(a)) == _norm_app_key(self.last_browser) for a in running):
                    resolved_browser = self.last_browser
            except Exception:
                pass
        if resolved_browser and resolved_browser in _BROWSER_APPS:
            self.last_browser = resolved_browser

        reused_tab = False
        should_reuse = False
        reuse_target = ""
        if self._active_browser_in_turn is not None:
            reuse_target = resolved_browser or self._active_browser_in_turn
            should_reuse = reuse_target != "default"
        elif self._browser_focused_via_open_app and (
            not resolved_browser or resolved_browser == self._browser_focused_via_open_app
        ):
            if _is_blank_or_same_host_tab(self.ui_cache_web_url, normalized):
                reuse_target = self._browser_focused_via_open_app
                should_reuse = True

        if should_reuse:
            reused_tab = self._navigate_existing_browser_tab(reuse_target, normalized)
            if reused_tab:
                resolved_browser = reuse_target
                self._active_browser_in_turn = reuse_target

        if not reused_tab:
            cmd = ["/usr/bin/open"]
            if resolved_browser:
                cmd.extend(["-a", resolved_browser])
            cmd.append(normalized)
            proc = self._run_cmd(cmd, timeout=10.0)
            if proc.returncode != 0:
                return {"ok": False, "error": proc.stderr.strip() or f"Failed to open URL '{normalized}'"}
            self._active_browser_in_turn = resolved_browser or "default"

        res: dict[str, Any] = {
            "ok": True,
            "url": normalized,
            "browser": resolved_browser or "default",
            "reused_tab": reused_tab,
        }
        res.update(self._wait_for_web_page_elements(normalized, resolved_browser))
        return res

    def _web_search(self, query: str, engine: str = "google", browser: str = "") -> dict[str, Any]:
        eng = (engine or "google").lower().strip() or "google"
        template = _SEARCH_ENGINES.get(eng)
        if template is None:
            return {
                "ok": False,
                "error": f"Unknown search engine '{engine}'. Valid engines: {', '.join(sorted(_SEARCH_ENGINES))}.",
            }
        url = template.format(q=quote_plus(query.strip()))
        res = self._open_url(url, browser=browser)
        res["engine"] = eng
        res["query"] = query
        return res

    def _browser_control(self, action: str, browser: str = "") -> dict[str, Any]:
        act = action.strip().lower()
        target_browser = resolve_app_name(browser) if browser.strip() else ""
        if not target_browser:
            try:
                state = self.bridge.get_state()
                front = resolve_app_name(str(state.get("frontmost_app", "")))
                if front in _BROWSER_APPS:
                    target_browser = front
            except Exception:
                pass
        if not target_browser and self._active_browser_in_turn and self._active_browser_in_turn != "default":
            target_browser = self._active_browser_in_turn
        if not target_browser and self.last_browser:
            target_browser = self.last_browser
        if not target_browser:
            target_browser = "Safari"

        if act == "get_current_tab":
            # Fast Accessibility path: read web_url directly from AXWebArea (zero AppleEvents prompt!)
            try:
                st = self.bridge.get_state()
                browser_pid: int | None = None
                if isinstance(st, dict):
                    if _norm_app_key(str(st.get("frontmost_app", ""))) == _norm_app_key(target_browser):
                        raw_p = st.get("pid")
                        if isinstance(raw_p, int) and raw_p > 0:
                            browser_pid = raw_p
                    if browser_pid is None:
                        for entry in st.get("running_app_list", []) or []:
                            if isinstance(entry, dict) and _norm_app_key(str(entry.get("name", ""))) == _norm_app_key(target_browser):
                                raw_p = entry.get("pid")
                                if isinstance(raw_p, int) and raw_p > 0:
                                    browser_pid = raw_p
                                    break
                if browser_pid is not None:
                    ax_tree = self.bridge.get_ui_tree(pid=browser_pid, max_elements=10)
                    ax_url = str(ax_tree.get("web_url", "")).strip() if isinstance(ax_tree, dict) else ""
                    if ax_url.startswith(("http://", "https://")):
                        return {
                            "ok": True,
                            "action": act,
                            "browser": target_browser,
                            "url": ax_url,
                            "title": str(ax_tree.get("window_title", "")),
                        }
            except Exception:
                pass

            if target_browser == "Safari":
                script = (
                    "on run argv\n"
                    '  tell application "Safari"\n'
                    "    if (count of windows) > 0 then\n"
                    "      set t to current tab of front window\n"
                    "      return (URL of t) & linefeed & (name of t)\n"
                    "    else\n"
                    '      return ""\n'
                    "    end if\n"
                    "  end tell\n"
                    "end run"
                )
                proc = self._run_osascript(script, [], timeout=5.0)
            elif target_browser in _CHROMIUM_BROWSER_ALLOWLIST:
                script = (
                    "on run argv\n"
                    f'  tell application "{target_browser}"\n'
                    "    if (count of windows) > 0 then\n"
                    "      set t to active tab of front window\n"
                    "      return (URL of t) & linefeed & (title of t)\n"
                    "    else\n"
                    '      return ""\n'
                    "    end if\n"
                    "  end tell\n"
                    "end run"
                )
                proc = self._run_osascript(script, [], timeout=5.0)
            else:
                return {
                    "ok": False,
                    "browser": target_browser,
                    "error": f"Unsupported browser for AppleScript tab inspection: {target_browser}",
                }
            if proc.returncode != 0:
                return {
                    "ok": False,
                    "browser": target_browser,
                    "error": proc.stderr.strip() or f"Failed to read active tab from {target_browser}",
                }
            lines = proc.stdout.splitlines()
            tab_url = lines[0].strip() if len(lines) >= 1 else ""
            tab_title = lines[1].strip() if len(lines) >= 2 else ""
            return {
                "ok": True,
                "action": act,
                "browser": target_browser,
                "url": tab_url,
                "title": tab_title,
            }

        hotkey_map = {
            "back": "cmd+[",
            "forward": "cmd+]",
            "reload": "cmd+r",
            "new_tab": "cmd+t",
            "close_tab": "cmd+w",
            "next_tab": "ctrl+tab",
            "prev_tab": "ctrl+shift+tab",
        }
        shortcut = hotkey_map.get(act)
        if not shortcut:
            return {"ok": False, "error": f"Unknown browser_control action: {action}"}

        if browser.strip():
            try:
                cur_state = self.bridge.get_state()
                if _norm_app_key(str(cur_state.get("frontmost_app", ""))) != _norm_app_key(target_browser):
                    self._open_app(target_browser)
            except Exception:
                pass

        prev_app = self.ui_cache_app
        prev_window = self.ui_cache_window_title
        prev_elements = list(self.ui_cache.values())
        if not prev_app:
            try:
                pre_state = self.bridge.get_state()
                if isinstance(pre_state, dict):
                    prev_app = str(pre_state.get("frontmost_app", ""))
                    prev_window = str(pre_state.get("window_title", ""))
            except Exception:
                pass

        hk_res = self.bridge.press_hotkey(shortcut)
        if not hk_res.get("ok"):
            return hk_res
        if act == "new_tab" and target_browser:
            self._active_browser_in_turn = target_browser
            time.sleep(0.20)
            self._clear_ui_cache()
            return {
                "ok": True,
                "action": act,
                "browser": target_browser,
                "hotkey": shortcut,
                "next_step_hint": (
                    "New blank browser tab is open. Call web_search(query=..., engine=..., browser=...) "
                    "or open_url(url=..., browser=...) now to open the requested website or search."
                ),
            }

        post_obs = self._observe_ui_after_action(
            prev_app,
            prev_window,
            prev_elements,
            settle_sec=0.25,
        )
        out = {
            "ok": True,
            "action": act,
            "browser": target_browser,
            "hotkey": shortcut,
        }
        out.update(post_obs)
        return out
