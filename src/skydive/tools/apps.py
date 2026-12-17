"""Application launching, in-app search, Spotlight file search, and Apple Notes tools."""

from __future__ import annotations

import html
import re
import time
from pathlib import Path
from typing import Any
from urllib.parse import quote_plus

from skydive.tools.common import (
    _BROWSER_APPS,
    _UI_NEXT_STEP_HINT,
    _norm_app_key,
    resolve_app_name,
)


class AppToolsMixin:
    def _open_app(self, app_name: str) -> dict[str, Any]:
        target = resolve_app_name(app_name)
        was_running = False
        if target in _BROWSER_APPS:
            try:
                pre_st = self.bridge.get_state()
                running = pre_st.get("running_apps", []) if isinstance(pre_st, dict) else []
                was_running = any(_norm_app_key(str(a)) == _norm_app_key(target) for a in running)
            except Exception:
                pass
        proc = self._run_cmd(["/usr/bin/open", "-a", target], timeout=10.0)
        if proc.returncode != 0:
            return {
                "ok": False,
                "error": proc.stderr.strip() or f"Could not open application '{target}'",
            }

        target_norm = _norm_app_key(target)
        deadline = time.monotonic() + 5.0
        state: dict[str, Any] = {}
        while time.monotonic() < deadline:
            state = self.bridge.get_state()
            if _norm_app_key(str(state.get("frontmost_app", ""))) == target_norm:
                break
            time.sleep(0.08)

        result: dict[str, Any] = {
            "ok": True,
            "opened": target,
            "frontmost_app": state.get("frontmost_app", ""),
            "window_title": state.get("window_title", ""),
        }

        try:
            tree: dict[str, Any] = {}
            for _ in range(3):
                tree = self.bridge.get_ui_tree(max_elements=40)
                if not tree.get("ok") or tree.get("elements"):
                    break
                time.sleep(0.15)
            if isinstance(tree, dict) and tree.get("ok") is True and tree.get("elements"):
                elements = self._store_ui_tree(tree)
                result["ui_elements_preview"] = self._format_ui_lines(elements, limit=35)
                result["next_step_hint"] = _UI_NEXT_STEP_HINT
        except Exception:
            pass

        if target in _BROWSER_APPS:
            self.last_browser = target
            if not was_running:
                self._active_browser_in_turn = target
            else:
                self._browser_focused_via_open_app = target

        return result

    def _search_in_app(self, app_name: str, query: str) -> dict[str, Any]:
        target = resolve_app_name(app_name)
        q = query.strip()
        if not q:
            return self._open_app(target)

        # Tier 1: Native macOS deep links / built-in search handlers (zero Accessibility required)
        if target == "App Store":
            open_res = self._open_app("App Store")
            if not open_res.get("ok"):
                return open_res
            time.sleep(0.2)
            url = f"itms-apps://?action=search&term={quote_plus(q)}"
            proc = self._run_cmd(["/usr/bin/open", url], timeout=10.0)
            if proc.returncode != 0:
                return {"ok": False, "app": "App Store", "error": proc.stderr.strip() or "Failed to open App Store search URL"}
            return {"ok": True, "app": "App Store", "query": q, "method": "deep_link"}

        if target == "Maps":
            url = f"maps://?q={quote_plus(q)}"
            proc = self._run_cmd(["/usr/bin/open", url], timeout=10.0)
            if proc.returncode != 0:
                return {"ok": False, "app": "Maps", "error": proc.stderr.strip() or "Failed to open Maps search URL"}
            return {"ok": True, "app": "Maps", "query": q, "method": "deep_link"}

        if target == "Dictionary":
            url = f"dict://{quote_plus(q)}"
            proc = self._run_cmd(["/usr/bin/open", url], timeout=10.0)
            if proc.returncode != 0:
                return {"ok": False, "app": "Dictionary", "error": proc.stderr.strip() or "Failed to open Dictionary URL"}
            return {"ok": True, "app": "Dictionary", "query": q, "method": "deep_link"}

        if target in _BROWSER_APPS:
            engine = "google"
            cleaned_q = q
            for eng, pat in (
                ("youtube", r"\b(?:on|in)\s+youtube(?:\.com)?\b"),
                ("github", r"\b(?:on|in)\s+github(?:\.com)?\b"),
                ("wikipedia", r"\b(?:on|in)\s+wikipedia(?:\.org)?\b"),
                ("duckduckgo", r"\b(?:on|in)\s+duckduckgo(?:\.com)?\b"),
            ):
                if re.search(pat, cleaned_q, flags=re.IGNORECASE):
                    engine = eng
                    cleaned_q = re.sub(pat, "", cleaned_q, flags=re.IGNORECASE).strip(" ,.-")
                    break
            return self._web_search(query=cleaned_q or q, engine=engine, browser=target)

        if target == "Finder":
            return self._find_files(query=q, reveal_first=True)

        # Tier 2: Universal Accessibility search field locator + shortcut fallback
        open_res = self._open_app(target)
        if not open_res.get("ok"):
            return open_res

        tree = self.bridge.get_ui_tree(max_elements=60)
        if not tree.get("ok"):
            return {
                "ok": False,
                "app": target,
                "opened": True,
                "error": tree.get("error", "accessibility_denied"),
                "hint": (
                    "Opened the app, but Accessibility permission is required to type into its search bar. "
                    "Enable Rex (and Rex Server) in System Settings -> Privacy & Security -> Accessibility."
                ),
            }

        elements = self._store_ui_tree(tree)

        search_el: dict[str, Any] | None = None
        for el in elements:
            if el.get("role") == "AXSearchField":
                search_el = el
                break
        if search_el is None:
            for el in elements:
                if el.get("role") in {"AXTextField", "AXComboBox"}:
                    haystack = f"{el.get('label', '')} {el.get('value', '')}".lower()
                    if any(tok in haystack for tok in ("search", "find", "filter", "jump", "ask")):
                        search_el = el
                        break

        if search_el is not None:
            click_res = self.bridge.click(
                int(search_el["x"]), int(search_el["y"]), pid=tree.get("pid")
            )
            if not click_res.get("ok"):
                return click_res
            time.sleep(0.1)
            self.bridge.press_hotkey("cmd+a")
            time.sleep(0.05)
            type_res = self.bridge.type_text(q, submit=True)
            return {
                "ok": bool(type_res.get("ok")),
                "app": target,
                "query": q,
                "method": "ui_search_field",
                "element": search_el.get("label") or search_el.get("role"),
            }

        norm = _norm_app_key(target)
        if norm in {"discord", "slack"}:
            shortcut = "cmd+k"
        elif norm in {"mail", "notes"}:
            shortcut = "cmd+option+f"
        else:
            shortcut = "cmd+f"

        hk_res = self.bridge.press_hotkey(shortcut)
        if not hk_res.get("ok"):
            return hk_res
        time.sleep(0.15)
        type_res = self.bridge.type_text(q, submit=True)
        return {
            "ok": bool(type_res.get("ok")),
            "app": target,
            "query": q,
            "method": f"hotkey_{shortcut}",
        }

    def _quit_app(self, app_name: str) -> dict[str, Any]:
        target = resolve_app_name(app_name)
        script = "on run argv\n  tell application (item 1 of argv) to quit\nend run"
        proc = self._run_osascript(script, [target], timeout=10.0)
        if proc.returncode != 0:
            return {"ok": False, "error": proc.stderr.strip() or f"Failed to quit '{target}'"}
        return {"ok": True, "quit": target}

    def _find_files(
        self, query: str, directory: str = "", reveal_first: bool = False
    ) -> dict[str, Any]:
        cmd = ["/usr/bin/mdfind"]
        if directory.strip():
            raw_dir = directory.strip()
            if self._is_remote():
                home = self._user_home().rstrip("/")
                if raw_dir == "~":
                    expanded = home
                elif raw_dir.startswith("~/"):
                    expanded = f"{home}/{raw_dir[2:]}"
                else:
                    expanded = raw_dir
            else:
                expanded = str(Path(raw_dir).expanduser())
                if not Path(expanded).exists():
                    return {"ok": False, "error": f"Directory does not exist: {expanded}"}
            cmd.extend(["-onlyin", expanded])
        cmd.extend(["-name", query])
        proc = self._run_cmd(cmd, timeout=10.0)
        if proc.returncode != 0:
            return {"ok": False, "error": proc.stderr.strip()}
        matches = [line.strip() for line in proc.stdout.splitlines() if line.strip()][:20]
        revealed = None
        if reveal_first and matches:
            first = matches[0]
            if self._is_remote():
                is_file = self._run_cmd(["/bin/test", "-f", first], timeout=5.0).returncode == 0
            else:
                is_file = Path(first).is_file()
            open_cmd = ["/usr/bin/open", "-R", first] if is_file else ["/usr/bin/open", first]
            self._run_cmd(open_cmd, timeout=5.0)
            revealed = first
        return {"ok": True, "count": len(matches), "matches": matches, "revealed": revealed}

    def _create_note(self, title: str, body: str) -> dict[str, Any]:
        safe_title = html.escape(title)
        safe_body = html.escape(body).replace("\n", "<br>")
        html_content = f"<h1>{safe_title}</h1><p>{safe_body}</p>"
        script = (
            "on run argv\n"
            "  set noteHtml to item 1 of argv\n"
            '  tell application "Notes"\n'
            "    activate\n"
            '    make new note at folder "Notes" with properties {body:noteHtml}\n'
            "  end tell\n"
            "end run"
        )
        proc = self._run_osascript(script, [html_content], timeout=15.0)
        if proc.returncode != 0:
            return {"ok": False, "error": proc.stderr.strip() or "Failed to create Apple Note"}
        return {"ok": True, "title": title}

    def _app_menu(
        self,
        action: str,
        path: str = "",
        app_name: str = "",
        query: str = "",
    ) -> dict[str, Any]:
        act = action.strip().lower()
        target_pid: int | None = None
        if app_name.strip():
            target = resolve_app_name(app_name)
            try:
                st = self.bridge.get_state()
                for entry in st.get("running_app_list", []) or []:
                    if isinstance(entry, dict) and _norm_app_key(str(entry.get("name", ""))) == _norm_app_key(target):
                        raw_p = entry.get("pid")
                        if isinstance(raw_p, int) and raw_p > 0:
                            target_pid = raw_p
                            break
            except Exception:
                target_pid = None
            if target_pid is None:
                open_res = self._open_app(target)
                if not open_res.get("ok"):
                    return open_res
                try:
                    st2 = self.bridge.get_state()
                    for entry in st2.get("running_app_list", []) or []:
                        if isinstance(entry, dict) and _norm_app_key(str(entry.get("name", ""))) == _norm_app_key(target):
                            raw_p = entry.get("pid")
                            if isinstance(raw_p, int) and raw_p > 0:
                                target_pid = raw_p
                                break
                except Exception:
                    pass

        if act == "list":
            res = self.bridge.list_menu_items(pid=target_pid, query=query)
            if not isinstance(res, dict) or not res.get("ok"):
                return res if isinstance(res, dict) else {"ok": False, "error": "menu_list_failed"}
            items = res.get("items", []) or []
            lines = [
                f"{it['path']} ({it['shortcut']})" if it.get("shortcut") else str(it.get("path", ""))
                for it in items[:45]
            ]
            out = dict(res)
            out["menu_items_summary"] = "\n".join(lines)
            return out

        if act == "click":
            cleaned_path = path.strip()
            if not cleaned_path:
                return {"ok": False, "error": "Missing menu item path for app_menu(action='click')"}
            prev_app = self.ui_cache_app
            prev_window = self.ui_cache_window_title
            prev_elements = list(self.ui_cache.values())
            if not prev_app:
                try:
                    pre_st = self.bridge.get_state()
                    if isinstance(pre_st, dict):
                        prev_app = str(pre_st.get("frontmost_app", ""))
                        prev_window = str(pre_st.get("window_title", ""))
                except Exception:
                    pass

            res = self.bridge.click_menu_item(path=cleaned_path, pid=target_pid)
            if not isinstance(res, dict) or not res.get("ok"):
                return res if isinstance(res, dict) else {"ok": False, "error": "menu_click_failed"}

            post_obs = self._observe_ui_after_action(
                prev_app,
                prev_window,
                prev_elements,
                settle_sec=0.25,
                target_pid=res.get("pid") or target_pid,
            )
            out = dict(res)
            out.update(post_obs)
            return out

        return {"ok": False, "error": f"Unknown app_menu action: {action}"}
