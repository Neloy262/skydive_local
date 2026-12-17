"""Risk classification, safety gates, and voice confirmation parsing."""

from __future__ import annotations

import re
from dataclasses import dataclass
from enum import Enum
from typing import Any


class RiskLevel(str, Enum):
    SAFE = "safe"
    CONFIRM = "confirm"
    BLOCKED = "blocked"


@dataclass
class SafetyVerdict:
    level: RiskLevel
    reason: str


_BLOCKED_SHELL_PATTERNS: list[tuple[re.Pattern[str], str]] = [
    (re.compile(r"\brm\s+-[^\s]*r[^\s]*f[^\s]*\s+(/($|\s)|/\*|~($|\s|/)|\$HOME\b|\$\{HOME\}|/Users($|\s)|/System\b|/Applications\b)", re.IGNORECASE), "Catastrophic recursive delete"),
    (re.compile(r"\brm\s+-[^\s]*f[^\s]*r[^\s]*\s+(/($|\s)|/\*|~($|\s|/)|\$HOME\b|\$\{HOME\}|/Users($|\s)|/System\b|/Applications\b)", re.IGNORECASE), "Catastrophic recursive delete"),
    (re.compile(r"\bchmod\s+-R\s+777\s+/($|\s)", re.IGNORECASE), "Recursive root permission overwrite"),
    (re.compile(r"\bchown\s+-R\s+\S+\s+/($|\s)", re.IGNORECASE), "Recursive root ownership overwrite"),
    (re.compile(r"\b(csrutil|nvram)\b", re.IGNORECASE), "Low-level macOS firmware/SIP modification"),
    (re.compile(r"\bmkfs\b", re.IGNORECASE), "Filesystem formatting command"),
    (re.compile(r"\bdd\s+if=", re.IGNORECASE), "Raw disk write (dd)"),
    (re.compile(r":\(\)\s*\{\s*:\s*\|\s*:\s*&\s*\}\s*;\s*:"), "Fork bomb"),
    (re.compile(r"\bdiskutil\s+erase", re.IGNORECASE), "Disk erase command"),
    (re.compile(r"(^|[;&|\s])(sudo\s+)?(shutdown|reboot)\b", re.IGNORECASE), "System shutdown/reboot command"),
    (re.compile(r"\b(curl|wget)\b[^|;\n]*\|\s*(sudo\s+)?(ba|z)?sh\b", re.IGNORECASE), "Remote script pipe-to-shell execution"),
    (re.compile(r"\bbase64\s+(-d|--decode)\b[^|;\n]*\|\s*(sudo\s+)?(ba|z)?sh\b", re.IGNORECASE), "Obfuscated base64 shell execution"),
    (re.compile(r"(\.ssh/id_[a-z0-9_]+|\.aws/credentials|\.netrc|\.kube/config|\.gnupg|security\s+find-(generic|internet)-password)", re.IGNORECASE), "Sensitive credential access"),
    (re.compile(r"\b(pbpaste|env|printenv)\b[^|;\n]*\|\s*(curl|wget|nc|ncat)\b", re.IGNORECASE), "Clipboard/environment exfiltration"),
    (re.compile(r"\bpython[23]?\s+-c\b[^\n]*(os\.system|subprocess|shutil\.rmtree|socket)", re.IGNORECASE), "Inline Python shell/system escape"),
    (re.compile(r"\bosascript\s+-e\b[^\n]*do\s+shell\s+script\b", re.IGNORECASE), "AppleScript shell escape"),
    (re.compile(r"\b(perl|ruby)\s+-e\b[^\n]*\bsystem\b", re.IGNORECASE), "Inline interpreter shell escape"),
    (re.compile(r"(\bnc\b[^\n]*\s-e\b|/dev/tcp/)", re.IGNORECASE), "Reverse shell command"),
]

_INPUT_UI_ROLES = {"AXSearchField", "AXTextField", "AXTextArea", "AXComboBox"}


def _deobfuscate_shell_command(cmd: str) -> str:
    """Normalize common shell obfuscation tricks (empty quotes, backslash escapes, $IFS) before pattern matching."""
    cleaned = cmd.replace('""', "").replace("''", "")
    cleaned = re.sub(r"\\([A-Za-z])", r"\1", cleaned)
    cleaned = re.sub(r"\$\{?IFS\}?", " ", cleaned)
    return re.sub(r"\s+", " ", cleaned).strip()

_CHATML_TOKEN_RE = re.compile(r"<\|im_start\|>|<\|im_end\|>|</?tool_call>", re.IGNORECASE)
_EXPLICIT_SHELL_OR_SCRIPT_RE = re.compile(
    r"\b(run|terminal|shell|bash|zsh|command|script|applescript|osascript|curl|wget|git|brew|pip|uv|python|ls|grep|chmod|kill|ps)\b",
    re.IGNORECASE,
)


def strip_chatml_tokens(text: str) -> str:
    """Neutralize ChatML and tool-call breakout tokens in untrusted UI/clipboard text."""
    return _CHATML_TOKEN_RE.sub("", str(text))

_DESTRUCTIVE_HOTKEYS: set[str] = {
    "cmd+q",
    "command+q",
    "cmd+delete",
    "command+delete",
    "cmd+backspace",
    "command+backspace",
    "cmd+shift+delete",
    "command+shift+delete",
    "cmd+shift+backspace",
    "command+shift+backspace",
    "shift+cmd+delete",
    "shift+command+delete",
}

_HIGH_IMPACT_UI_PATTERNS: list[re.Pattern[str]] = [
    re.compile(r"\b(delete|trash|erase|remove|send|submit|purchase|buy|pay|checkout|format|uninstall|restart)\b", re.IGNORECASE),
    re.compile(r"\b(shut\s+down|log\s+out|sign\s+out)\b", re.IGNORECASE),
]
_HIGH_IMPACT_MENU_RE = re.compile(r"\b(quit|empty\s+trash|clear\s+history|reset)\b", re.IGNORECASE)

_AFFIRMATIVE_RE = re.compile(
    r"\b(yes|yeah|yep|confirm|confirmed|approve|approved|do it|go ahead|proceed|sure|ok|okay)\b",
    re.IGNORECASE,
)
_NEGATIVE_RE = re.compile(
    r"\b(no|not|nope|cancel|stop|abort|don't|dont|never|decline|wait)\b",
    re.IGNORECASE,
)


def _normalize_hotkey(combo: str) -> str:
    parts = [p.strip().lower() for p in combo.split("+") if p.strip()]
    normalized = []
    for p in parts:
        if p == "command":
            normalized.append("cmd")
        elif p == "backspace":
            normalized.append("delete")
        else:
            normalized.append(p)
    modifiers = sorted(p for p in normalized if p in {"cmd", "ctrl", "control", "opt", "option", "alt", "shift", "fn"})
    keys = [p for p in normalized if p not in {"cmd", "ctrl", "control", "opt", "option", "alt", "shift", "fn"}]
    return "+".join([*modifiers, *keys])


def _is_url_scheme_allowed(url: str) -> bool:
    u = url.strip()
    if not u:
        return False
    lower = u.lower()
    if lower.startswith("http://") or lower.startswith("https://"):
        return True
    # Reject explicit non-http(s) schemes like file://, javascript:, data:, ssh://, mailto:
    match = re.match(r"^([a-zA-Z][a-zA-Z0-9+.-]*):", u)
    if match:
        return False
    return True


def classify_tool_call(
    name: str,
    arguments: dict[str, Any],
    ui_element_cache: dict[int, dict[str, Any]] | None = None,
    user_text: str = "",
) -> SafetyVerdict:
    """Classify a tool call as SAFE, CONFIRM, or BLOCKED."""
    if name == "run_shell":
        cmd = str(arguments.get("command", ""))
        deobf = _deobfuscate_shell_command(cmd)
        for pattern, reason in _BLOCKED_SHELL_PATTERNS:
            if pattern.search(cmd) or pattern.search(deobf):
                return SafetyVerdict(RiskLevel.BLOCKED, f"{reason}: {cmd}")
        if user_text.strip() and not _EXPLICIT_SHELL_OR_SCRIPT_RE.search(user_text):
            return SafetyVerdict(
                RiskLevel.BLOCKED,
                "Unsolicited shell execution not requested by user (blocked prompt injection)",
            )
        return SafetyVerdict(RiskLevel.CONFIRM, "Shell command execution requires confirmation")

    if name == "open_url":
        url = str(arguments.get("url", ""))
        if not _is_url_scheme_allowed(url):
            return SafetyVerdict(
                RiskLevel.BLOCKED,
                f"Disallowed URL scheme in '{url}' (only http:// and https:// are permitted)",
            )
        return SafetyVerdict(RiskLevel.SAFE, "Opening web URL")

    if name == "run_applescript":
        script = str(arguments.get("script", ""))
        if re.search(r"\bdo\s+shell\s+script\b", script, re.IGNORECASE):
            deobf_script = _deobfuscate_shell_command(script)
            for pattern, reason in _BLOCKED_SHELL_PATTERNS:
                if pattern.search(script) or pattern.search(deobf_script):
                    return SafetyVerdict(RiskLevel.BLOCKED, f"AppleScript shell {reason.lower()}")
        if user_text.strip() and not _EXPLICIT_SHELL_OR_SCRIPT_RE.search(user_text):
            return SafetyVerdict(
                RiskLevel.BLOCKED,
                "Unsolicited AppleScript execution not requested by user (blocked prompt injection)",
            )
        return SafetyVerdict(RiskLevel.CONFIRM, "Custom AppleScript execution requires confirmation")

    if name == "quit_app":
        app_name = str(arguments.get("app_name", ""))
        return SafetyVerdict(
            RiskLevel.CONFIRM,
            f"Quitting application '{app_name}' may interrupt unsaved work",
        )

    if name == "keyboard_input":
        hotkey = str(arguments.get("hotkey", "")).strip()
        if hotkey:
            norm = _normalize_hotkey(hotkey)
            if norm in _DESTRUCTIVE_HOTKEYS or hotkey.lower().strip() in _DESTRUCTIVE_HOTKEYS:
                return SafetyVerdict(
                    RiskLevel.CONFIRM,
                    f"Destructive keyboard shortcut '{hotkey}' requires confirmation",
                )
        return SafetyVerdict(RiskLevel.SAFE, "Standard keyboard input")

    if name == "click_ui_element":
        raw_id = arguments.get("element_id")
        target_lbl = str(arguments.get("target_label", "")).strip()
        elem = None
        if ui_element_cache and raw_id is not None:
            try:
                elem = ui_element_cache.get(int(raw_id))
            except (TypeError, ValueError):
                elem = None

        if elem and str(elem.get("role", "")) in _INPUT_UI_ROLES:
            elem_haystack = f"{elem.get('label', '')} {elem.get('value', '')}".lower()
            if not target_lbl or target_lbl.lower() in elem_haystack:
                return SafetyVerdict(RiskLevel.SAFE, "Focusing text input field")

        labels_to_check: list[str] = []
        if elem:
            labels_to_check.append(f"{elem.get('label', '')} {elem.get('value', '')}".strip())
        if target_lbl:
            labels_to_check.append(target_lbl)
            if ui_element_cache:
                want = target_lbl.lower()
                exact_matches = [
                    e
                    for e in ui_element_cache.values()
                    if str(e.get("role", "")) != "AXStaticText"
                    and str(e.get("label", "")).strip().lower() == want
                ]
                if len(exact_matches) == 1:
                    matched = exact_matches[0]
                    labels_to_check.append(
                        f"{matched.get('label', '')} {matched.get('value', '')}".strip()
                    )

        for label in labels_to_check:
            if not label:
                continue
            for pattern in _HIGH_IMPACT_UI_PATTERNS:
                if pattern.search(label):
                    return SafetyVerdict(
                        RiskLevel.CONFIRM,
                        f"Clicking high-impact UI element '{label}' requires confirmation",
                    )
        return SafetyVerdict(RiskLevel.SAFE, "Standard UI click")

    if name == "app_menu":
        if str(arguments.get("action", "")).strip().lower() == "click":
            path = str(arguments.get("path", "")).strip()
            if path:
                for pattern in _HIGH_IMPACT_UI_PATTERNS:
                    if pattern.search(path):
                        return SafetyVerdict(
                            RiskLevel.CONFIRM,
                            f"Invoking high-impact menu item '{path}' requires confirmation",
                        )
                if _HIGH_IMPACT_MENU_RE.search(path):
                    return SafetyVerdict(
                        RiskLevel.CONFIRM,
                        f"Invoking high-impact menu item '{path}' requires confirmation",
                    )
        return SafetyVerdict(RiskLevel.SAFE, "Native app menu bar inspection/action")

    return SafetyVerdict(RiskLevel.SAFE, "Standard safe tool")


def is_affirmative_speech(transcript: str) -> bool:
    """Return True only if spoken confirmation is clearly affirmative and contains no negation."""
    cleaned = transcript.strip()
    if not cleaned:
        return False
    if _NEGATIVE_RE.search(cleaned):
        return False
    return bool(_AFFIRMATIVE_RE.search(cleaned))
