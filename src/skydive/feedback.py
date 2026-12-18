"""Terminal HUD (Rich), native floating HUD, macOS earcons (afplay), and local TTS (say)."""

from __future__ import annotations

import json
import re
import subprocess
from pathlib import Path
from typing import TYPE_CHECKING, Any

from rich.console import Console
from rich.panel import Panel

if TYPE_CHECKING:
    from skydive.hud import HudController

SOUNDS_DIR = Path("/System/Library/Sounds")

_MD_LINK_RE = re.compile(r"\[([^\]]+)\]\(https?://[^\s)]+\)")
_BARE_URL_RE = re.compile(r"https?://([^/\s]+)(?:/[^\s]*)?")
_CODE_FENCE_RE = re.compile(r"```[a-zA-Z0-9_-]*\n?|```")
_MD_HEADING_RE = re.compile(r"(?m)^\s{0,3}#{1,6}\s+")


def clean_text_for_speech(text: str) -> str:
    """Strip Markdown symbols and long URLs so local macOS TTS reads naturally."""
    cleaned = _MD_LINK_RE.sub(r"\1", text)
    cleaned = _BARE_URL_RE.sub(
        lambda m: f"link on {m.group(1).rstrip('.,;:!?)')}",
        cleaned,
    )
    cleaned = _CODE_FENCE_RE.sub(" ", cleaned)
    cleaned = _MD_HEADING_RE.sub("", cleaned)
    cleaned = cleaned.replace("`", "")
    cleaned = re.sub(r"(\*\*|__|\*)", "", cleaned)
    cleaned = re.sub(r"\s+", " ", cleaned).strip()
    return cleaned


class FeedbackManager:
    def __init__(
        self,
        earcons: bool = True,
        speak_responses: bool = False,
        hud: HudController | None = None,
    ) -> None:
        self.earcons = earcons
        self.speak_responses = speak_responses
        self.hud = hud
        self.console = Console()
        self._tts_proc: subprocess.Popen[Any] | None = None

    def _hud_update(
        self,
        state: str,
        title: str,
        subtitle: str = "",
        auto_hide_ms: int = 0,
        badge: str = "",
    ) -> None:
        if self.hud is not None:
            self.hud.update(
                state=state,
                title=title,
                subtitle=subtitle,
                auto_hide_ms=auto_hide_ms,
                badge=badge,
            )

    def _play_sound(self, filename: str) -> None:
        if not self.earcons:
            return
        sound_path = SOUNDS_DIR / filename
        if not sound_path.exists():
            return
        try:
            subprocess.Popen(
                ["/usr/bin/afplay", str(sound_path)],
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
            )
        except OSError:
            pass

    def stop_speaking(self) -> None:
        """Immediately stop any active local TTS playback (voice barge-in)."""
        proc = self._tts_proc
        self._tts_proc = None
        if proc is None:
            return
        try:
            if proc.poll() is None:
                proc.terminate()
                try:
                    proc.wait(timeout=0.5)
                except subprocess.TimeoutExpired:
                    proc.kill()
        except OSError:
            pass

    def play_start_listening(self) -> None:
        self.stop_speaking()
        self._play_sound("Tink.aiff")
        self._hud_update("listening", "Listening...", "Release Right Option when done")

    def play_stop_listening(self) -> None:
        self._play_sound("Pop.aiff")
        self._hud_update("transcribing", "Transcribing...", "Running local Whisper on Apple Silicon")

    def play_done(self) -> None:
        self._play_sound("Glass.aiff")

    def play_confirm(self) -> None:
        self._play_sound("Ping.aiff")

    def play_error(self) -> None:
        self._play_sound("Basso.aiff")

    def speak(self, text: str, blocking: bool = False) -> None:
        self.stop_speaking()
        cleaned = clean_text_for_speech(text)
        if not cleaned:
            return
        try:
            if blocking:
                subprocess.run(
                    ["/usr/bin/say", cleaned],
                    stdout=subprocess.DEVNULL,
                    stderr=subprocess.DEVNULL,
                    timeout=20.0,
                )
            else:
                self._tts_proc = subprocess.Popen(
                    ["/usr/bin/say", cleaned],
                    stdout=subprocess.DEVNULL,
                    stderr=subprocess.DEVNULL,
                )
        except (OSError, subprocess.TimeoutExpired):
            pass

    def info(self, msg: str) -> None:
        self.console.print(f"[cyan]{msg}[/cyan]")

    def warn(self, msg: str) -> None:
        self.console.print(f"[yellow]{msg}[/yellow]")

    def error(self, msg: str) -> None:
        self.console.print(f"[bold red]{msg}[/bold red]")
        self._hud_update("error", "Skydive Error", msg[:140], auto_hide_ms=4000)

    def show_transcript(self, text: str, latency_ms: float | None = None) -> None:
        suffix = f" [dim]({latency_ms:.0f} ms)[/dim]" if latency_ms is not None else ""
        self.console.print(f'[bold green]Heard:[/bold green] "{text}"{suffix}')
        self._hud_update("thinking", "Thinking...", f'"{text}"')

    def show_tool_call(
        self,
        name: str,
        arguments: dict[str, Any],
        step_idx: int | None = None,
    ) -> None:
        args_str = json.dumps(arguments, ensure_ascii=False)
        prefix = f"[dim][Step {step_idx}][/dim] " if step_idx is not None else ""
        self.console.print(f"{prefix}[bold blue]Tool:[/bold blue] {name}({args_str})")
        subtitle = f"{name}({args_str})"
        if len(subtitle) > 120:
            subtitle = subtitle[:117] + "..."
        badge = f"Step {step_idx}" if step_idx is not None else ""
        self._hud_update("acting", f"Running {name}", subtitle, badge=badge)

    def show_tool_result(self, name: str, result: dict[str, Any]) -> None:
        ok = result.get("ok", True)
        style = "green" if ok else "red"
        preview = json.dumps(result, ensure_ascii=False)
        if len(preview) > 220:
            preview = preview[:217] + "..."
        self.console.print(f"  [{style}]-> {name}:[/{style}] [dim]{preview}[/dim]")

    def show_supervisor_verdict(
        self,
        satisfied: bool,
        next_instruction: str = "",
        latency_ms: float | None = None,
        step_idx: int | None = None,
    ) -> None:
        lat = f" ({latency_ms:.0f} ms)" if latency_ms is not None and latency_ms > 0 else ""
        prefix = f"[dim][Step {step_idx}][/dim] " if step_idx is not None else ""
        if satisfied:
            self.console.print(f"{prefix}[magenta]Supervisor:[/magenta] [green]SATISFIED[/green][dim]{lat}[/dim]")
        else:
            instr = next_instruction.strip()
            if len(instr) > 140:
                instr = instr[:137] + "..."
            self.console.print(f"{prefix}[magenta]Supervisor:[/magenta] Next -> {instr}[dim]{lat}[/dim]")
            badge = f"Step {step_idx}" if step_idx is not None else ""
            self._hud_update("thinking", "Next step...", instr[:120], badge=badge)

    def show_confirmation_banner(self, name: str, arguments: dict[str, Any], reason: str) -> None:
        body = (
            f"[bold]Action:[/bold] {name}\n"
            f"[bold]Arguments:[/bold] {json.dumps(arguments, ensure_ascii=False)}\n"
            f"[bold]Reason:[/bold] {reason}"
        )
        self.console.print(Panel(body, title="Confirmation Required", border_style="yellow"))
        self._hud_update("confirm", f"Confirm: {name}", reason)

    def show_response(self, text: str, elapsed_ms: float | None = None) -> None:
        subtitle_tag = f" ({elapsed_ms / 1000.0:.1f}s)" if elapsed_ms is not None and elapsed_ms > 0 else ""
        self.console.print(Panel(text, title=f"Skydive{subtitle_tag}", border_style="cyan"))
        badge = f"{elapsed_ms / 1000.0:.1f}s" if elapsed_ms is not None and elapsed_ms > 0 else ""
        self._hud_update(
            "done",
            "Done",
            text.splitlines()[0] if text.strip() else "",
            auto_hide_ms=3500,
            badge=badge,
        )
        self.play_done()
        if self.speak_responses:
            self.speak(text, blocking=False)
