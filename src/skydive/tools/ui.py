"""Accessibility UI tree, Vision OCR fallback, clicking, scrolling, window tiling, and keyboard tools."""

from __future__ import annotations

import re
import time
from typing import Any

from skydive.safety import strip_chatml_tokens
from skydive.tools.common import (
    _BROWSER_APPS,
    _INPUT_UI_ROLES,
    _POST_ACTION_NEXT_STEP_HINT,
    _STATEFUL_NO_CHANGE_LABELS,
    _TERMINAL_APPS,
    _UI_NEXT_STEP_HINT,
    _norm_app_key,
    _normalize_url_for_compare,
    resolve_app_name,
)


def _filter_elements_by_query(elements: list[dict[str, Any]], query: str) -> list[dict[str, Any]]:
    raw = query.strip().lower()
    if not raw:
        return elements
    tokens = [tok for tok in raw.split() if tok]
    if not tokens:
        return elements

    def _haystack(el: dict[str, Any]) -> str:
        return (
            f"{el.get('label', '')} {el.get('value', '')} "
            f"{el.get('url', '')} {el.get('role', '')}"
        ).lower()

    all_hits = [el for el in elements if all(tok in _haystack(el) for tok in tokens)]
    if all_hits:
        return all_hits
    return [el for el in elements if any(tok in _haystack(el) for tok in tokens)]


class UIToolsMixin:
    def _clear_ui_cache(self, clear_session_targets: bool = False) -> None:
        self.ui_cache.clear()
        self.ui_cache_pid = None
        self.ui_cache_app = ""
        self.ui_cache_window_title = ""
        self.ui_cache_web_url = ""
        self.ui_cache_timestamp = 0.0
        if clear_session_targets:
            self.last_target_app = ""
            self.last_target_pid = None
            self.last_browser = ""

    def _store_ui_tree(self, tree: dict[str, Any]) -> list[dict[str, Any]]:
        if not (
            isinstance(tree, dict)
            and tree.get("ok") is True
            and isinstance(tree.get("elements"), list)
        ):
            return []
        elements = tree["elements"]
        self.ui_cache = {int(el["id"]): el for el in elements}
        raw_pid = tree.get("pid")
        self.ui_cache_pid = raw_pid if isinstance(raw_pid, int) else None
        self.ui_cache_app = str(tree.get("app", ""))
        self.ui_cache_window_title = str(tree.get("window_title", ""))
        self.ui_cache_web_url = str(tree.get("web_url") or "").strip()
        self.ui_cache_timestamp = time.monotonic()
        if self.ui_cache_app and self.ui_cache_app not in _TERMINAL_APPS:
            self.last_target_app = self.ui_cache_app
            if self.ui_cache_pid is not None:
                self.last_target_pid = self.ui_cache_pid
            resolved = resolve_app_name(self.ui_cache_app)
            if resolved in _BROWSER_APPS:
                self.last_browser = resolved
        return elements

    def get_valid_cached_ui_preview(
        self,
        current_state: dict[str, Any],
        max_age_sec: float = 45.0,
        limit: int = 25,
    ) -> str | None:
        if not self.ui_cache or not isinstance(current_state, dict):
            return None
        if (time.monotonic() - self.ui_cache_timestamp) > max_age_sec:
            self._clear_ui_cache()
            return None

        curr_pid = current_state.get("pid")
        curr_app = str(current_state.get("frontmost_app", ""))
        curr_win = str(current_state.get("window_title", ""))
        running_apps = current_state.get("running_apps", [])

        # If the user is speaking/typing from their terminal (e.g. Rex/Terminal), keep the last GUI app's cache alive!
        if curr_app in _TERMINAL_APPS and self.ui_cache_app and self.ui_cache_app not in _TERMINAL_APPS:
            if not running_apps or any(
                _norm_app_key(str(a)) == _norm_app_key(self.ui_cache_app) for a in running_apps
            ):
                return self._format_ui_lines(list(self.ui_cache.values()), limit=limit)

        pid_mismatch = (
            self.ui_cache_pid is not None
            and isinstance(curr_pid, int)
            and curr_pid != self.ui_cache_pid
        )
        app_mismatch = bool(
            self.ui_cache_app
            and curr_app
            and _norm_app_key(curr_app) != _norm_app_key(self.ui_cache_app)
        )
        win_mismatch = self.ui_cache_window_title != curr_win

        if pid_mismatch or app_mismatch or win_mismatch:
            self._clear_ui_cache()
            return None

        return self._format_ui_lines(list(self.ui_cache.values()), limit=limit)

    def _format_ui_lines(self, elements: list[dict[str, Any]], limit: int = 60) -> str:
        lines = []
        for el in elements[:limit]:
            role = strip_chatml_tokens(str(el.get("role", "")))
            label = strip_chatml_tokens(str(el.get("label") or ""))
            val = strip_chatml_tokens(str(el.get("value") or ""))
            el_url = str(el.get("url") or "").lower()
            tag = ""
            if role == "AXLink":
                if "youtube.com/watch" in el_url or el_url.startswith("/watch?v="):
                    tag = " [VIDEO]"
                elif (
                    any(
                        tok in el_url
                        for tok in (
                            "youtube.com/@",
                            "youtube.com/channel/",
                            "youtube.com/user/",
                            "youtube.com/c/",
                        )
                    )
                    or ("@" in label and ("subscriber" in label.lower() or "follower" in label.lower()))
                ):
                    tag = " [channel-profile, NOT a video]"
                elif "youtube.com/shorts/" in el_url:
                    tag = " [SHORT]"
            desc = f'"{label}"' if label else ""
            if role == "AXCheckBox" and val in {"0", "1"}:
                state_flag = " [checked]" if val == "1" else " [unchecked]"
            else:
                state_flag = ""
                if val and val != label:
                    desc = f'{desc} value="{val}"'.strip()
            flags: list[str] = []
            if state_flag:
                flags.append(state_flag.strip())
            if el.get("enabled") is False:
                flags.append("[disabled]")
            if el.get("selected") is True:
                flags.append("[selected]")
            if el.get("focused") is True:
                flags.append("[focused]")
            flag_str = f" {' '.join(flags)}" if flags else ""
            lines.append(f"[{el['id']}] {role}{tag}{flag_str} {desc}".strip())
        return "\n".join(lines)

    def _observe_ui_after_action(
        self,
        prev_app: str,
        prev_window: str,
        prev_elements: list[dict[str, Any]],
        settle_sec: float,
        clicked_role: str = "",
        clicked_label: str = "",
        target_pid: int | None = None,
        is_scroll: bool = False,
        is_hotkey: bool = False,
    ) -> dict[str, Any]:
        time.sleep(settle_sec)
        try:
            raw_state = self.bridge.get_state()
            state = raw_state if isinstance(raw_state, dict) else {}
        except Exception:
            state = {}

        try:
            if target_pid is not None and str(state.get("frontmost_app", "")) in _TERMINAL_APPS:
                tree = self.bridge.get_ui_tree(pid=target_pid, max_elements=50)
            else:
                tree = self.bridge.get_ui_tree(max_elements=50)
        except Exception:
            tree = {}

        tree_valid = (
            isinstance(tree, dict)
            and tree.get("ok") is True
            and isinstance(tree.get("elements"), list)
        )
        new_app = str(state.get("frontmost_app", ""))
        new_window = str(
            (tree.get("window_title") if tree_valid else "") or state.get("window_title", "")
        )
        app_changed = bool(
            prev_app and new_app and _norm_app_key(prev_app) != _norm_app_key(new_app)
        )
        window_changed = bool(prev_window != new_window and (prev_window or new_window))

        diff: dict[str, Any] = {}
        out_extra: dict[str, Any] = {
            "frontmost_app": new_app,
            "window_title": new_window,
        }

        if tree_valid:
            new_elements = self._store_ui_tree(tree)
            prev_sigs = {
                (str(e.get("role", "")), str(e.get("label", "")), str(e.get("value", "")))
                for e in prev_elements
            }
            changed_els = [
                el
                for el in new_elements
                if (str(el.get("role", "")), str(el.get("label", "")), str(el.get("value", "")))
                not in prev_sigs
            ]
            state_changed = (
                app_changed
                or window_changed
                or (len(changed_els) > 0 if prev_elements else len(new_elements) > 0)
            )
            diff["state_changed"] = state_changed
            if app_changed:
                diff["app_transition"] = f"{prev_app} -> {new_app}"
            if window_changed:
                diff["window_transition"] = f"{prev_window} -> {new_window}"
            if changed_els:
                diff["new_or_updated_elements"] = self._format_ui_lines(
                    changed_els, limit=8
                ).splitlines()
            is_stateful_op = clicked_label.strip().lower() in _STATEFUL_NO_CHANGE_LABELS
            if not state_changed:
                if is_scroll:
                    diff["notice"] = (
                        "Scrolled view; target element may still be below or newly in view. "
                        "Check ui_elements_preview or scroll_view again."
                    )
                elif is_hotkey:
                    diff["notice"] = "Keyboard shortcut executed."
                elif clicked_role == "AXStaticText":
                    diff["notice"] = "Clicked non-interactive AXStaticText (not a button or link)."
                elif clicked_role in _INPUT_UI_ROLES:
                    diff["notice"] = (
                        "Input field clicked/focused, and no text has been typed yet. "
                        "If the user asked to type or search, call keyboard_input(text=..., press_enter=...) now."
                    )
                elif is_stateful_op:
                    diff["notice"] = (
                        "No visible UI or window change detected after pressing this stateful button — "
                        "proceed directly to the next requested step."
                    )
                else:
                    diff["notice"] = (
                        "No visible UI or window change detected after this action. "
                        "Do NOT assume it succeeded — try click_ui_element with double_click=True "
                        "or click an alternative matching element from ui_elements_preview."
                    )
            out_extra["ui_diff"] = diff
            if new_elements:
                out_extra["ui_elements_preview"] = self._format_ui_lines(new_elements, limit=35)
                if is_scroll:
                    out_extra["next_step_hint"] = (
                        "Scrolled view. Only click if the actual AXButton/AXLink/AXTextField you want is listed above "
                        "(do NOT click AXStaticText descriptions); otherwise call scroll_view again."
                    )
                elif not state_changed:
                    if is_hotkey:
                        out_extra["next_step_hint"] = (
                            "Keyboard shortcut executed. Proceed directly to the next requested step "
                            "(e.g. copy via keyboard_input(hotkey='cmd+c') or click the next control) before replying."
                        )
                    elif clicked_role == "AXStaticText":
                        out_extra["next_step_hint"] = (
                            "You clicked non-interactive AXStaticText, not an AXButton/AXLink. "
                            "If your target button/link is not listed in ui_elements_preview yet, "
                            "call scroll_view(direction='down') to reveal it."
                        )
                    elif clicked_role in _INPUT_UI_ROLES:
                        out_extra["next_step_hint"] = (
                            "Input field is now focused. Call click_ui_element(target_label=..., element_id=..., text=..., press_enter=...) "
                            "or keyboard_input(text=..., press_enter=...) now to type the requested text."
                        )
                    elif is_stateful_op:
                        out_extra["next_step_hint"] = (
                            "Stateful button pressed. Proceed directly to the next requested button/step."
                        )
                    else:
                        out_extra["next_step_hint"] = (
                            "NOTE: Single-clicking that element caused NO visible UI or window change. "
                            "If it is a folder, sidebar item, or link that should open something, retry click_ui_element "
                            "with double_click=True or click an alternative Open/Link element from ui_elements_preview."
                        )
                else:
                    new_inputs = (
                        [el for el in changed_els if el.get("role") in _INPUT_UI_ROLES]
                        if clicked_role not in _INPUT_UI_ROLES
                        else []
                    )
                    if new_inputs:
                        first_in = new_inputs[0]
                        in_lbl = str(first_in.get("label") or first_in.get("role") or "")
                        in_val = str(first_in.get("value") or "").strip()
                        val_note = (
                            f' (currently pre-filled with "{in_val}" — overwrite it BEFORE clicking Save/Submit)'
                            if in_val
                            else ""
                        )
                        out_extra["next_step_hint"] = (
                            f'A new input field just appeared: [{first_in["id"]}] {first_in.get("role", "")} "{in_lbl}"{val_note}. '
                            "Nothing has been typed into it yet — if the user asked to type text or a URL into it, "
                            f'call click_ui_element(target_label="{in_lbl}", element_id={first_in["id"]}, text=..., press_enter=...) '
                            "now before replying."
                        )
                    else:
                        out_extra["next_step_hint"] = _POST_ACTION_NEXT_STEP_HINT
        else:
            state_changed = app_changed or window_changed
            diff["state_changed"] = state_changed
            if app_changed:
                diff["app_transition"] = f"{prev_app} -> {new_app}"
            if window_changed:
                diff["window_transition"] = f"{prev_window} -> {new_window}"
            out_extra["ui_diff"] = diff

        return out_extra

    def _list_ui_elements(self, app_name: str = "", query: str = "") -> dict[str, Any]:
        if app_name.strip():
            target = resolve_app_name(app_name)
            state = self.bridge.get_state()
            if _norm_app_key(str(state.get("frontmost_app", ""))) != _norm_app_key(target):
                open_res = self._open_app(target)
                if not open_res.get("ok"):
                    return open_res

        cleaned_query = query.strip()
        if cleaned_query:
            try:
                tree = self.bridge.get_ui_tree(max_elements=60, query=cleaned_query)
            except TypeError:
                tree = self.bridge.get_ui_tree(max_elements=60)
        else:
            tree = self.bridge.get_ui_tree(max_elements=60)

        if not isinstance(tree, dict) or not tree.get("ok"):
            return tree

        elements = self._store_ui_tree(tree)
        if cleaned_query and elements and "query" not in tree:
            elements = _filter_elements_by_query(elements, cleaned_query)
            if elements:
                self._store_ui_tree({**tree, "elements": elements})
            else:
                self.ui_cache.clear()

        # Automatic Vision OCR fallback when AX tree is empty or query yielded 0 AX elements
        if not elements:
            try:
                ocr = self.bridge.ocr_screen(max_items=60)
            except Exception:
                ocr = {}
            if isinstance(ocr, dict) and ocr.get("ok") is True and isinstance(ocr.get("elements"), list) and ocr["elements"]:
                ocr_elements = list(ocr["elements"])
                if cleaned_query:
                    matched_ocr = _filter_elements_by_query(ocr_elements, cleaned_query)
                else:
                    matched_ocr = ocr_elements
                if matched_ocr:
                    stored = self._store_ui_tree({**ocr, "elements": matched_ocr})
                    out_ocr: dict[str, Any] = {
                        "ok": True,
                        "app": ocr.get("app", tree.get("app", "")),
                        "window_title": ocr.get("window_title", tree.get("window_title", "")),
                        "count": len(stored),
                        "source": "vision_ocr_fallback",
                        "elements_summary": self._format_ui_lines(stored, limit=60),
                        "next_step_hint": _UI_NEXT_STEP_HINT,
                    }
                    if cleaned_query:
                        out_ocr["query"] = cleaned_query
                    return out_ocr

        out: dict[str, Any] = {
            "ok": True,
            "app": tree.get("app", ""),
            "window_title": tree.get("window_title", ""),
            "count": len(elements),
            "elements_summary": self._format_ui_lines(elements, limit=60),
            "next_step_hint": _UI_NEXT_STEP_HINT,
        }
        if cleaned_query:
            out["query"] = cleaned_query
        return out

    def _inspect_screen_ocr(self) -> dict[str, Any]:
        ocr = self.bridge.ocr_screen(max_items=60)
        if not isinstance(ocr, dict) or not ocr.get("ok"):
            return ocr if isinstance(ocr, dict) else {"ok": False, "error": "ocr_failed"}

        elements = self._store_ui_tree(ocr)
        return {
            "ok": True,
            "app": ocr.get("app", ""),
            "window_title": ocr.get("window_title", ""),
            "count": len(elements),
            "elements_summary": self._format_ui_lines(elements, limit=60),
            "next_step_hint": _UI_NEXT_STEP_HINT,
        }

    def _scroll_view(self, direction: str = "down", amount: int = 6) -> dict[str, Any]:
        dir_norm = direction.strip().lower()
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

        res = self.bridge.scroll(
            direction=dir_norm,
            amount=int(amount),
            pid=self.ui_cache_pid,
        )
        if not isinstance(res, dict) or not res.get("ok"):
            return res if isinstance(res, dict) else {"ok": False, "error": "scroll_failed"}

        post_obs = self._observe_ui_after_action(
            prev_app,
            prev_window,
            prev_elements,
            settle_sec=0.20,
            is_scroll=True,
        )
        out: dict[str, Any] = {
            "ok": True,
            "direction": dir_norm,
            "amount": int(amount),
        }
        out.update(post_obs)
        return out

    def _window_control(self, action: str, app_name: str = "", window_title: str = "") -> dict[str, Any]:
        act = action.strip().lower()
        valid_actions = {
            "list_windows",
            "list",
            "focus_window",
            "focus",
            "left_half",
            "right_half",
            "top_half",
            "bottom_half",
            "maximize",
            "center",
            "minimize",
            "fullscreen",
            "restore",
        }
        if act not in valid_actions:
            return {
                "ok": False,
                "error": (
                    f"Unsupported window_control action '{action}'. "
                    "Allowed: list_windows, focus_window, left_half, right_half, top_half, "
                    "bottom_half, maximize, center, minimize, fullscreen, restore. "
                    "To open a new window or run an app command, use app_menu or keyboard_input (e.g. cmd+n)."
                ),
            }
        target_pid: int | None = None
        front_app = ""

        if act in {"list_windows", "list"}:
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
                    return {"ok": True, "action": "list", "windows": [], "count": 0}
            return self.bridge.list_windows(pid=target_pid)

        if act in {"focus_window", "focus"} or (act == "restore" and bool(window_title.strip())):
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
                if target_pid is None and not window_title.strip():
                    open_res = self._open_app(target)
                    if not open_res.get("ok"):
                        return open_res
                    return {"ok": True, "action": "focus", "app": target}
            return self.bridge.focus_window(title=window_title, pid=target_pid)

        if app_name.strip():
            target = resolve_app_name(app_name)
            try:
                cur_state = self.bridge.get_state()
                front_app = str(cur_state.get("frontmost_app", ""))
                if _norm_app_key(front_app) != _norm_app_key(target):
                    open_res = self._open_app(target)
                    if not open_res.get("ok"):
                        return open_res
            except Exception:
                self._open_app(target)

        try:
            state = self.bridge.get_state()
            if isinstance(state, dict):
                front_app = str(state.get("frontmost_app", front_app))
                raw_pid = state.get("pid")
                if isinstance(raw_pid, int) and raw_pid > 0:
                    target_pid = raw_pid
        except Exception:
            pass

        res = self.bridge.manage_window(action=act, pid=target_pid)
        if not isinstance(res, dict):
            return {"ok": False, "error": "window_control_failed"}
        out = dict(res)
        if front_app:
            out["app"] = front_app
        return out

    def _click_ui_element(
        self,
        element_id: int,
        double_click: bool = False,
        right_click: bool = False,
        text: str = "",
        press_enter: bool = False,
        target_label: str = "",
        slider_value: str = "",
    ) -> dict[str, Any]:
        requested_id = int(element_id)
        elem = self.ui_cache.get(requested_id)
        resolved_id = requested_id
        reconciled_from_id: int | None = None
        if target_label.strip():
            want = target_label.strip().lower()
            elem_label_str = str(elem.get("label", "")).strip() if elem is not None else ""
            elem_hay = (
                f"{elem_label_str} {elem.get('value', '')}".strip().lower()
                if elem is not None
                else ""
            )
            want_tokens = {t for t in re.findall(r"[a-z0-9]+", want) if len(t) >= 2}
            hay_tokens = {t for t in re.findall(r"[a-z0-9]+", elem_hay) if len(t) >= 2}
            cur_matches = elem is not None and (
                (elem_label_str == "" and str(elem.get("value", "")).strip() == "")
                or want == elem_label_str.lower()
                or want in elem_hay
                or (bool(elem_label_str) and elem_label_str.lower() in want)
                or bool(want_tokens & hay_tokens)
            )
            if not cur_matches:
                restrict_to_inputs = bool(text) and elem is not None and str(elem.get("role", "")) in _INPUT_UI_ROLES
                exact_matches = [
                    e
                    for e in self.ui_cache.values()
                    if str(e.get("role", "")) != "AXStaticText"
                    and (not restrict_to_inputs or str(e.get("role", "")) in _INPUT_UI_ROLES)
                    and str(e.get("label", "")).strip().lower() == want
                ]
                if len(exact_matches) == 1:
                    elem = exact_matches[0]
                    resolved_id = int(elem.get("id", requested_id))
                    if resolved_id != requested_id:
                        reconciled_from_id = requested_id
                else:
                    sub_matches = [
                        e
                        for e in self.ui_cache.values()
                        if str(e.get("role", "")) != "AXStaticText"
                        and (not restrict_to_inputs or str(e.get("role", "")) in _INPUT_UI_ROLES)
                        and want in str(e.get("label", "")).strip().lower()
                    ]
                    if len(sub_matches) == 1:
                        elem = sub_matches[0]
                        resolved_id = int(elem.get("id", requested_id))
                        if resolved_id != requested_id:
                            reconciled_from_id = requested_id
                    elif elem is not None:
                        return {
                            "ok": False,
                            "error": (
                                f"Label mismatch: element [{requested_id}] is {elem.get('role', '')} "
                                f"'{elem_label_str}', not '{target_label}'. Did NOT click it. "
                                f"Call list_ui_elements(query={target_label!r}) or scroll_view to locate '{target_label}'."
                            ),
                        }
        if elem is None:
            return {
                "ok": False,
                "error": f"Element ID {element_id} not found. Call list_ui_elements first to see valid IDs.",
            }
        if elem.get("enabled") is False:
            return {
                "ok": False,
                "disabled": True,
                "error": (
                    f"Element [{resolved_id}] '{elem.get('label', '')}' is currently DISABLED and cannot be clicked yet. "
                    "Fill any remaining empty input fields or required checkboxes first "
                    "(call click_ui_element on each field by its [id] with text=...), then retry."
                ),
            }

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

        elem_role = str(elem.get("role", ""))
        elem_label = str(elem.get("label", ""))
        prev_web_url = self.ui_cache_web_url

        if slider_value.strip() and elem_role == "AXSlider":
            sv_res = self.bridge.set_value(
                x=int(elem["x"]),
                y=int(elem["y"]),
                value=slider_value.strip(),
                pid=self.ui_cache_pid,
                role="AXSlider",
            )
            if not sv_res.get("ok"):
                return sv_res
            post_obs = self._observe_ui_after_action(
                prev_app,
                prev_window,
                prev_elements,
                settle_sec=0.15,
                clicked_role=elem_role,
                clicked_label=elem_label,
                target_pid=self.ui_cache_pid,
            )
            out_sv: dict[str, Any] = {
                "ok": True,
                "clicked": {
                    "id": resolved_id,
                    "role": elem_role,
                    "label": elem_label,
                    "x": elem.get("x"),
                    "y": elem.get("y"),
                },
                "set_value": sv_res,
            }
            out_sv.update(post_obs)
            submit_hint = self._maybe_submit_button_hint(prev_web_url, post_obs)
            if submit_hint:
                out_sv["next_step_hint"] = (
                    "Form control updated (slider adjusted) and the page has NOT submitted or saved yet. "
                    "Use the refreshed [id] list in ui_elements_preview directly (no need to call list_ui_elements) "
                    "to click any remaining checkbox/radio or Save/Submit button now."
                )
            return out_sv

        effective_double = (
            False
            if (right_click or elem_role in {"AXCheckBox", "AXRadioButton"})
            else bool(double_click)
        )
        if right_click:
            res = self.bridge.click(
                x=int(elem["x"]),
                y=int(elem["y"]),
                double=False,
                right=True,
                pid=self.ui_cache_pid,
                role=elem_role,
            )
        else:
            res = self.bridge.click(
                x=int(elem["x"]),
                y=int(elem["y"]),
                double=effective_double,
                pid=self.ui_cache_pid,
                role=elem_role,
            )
        if not res.get("ok"):
            return res

        link_url = str(elem.get("url") or "").strip()
        target_pid = self.ui_cache_pid
        target_app = self.ui_cache_app
        typed_res: dict[str, Any] | None = None
        skipped_text_non_input = False
        if text:
            if elem_role in _INPUT_UI_ROLES:
                time.sleep(0.08)
                if str(elem.get("value", "")).strip():
                    self.bridge.press_hotkey("cmd+a")
                    time.sleep(0.03)
                typed_res = (
                    self.bridge.type_text(text, submit=bool(press_enter), pid=target_pid)
                    if target_pid
                    else self.bridge.type_text(text, submit=bool(press_enter))
                )
            else:
                skipped_text_non_input = True
        elif press_enter:
            time.sleep(0.08)
            typed_res = self.bridge.press_hotkey("return")

        settle_sec = (
            0.65
            if (elem_role in _INPUT_UI_ROLES and press_enter)
            else (0.55 if elem_role == "AXLink" else 0.15)
        )
        post_obs = self._observe_ui_after_action(
            prev_app,
            prev_window,
            prev_elements,
            settle_sec,
            clicked_role=elem_role if not text else "",
            clicked_label=elem_label if not text else "",
            target_pid=target_pid,
        )

        # Guaranteed browser link navigation fallback: if a real web link click was swallowed (or stayed on the same URL despite hover UI changes), navigate directly to `link_url`.
        resolved_target = resolve_app_name(target_app) if target_app else ""
        new_web_url = self.ui_cache_web_url
        url_should_change = bool(prev_web_url) and (
            _normalize_url_for_compare(link_url) != _normalize_url_for_compare(prev_web_url)
        )
        stayed_on_same_url = (
            url_should_change
            and bool(new_web_url)
            and _normalize_url_for_compare(new_web_url) == _normalize_url_for_compare(prev_web_url)
        )
        no_ui_or_win_change = (
            not post_obs.get("ui_diff", {}).get("window_transition")
            and not post_obs.get("ui_diff", {}).get("state_changed", True)
        )
        if (
            elem_role == "AXLink"
            and link_url.startswith(("http://", "https://"))
            and resolved_target in _BROWSER_APPS
            and (stayed_on_same_url or no_ui_or_win_change)
        ):
            navigated = self._navigate_existing_browser_tab(resolved_target, link_url)
            if not navigated:
                proc = self._run_cmd(
                    ["/usr/bin/open", "-a", resolved_target, link_url],
                    timeout=10.0,
                )
                navigated = proc.returncode == 0
            if navigated:
                post_obs = self._observe_ui_after_action(
                    prev_app,
                    prev_window,
                    prev_elements,
                    settle_sec=0.55,
                    clicked_role=elem_role,
                    clicked_label=elem_label,
                    target_pid=target_pid,
                )
        clicked_info: dict[str, Any] = {
            "id": resolved_id,
            "role": elem_role,
            "label": elem.get("label", ""),
            "x": elem.get("x"),
            "y": elem.get("y"),
        }
        if reconciled_from_id is not None:
            clicked_info["reconciled_from_id"] = reconciled_from_id
        out: dict[str, Any] = {
            "ok": True if typed_res is None else bool(typed_res.get("ok")),
            "clicked": clicked_info,
        }
        out.update(post_obs)
        if skipped_text_non_input:
            out["ok"] = False
            out["error"] = (
                "Clicked a button, not an input box — your text was NOT typed yet. "
                "Call click_ui_element on the newly revealed AXTextArea/AXTextField from ui_elements_preview "
                "with your text and press_enter setting."
            )
            out["typed_skipped_non_input"] = True
            out["text_NOT_typed_yet"] = True
            out["next_step_hint"] = out["error"]
        elif typed_res is not None:
            out["typed"] = typed_res
            submit_hint = self._maybe_submit_button_hint(prev_web_url, post_obs)
            if (
                press_enter
                and elem_role in {"AXTextField", "AXSearchField"}
                and resolved_target in _BROWSER_APPS
                and submit_hint is None
            ):
                url_changed = bool(
                    prev_web_url
                    and self.ui_cache_web_url
                    and _normalize_url_for_compare(self.ui_cache_web_url)
                    != _normalize_url_for_compare(prev_web_url)
                )
                win_changed = bool(post_obs.get("ui_diff", {}).get("window_transition"))
                if not url_changed and not win_changed:
                    if target_pid:
                        self.bridge.press_hotkey("return", pid=target_pid)
                    else:
                        self.bridge.press_hotkey("return")
                    post_obs = self._observe_ui_after_action(
                        prev_app,
                        prev_window,
                        prev_elements,
                        settle_sec=0.65,
                        clicked_role="",
                        clicked_label="",
                        target_pid=target_pid,
                    )
                    out.update(post_obs)
                    submit_hint = self._maybe_submit_button_hint(prev_web_url, post_obs)
            if submit_hint:
                out["next_step_hint"] = submit_hint
        elif elem_role in {"AXCheckBox", "AXRadioButton"}:
            out["next_step_hint"] = (
                "Form control updated (page has not submitted or navigated). "
                "Continue only if the user requested additional controls or a Save/Submit click."
            )
        return out

    def _find_submit_button(self) -> dict[str, Any] | None:
        action_keywords = ("save", "submit", "confirm", "apply", "continue", "done", "update", "create", "publish", "post")
        return next(
            (
                el
                for el in self.ui_cache.values()
                if el.get("role") == "AXButton"
                and el.get("enabled") is not False
                and any(kw in str(el.get("label", "")).lower() for kw in action_keywords)
            ),
            None,
        )

    def _maybe_submit_button_hint(
        self, prev_web_url: str, post_obs: dict[str, Any]
    ) -> str | None:
        url_changed = bool(
            prev_web_url
            and self.ui_cache_web_url
            and _normalize_url_for_compare(self.ui_cache_web_url)
            != _normalize_url_for_compare(prev_web_url)
        )
        win_changed = bool(post_obs.get("ui_diff", {}).get("window_transition"))
        if url_changed or win_changed:
            return None
        submit_btn = self._find_submit_button()
        if submit_btn is None:
            return None
        btn_lbl = str(submit_btn.get("label") or submit_btn.get("role") or "")
        return (
            f'Text was typed into the field and the page did not navigate. '
            f'Save/Submit button [{submit_btn["id"]}] "{btn_lbl}" has NOT been clicked yet — '
            f'if the user asked to click it, call click_ui_element(target_label="{btn_lbl}", element_id={submit_btn["id"]}) now.'
        )

    def _keyboard_input(
        self, text: str = "", hotkey: str = "", press_enter: bool = False
    ) -> dict[str, Any]:
        prev_app = self.ui_cache_app
        prev_window = self.ui_cache_window_title
        prev_elements = list(self.ui_cache.values())
        prev_web_url = self.ui_cache_web_url
        target_pid = self.ui_cache_pid
        if not prev_app:
            try:
                pre_state = self.bridge.get_state()
                if isinstance(pre_state, dict):
                    prev_app = str(pre_state.get("frontmost_app", ""))
                    prev_window = str(pre_state.get("window_title", ""))
            except Exception:
                pass

        results: dict[str, Any] = {"ok": True}
        if hotkey.strip():
            hk_res = self.bridge.press_hotkey(hotkey.strip())
            results["hotkey"] = hk_res
            if not hk_res.get("ok"):
                results["ok"] = False
                return results
            if text:
                time.sleep(0.08)
        if text:
            type_res = (
                self.bridge.type_text(text, submit=bool(press_enter), pid=target_pid)
                if target_pid
                else self.bridge.type_text(text, submit=bool(press_enter))
            )
            results["typed"] = type_res
            if not type_res.get("ok"):
                results["ok"] = False
        elif press_enter and not hotkey.strip():
            ret_res = self.bridge.press_hotkey("return")
            results["enter"] = ret_res
            if not ret_res.get("ok"):
                results["ok"] = False

        if results.get("ok"):
            settle_sec = 0.20 if (press_enter or hotkey.strip()) else 0.10
            post_obs = self._observe_ui_after_action(
                prev_app,
                prev_window,
                prev_elements,
                settle_sec,
                target_pid=target_pid,
                is_hotkey=bool(hotkey.strip()),
            )
            results.update(post_obs)
            if text:
                submit_hint = self._maybe_submit_button_hint(prev_web_url, post_obs)
                if submit_hint:
                    results["next_step_hint"] = submit_hint
                elif not hotkey.strip():
                    empty_inputs = [
                        el
                        for el in self.ui_cache.values()
                        if el.get("role") in _INPUT_UI_ROLES and not str(el.get("value") or "").strip()
                    ]
                    if empty_inputs:
                        nxt = empty_inputs[0]
                        nxt_lbl = str(nxt.get("label") or nxt.get("role") or "")
                        results["next_step_hint"] = (
                            f'Text typed. Another input field is still empty: [{nxt["id"]}] {nxt.get("role", "")} "{nxt_lbl}". '
                            f'Call click_ui_element(target_label="{nxt_lbl}", element_id={nxt["id"]}, text=..., press_enter=...) '
                            "to type into it — do NOT call keyboard_input without clicking that field first."
                        )
                    else:
                        results["next_step_hint"] = (
                            "Text has been typed into the focused field (nothing has been selected, copied, or saved yet). "
                            "If the user asked for any follow-up step (such as a shortcut via keyboard_input(hotkey='cmd+a'/'cmd+c'/'cmd+s') "
                            "or clicking a button), call that tool now before replying."
                        )
        return results
