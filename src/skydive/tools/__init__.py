"""Structured macOS tool registry package (17 consolidated tools)."""

from __future__ import annotations

import subprocess  # noqa: F401 - exposed for test monkeypatching (`skydive.tools.subprocess.run`)
import time  # noqa: F401 - exposed for test monkeypatching (`skydive.tools.time.sleep`)

from skydive.tools.common import (
    _APP_ALIASES,
    _BROWSER_APPS,
    _CHROMIUM_BROWSER_ALLOWLIST,
    _SEARCH_ENGINES,
    _SETTINGS_PANES,
    _is_blank_or_same_host_tab,
    _norm_app_key,
    _normalize_url_for_compare,
    resolve_app_name,
)
from skydive.tools.registry import ToolRegistry

__all__ = [
    "ToolRegistry",
    "resolve_app_name",
    "_is_blank_or_same_host_tab",
    "_normalize_url_for_compare",
    "_norm_app_key",
    "_BROWSER_APPS",
    "_CHROMIUM_BROWSER_ALLOWLIST",
    "_SEARCH_ENGINES",
    "_APP_ALIASES",
    "_SETTINGS_PANES",
]
