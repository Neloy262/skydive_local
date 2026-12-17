"""Shared constants and helpers for Skydive macOS tools."""

from __future__ import annotations

import re
import subprocess
from pathlib import Path
from urllib.parse import urlparse, urlunparse

_SEARCH_ENGINES: dict[str, str] = {
    "google": "https://www.google.com/search?q={q}",
    "youtube": "https://www.youtube.com/results?search_query={q}",
    "duckduckgo": "https://duckduckgo.com/?q={q}",
    "github": "https://github.com/search?q={q}&type=repositories",
    "wikipedia": "https://en.wikipedia.org/w/index.php?search={q}",
}

_APP_ALIASES: dict[str, str] = {
    "appstore": "App Store",
    "macappstore": "App Store",
    "mas": "App Store",
    "applemaps": "Maps",
    "maps": "Maps",
    "applenotes": "Notes",
    "safaribrowser": "Safari",
    "settings": "System Settings",
    "systemsettings": "System Settings",
    "systempreferences": "System Settings",
    "preferences": "System Settings",
    "brave": "Brave Browser",
    "bravebrowser": "Brave Browser",
    "chrome": "Google Chrome",
    "googlechrome": "Google Chrome",
    "quicktime": "QuickTime Player",
    "quicktimeplayer": "QuickTime Player",
    "applemusic": "Music",
    "itunes": "Music",
    "ical": "Calendar",
    "finder": "Finder",
    "finderapp": "Finder",
}

_APP_SEARCH_DIRS: tuple[Path, ...] = (
    Path("/System/Applications"),
    Path("/System/Applications/Utilities"),
    Path("/System/Library/CoreServices"),
    Path("/Applications"),
)

_SETTINGS_PANES: dict[str, str] = {
    "accessibility": "x-apple.systempreferences:com.apple.preference.security?Privacy_Accessibility",
    "microphone": "x-apple.systempreferences:com.apple.preference.security?Privacy_Microphone",
    "screenrecording": "x-apple.systempreferences:com.apple.preference.security?Privacy_ScreenCapture",
    "privacy": "x-apple.systempreferences:com.apple.preference.security",
    "privacysecurity": "x-apple.systempreferences:com.apple.preference.security",
    "wifi": "x-apple.systempreferences:com.apple.wifi-settings-extension",
    "bluetooth": "x-apple.systempreferences:com.apple.BluetoothSettings",
    "notifications": "x-apple.systempreferences:com.apple.Notifications-Settings.extension",
    "appearance": "x-apple.systempreferences:com.apple.Appearance-Settings.extension",
    "sound": "x-apple.systempreferences:com.apple.Sound-Settings.extension",
    "displays": "x-apple.systempreferences:com.apple.Displays-Settings.extension",
    "display": "x-apple.systempreferences:com.apple.Displays-Settings.extension",
    "battery": "x-apple.systempreferences:com.apple.Battery-Settings.extension",
    "keyboard": "x-apple.systempreferences:com.apple.Keyboard-Settings.extension",
    "trackpad": "x-apple.systempreferences:com.apple.Trackpad-Settings.extension",
    "general": "x-apple.systempreferences:com.apple.systempreferences.GeneralSettings",
}

_BROWSER_APPS: set[str] = {
    "Safari",
    "Brave Browser",
    "Google Chrome",
    "Helium",
    "Firefox",
    "Arc",
}

_CHROMIUM_BROWSER_ALLOWLIST: set[str] = {
    "Brave Browser",
    "Google Chrome",
    "Helium",
    "Arc",
    "Microsoft Edge",
    "Chromium",
}

_TERMINAL_APPS: set[str] = {
    "Rex",
    "Terminal",
    "iTerm2",
    "Ghostty",
    "Warp",
    "Alacritty",
    "kitty",
}

_UI_NEXT_STEP_HINT = (
    "Window/page is open — NO button, link, video, or text box inside it has been clicked or typed into yet. "
    "If your target element is listed above, call click_ui_element(target_label=..., element_id=...) (pass text=... if typing); "
    "if it is further down the page, call scroll_view(direction='down') first."
)

_POST_ACTION_NEXT_STEP_HINT = (
    "Refreshed UI [id] list shown above. If any requested action from the user prompt is still undone "
    "(another click, typing into a newly visible box, etc.), call the next tool now."
)

_INPUT_UI_ROLES = {"AXSearchField", "AXTextField", "AXTextArea", "AXComboBox"}

_STATEFUL_NO_CHANGE_LABELS = {
    "multiply",
    "add",
    "subtract",
    "divide",
    "percent",
    "equals",
    "clear",
    "all clear",
    "change sign",
    "point",
}


def _normalize_url_for_compare(url: str) -> str:
    """Normalize a URL for equivalence checks (drop #fragment, lowercase scheme/host, strip trailing '/')."""
    raw = url.strip()
    if not raw:
        return ""
    try:
        parsed = urlparse(raw)
        scheme = parsed.scheme.lower()
        netloc = parsed.netloc.lower()
        path = parsed.path.rstrip("/")
        return urlunparse((scheme, netloc, path, parsed.params, parsed.query, ""))
    except ValueError:
        return raw.split("#", 1)[0].rstrip("/").lower()


def _norm_app_key(name: str) -> str:
    cleaned = name.strip()
    if cleaned.lower().endswith(".app"):
        cleaned = cleaned[:-4]
    return re.sub(r"[^a-z0-9]+", "", cleaned.lower())


def _is_blank_or_same_host_tab(current_url: str, target_url: str) -> bool:
    """Return True if current_url is empty/blank/new-tab or already on target_url's host."""
    cur = current_url.strip()
    if not cur:
        return True
    low = cur.lower()
    if low == "startpage" or any(
        low.startswith(prefix)
        for prefix in (
            "about:blank",
            "favorites://",
            "brave://newtab",
            "chrome://newtab",
            "edge://newtab",
            "arc://newtab",
        )
    ):
        return True
    try:
        cur_host = (urlparse(cur).hostname or "").lower().removeprefix("www.")
        tgt_host = (urlparse(target_url.strip()).hostname or "").lower().removeprefix("www.")
    except ValueError:
        return False
    return bool(cur_host and tgt_host and cur_host == tgt_host)


def resolve_app_name(app_name: str) -> str:
    """Resolve spoken/fuzzy macOS app names (e.g. 'appstore', 'brave', 'settings') to installed .app names."""
    raw = app_name.strip()
    if not raw:
        return raw
    norm = _norm_app_key(raw)
    if norm in _APP_ALIASES:
        return _APP_ALIASES[norm]

    search_dirs = [*_APP_SEARCH_DIRS, Path.home() / "Applications"]
    installed: list[tuple[str, str]] = []
    for directory in search_dirs:
        try:
            if not directory.is_dir():
                continue
            for entry in directory.iterdir():
                if entry.suffix.lower() == ".app":
                    stem = entry.stem
                    installed.append((_norm_app_key(stem), stem))
        except OSError:
            continue

    for key, stem in installed:
        if key == norm:
            return stem

    if len(norm) >= 4:
        for key, stem in installed:
            if key.startswith(norm):
                return stem

    return raw


def _run_osascript_argv(script: str, argv: list[str], timeout: float = 15.0) -> subprocess.CompletedProcess[str]:
    """Run AppleScript passing all dynamic values safely via `on run argv`."""
    return subprocess.run(
        ["/usr/bin/osascript", "-e", script, *argv],
        capture_output=True,
        text=True,
        timeout=timeout,
    )
