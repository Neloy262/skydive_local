"""CLI entrypoints for Skydive (`doctor`, `run`, `listen`, `repl`)."""

from __future__ import annotations

import argparse
import os
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

from rich.table import Table

from skydive.agent import SYSTEM_PROMPT, SkydiveAgent
from skydive.audit import AuditLogger
from skydive.bridge import MacBridge
from skydive.config import SkydiveConfig
from skydive.feedback import FeedbackManager
from skydive.hud import HudController
from skydive.llm import DecisionModel, ToolCall
from skydive.safety import SafetyVerdict, is_affirmative_speech
from skydive.stt import SpeechToText
from skydive.supervisor import TaskSupervisor
from skydive.tools import ToolRegistry


def _hf_model_cached(model_id: str) -> bool:
    cache_root = Path(os.getenv("HF_HUB_CACHE", Path.home() / ".cache" / "huggingface" / "hub"))
    slug = "models--" + model_id.replace("/", "--")
    model_dir = cache_root / slug
    return model_dir.exists() and any(model_dir.rglob("*.safetensors"))


def _terminal_confirm(feedback: FeedbackManager, tc: ToolCall, verdict: SafetyVerdict) -> bool:
    feedback.play_confirm()
    feedback.show_confirmation_banner(tc.name, tc.arguments, verdict.reason)
    try:
        answer = input("Approve this action? [y/N]: ").strip().lower()
    except (EOFError, KeyboardInterrupt):
        return False
    return answer in {"y", "yes"}


def _voice_confirm(
    bridge: MacBridge,
    stt: SpeechToText,
    feedback: FeedbackManager,
    mode: str,
    tc: ToolCall,
    verdict: SafetyVerdict,
) -> bool:
    feedback.play_confirm()
    feedback.show_confirmation_banner(tc.name, tc.arguments, verdict.reason)
    feedback.info("Hold Right Option and say 'Yes' to confirm, or 'Cancel' to decline.")
    feedback.speak(f"Confirm {tc.name.replace('_', ' ')}? Say yes or cancel.", blocking=True)

    with tempfile.NamedTemporaryFile(suffix=".wav", delete=False) as tmp:
        wav_path = Path(tmp.name)

    try:
        rec = bridge.record_utterance(
            out_path=wav_path,
            mode=mode,
            max_seconds=8.0,
            on_event=lambda ev: _handle_record_event(feedback, ev),
        )
        if rec.get("status") != "ok":
            return False
        tr = stt.transcribe_file(wav_path)
        if tr.text:
            feedback.show_transcript(tr.text, tr.latency_ms)
        return is_affirmative_speech(tr.text)
    finally:
        wav_path.unlink(missing_ok=True)


def _handle_record_event(feedback: FeedbackManager, event: str) -> None:
    if event == "waiting_for_ptt":
        feedback.info("Ready — hold Right Option (⌥) to speak...")
    elif event == "waiting_for_speech":
        feedback.info("Listening for speech (VAD)...")
    elif event == "recording_started":
        feedback.play_start_listening()
        feedback.console.print("[bold red]Recording...[/bold red]")
    elif event == "recording_stopped":
        feedback.play_stop_listening()


def _build_runtime(
    config: SkydiveConfig,
) -> tuple[
    MacBridge,
    SpeechToText,
    DecisionModel,
    TaskSupervisor | None,
    ToolRegistry,
    FeedbackManager,
    SkydiveAgent,
]:
    bridge = MacBridge(
        config.bridge_binary,
        config.bridge_source,
        ssh_target=config.ssh_target,
    )
    bridge.ensure_compiled()
    stt = SpeechToText(config.stt_model)
    llm = DecisionModel(
        model_id=config.llm_model,
        temperature=config.temperature,
        max_tokens=config.max_tokens,
    )
    supervisor: TaskSupervisor | None = None
    if config.supervisor_enabled:
        supervisor = TaskSupervisor(
            model_id=config.supervisor_model,
            temperature=config.supervisor_temperature,
            max_tokens=config.supervisor_max_tokens,
        )
    tools = ToolRegistry(bridge)
    hud = HudController(
        config.bridge_binary,
        enabled=config.hud_enabled and not bool(config.ssh_target),
    )
    feedback = FeedbackManager(
        earcons=config.earcons,
        speak_responses=config.speak_responses,
        hud=hud,
    )
    agent = SkydiveAgent(
        config=config,
        bridge=bridge,
        llm=llm,
        tools=tools,
        feedback=feedback,
        supervisor=supervisor,
    )
    return bridge, stt, llm, supervisor, tools, feedback, agent


def cmd_doctor(config: SkydiveConfig, prompt_permissions: bool = False) -> int:
    feedback = FeedbackManager(earcons=False)
    bridge = MacBridge(
        config.bridge_binary,
        config.bridge_source,
        ssh_target=config.ssh_target,
    )

    bridge_path = bridge.ensure_compiled()
    chip = bridge.run_os_command(["/usr/sbin/sysctl", "-n", "machdep.cpu.brand_string"]).stdout.strip()
    mem_raw = bridge.run_os_command(["/usr/sbin/sysctl", "-n", "hw.memsize"]).stdout.strip()
    os_ver = bridge.run_os_command(["/usr/bin/sw_vers", "-productVersion"]).stdout.strip()
    ram_gb = f"{int(mem_raw) // (1024**3)} GB" if mem_raw.isdigit() else "unknown"

    perms = bridge.check_permissions(prompt=prompt_permissions)
    state = bridge.get_state()

    table = Table(title="Skydive Local Environment Doctor")
    table.add_column("Check", style="bold")
    table.add_column("Status")
    table.add_row(
        "Target",
        f"[cyan]Remote VM ({config.ssh_target})[/cyan]" if config.ssh_target else "Local Mac",
    )
    hw_desc = f"{chip or 'Apple Silicon'} ({ram_gb} Unified Memory)"
    if os_ver:
        hw_desc = f"{hw_desc}, macOS {os_ver}"
    table.add_row("Hardware", hw_desc)
    bridge_desc = f"[green]OK[/green] ({bridge_path})"
    if bridge.is_remote and bridge._remote_binary_abs:
        bridge_desc = f"[green]OK[/green] ({bridge_path} -> {bridge._remote_binary_abs})"
    table.add_row("Swift Bridge", bridge_desc)
    table.add_row(
        "Accessibility Permission",
        "[green]Granted[/green]"
        if perms.get("accessibility")
        else "[yellow]Not Granted[/yellow] (System Settings -> Privacy & Security -> Accessibility)",
    )
    mic_status = perms.get("microphone", "unknown")
    mic_style = "green" if mic_status == "authorized" else "yellow"
    table.add_row("Microphone Permission", f"[{mic_style}]{mic_status}[/{mic_style}]")
    table.add_row(
        "Screen Recording (Vision OCR)",
        "[green]Granted[/green]"
        if perms.get("screen_recording")
        else "[yellow]Not Granted[/yellow] (optional — only needed for inspect_screen_ocr)",
    )
    table.add_row("Frontmost App", str(state.get("frontmost_app", "")))
    if config.ssh_target:
        hud_label = "[dim]Disabled (remote VM mode)[/dim]"
    else:
        hud_label = "[green]Enabled[/green]" if config.hud_enabled else "[dim]Disabled[/dim]"
    table.add_row("Floating HUD", hud_label)
    free_gb, _total_gb = bridge.get_disk_usage()
    table.add_row("Free Disk Space", f"{free_gb:.1f} GB")
    table.add_row(
        "Audit Log",
        f"{config.default_audit_log_path}" if config.audit_log_enabled else "[dim]Disabled[/dim]",
    )
    table.add_row(
        "STT Model",
        f"{config.stt_model} ({'[green]cached[/green]' if _hf_model_cached(config.stt_model) else '[dim]will download on first run[/dim]'})",
    )
    table.add_row(
        "Decision Model",
        f"{config.llm_model} ({'[green]cached[/green]' if _hf_model_cached(config.llm_model) else '[dim]will download on first run[/dim]'})",
    )
    if config.supervisor_enabled:
        sup_status = "[green]cached[/green]" if _hf_model_cached(config.supervisor_model) else "[dim]will download on first run[/dim]"
        table.add_row("Supervisor Model", f"{config.supervisor_model} ({sup_status}, mode={config.supervisor_mode})")
    else:
        table.add_row("Supervisor Model", "[dim]Disabled (--no-supervisor / SKYDIVE_SUPERVISOR=0)[/dim]")
    feedback.console.print(table)
    return 0


def cmd_logs(config: SkydiveConfig, limit: int = 15) -> int:
    feedback = FeedbackManager(earcons=False)
    audit = AuditLogger(config.default_audit_log_path, enabled=True)
    entries = audit.read_recent(limit=limit)
    if not entries:
        feedback.info(f"No audit entries found yet at {config.default_audit_log_path}.")
        return 0
    table = Table(title=f"Skydive Recent Commands (last {len(entries)})")
    table.add_column("Timestamp", style="dim")
    table.add_column("Command", style="bold")
    table.add_column("Tools")
    table.add_column("Latency")
    table.add_column("Status")
    for item in entries:
        tools_str = ", ".join(s.get("tool", "") for s in item.get("steps", [])) or "none"
        lat = f"{float(item.get('elapsed_ms', 0.0)) / 1000.0:.2f}s"
        status = "[yellow]Aborted[/yellow]" if item.get("aborted") else "[green]OK[/green]"
        table.add_row(
            str(item.get("ts", ""))[:19],
            str(item.get("user_text", ""))[:60],
            tools_str[:48],
            lat,
            status,
        )
    feedback.console.print(table)
    return 0


def cmd_run(config: SkydiveConfig, text: str | None, audio_path: str | None) -> int:
    bridge, stt, llm, supervisor, _tools, feedback, agent = _build_runtime(config)
    try:
        user_text = (text or "").strip()
        if audio_path:
            feedback.info(f"Transcribing audio with {config.stt_model}...")
            tr = stt.transcribe_file(audio_path)
            if not tr.text:
                feedback.warn(f"No speech transcribed ({tr.skipped_reason or 'empty transcript'}).")
                return 1
            feedback.show_transcript(tr.text, tr.latency_ms)
            user_text = tr.text

        if not user_text:
            feedback.error("Provide either a text command or --audio <wav_path>.")
            return 2

        feedback.info(f"Loading decision model {config.llm_model}...")
        load_ms = llm.load()
        if load_ms > 0:
            feedback.info(f"Decision model ready ({load_ms / 1000.0:.1f}s).")

        if supervisor is not None:
            if supervisor.model_id == llm.model_id:
                supervisor.share_weights_from(llm)
                sup_load_ms = 0.0
            else:
                feedback.info(f"Loading supervisor model {config.supervisor_model}...")
                sup_load_ms = supervisor.load()
            sup_prefix_ms = supervisor.warmup_prefix()
            feedback.info(
                f"Supervisor model ready ({sup_load_ms / 1000.0:.1f}s load, {sup_prefix_ms / 1000.0:.1f}s prefix cache)."
            )

        result = agent.run_command(
            user_text=user_text,
            confirm_fn=lambda tc, v: _terminal_confirm(feedback, tc, v),
        )
        feedback.show_response(result.response, elapsed_ms=result.elapsed_ms)
        return 0 if not result.aborted else 130
    finally:
        if feedback.hud is not None:
            feedback.hud.close()


def cmd_listen(config: SkydiveConfig) -> int:
    bridge, stt, llm, supervisor, tools, feedback, agent = _build_runtime(config)

    perms = bridge.check_permissions(prompt=False)
    if perms.get("microphone") != "authorized":
        feedback.warn(
            f"Microphone permission is '{perms.get('microphone')}'. "
            "Run 'skydive doctor --prompt' or grant Microphone access in System Settings."
        )
    if not perms.get("accessibility"):
        feedback.warn(
            "Accessibility permission is Not Granted — opening apps and search_in_app for "
            "App Store/Maps/Dictionary/Browsers/Finder work immediately, while clicking/typing "
            "inside arbitrary app windows requires enabling Rex (and Rex Server) in "
            "System Settings -> Privacy & Security -> Accessibility."
        )

    feedback.info(f"Warming up STT model ({config.stt_model})...")
    stt_ms = stt.warmup()
    feedback.info(f"STT ready ({stt_ms / 1000.0:.1f}s).")

    feedback.info(f"Warming up Decision model ({config.llm_model})...")
    llm_ms = llm.warmup()
    prefix_ms = llm.warmup_prefix(SYSTEM_PROMPT, tools.get_tool_schemas())
    feedback.info(
        f"Decision model ready ({llm_ms / 1000.0:.1f}s load, {prefix_ms / 1000.0:.1f}s prefix cache)."
    )

    if supervisor is not None:
        if supervisor.model_id == llm.model_id:
            supervisor.share_weights_from(llm)
            sup_ms = 0.0
        else:
            feedback.info(f"Warming up Supervisor model ({config.supervisor_model})...")
            sup_ms = supervisor.warmup()
        sup_prefix_ms = supervisor.warmup_prefix()
        feedback.info(
            f"Supervisor model ready ({sup_ms / 1000.0:.1f}s load, {sup_prefix_ms / 1000.0:.1f}s prefix cache)."
        )

    feedback.console.print(
        "[bold green]Skydive Voice Agent Active[/bold green]\n"
        f"Mode: [bold]{config.voice_mode}[/bold] | "
        "Hold [bold]Right Option (⌥)[/bold] to speak | "
        "Press [bold]Left + Right Option[/bold] to emergency-stop | "
        "[bold]Ctrl+C[/bold] to quit."
    )

    try:
        while True:
            with tempfile.NamedTemporaryFile(suffix=".wav", delete=False) as tmp:
                wav_path = Path(tmp.name)
            try:
                rec = bridge.record_utterance(
                    out_path=wav_path,
                    mode=config.voice_mode,
                    on_event=lambda ev: _handle_record_event(feedback, ev),
                )
                status = rec.get("status")
                if status == "aborted":
                    feedback.warn("Recording aborted.")
                    continue
                if status == "timeout":
                    continue
                if status != "ok":
                    feedback.error(f"Audio capture error: {rec.get('error', rec)}")
                    if rec.get("error") == "microphone_denied":
                        return 1
                    continue

                tr = stt.transcribe_file(wav_path)
                if not tr.text:
                    feedback.info(f"[dim]Ignored ({tr.skipped_reason or 'empty'})[/dim]")
                    continue

                feedback.show_transcript(tr.text, tr.latency_ms)
                result = agent.run_command(
                    user_text=tr.text,
                    confirm_fn=lambda tc, v: _voice_confirm(
                        bridge, stt, feedback, config.voice_mode, tc, v
                    ),
                )
                feedback.show_response(result.response, elapsed_ms=result.elapsed_ms)
            finally:
                wav_path.unlink(missing_ok=True)
    except KeyboardInterrupt:
        feedback.info("\nExiting Skydive.")
        return 0
    finally:
        feedback.stop_speaking()
        if feedback.hud is not None:
            feedback.hud.close()


def cmd_repl(config: SkydiveConfig) -> int:
    bridge, stt, llm, supervisor, tools, feedback, agent = _build_runtime(config)

    perms = bridge.check_permissions(prompt=False)
    if not perms.get("accessibility"):
        feedback.warn(
            "Accessibility permission is Not Granted — opening apps and search_in_app for "
            "App Store/Maps/Dictionary/Browsers/Finder work immediately, while clicking/typing "
            "inside arbitrary app windows requires enabling Rex (and Rex Server) in "
            "System Settings -> Privacy & Security -> Accessibility."
        )

    feedback.info(f"Loading Decision model ({config.llm_model})...")
    llm.warmup()
    prefix_ms = llm.warmup_prefix(SYSTEM_PROMPT, tools.get_tool_schemas())
    if supervisor is not None:
        if supervisor.model_id == llm.model_id:
            supervisor.share_weights_from(llm)
        else:
            feedback.info(f"Loading Supervisor model ({config.supervisor_model})...")
            supervisor.warmup()
        sup_prefix_ms = supervisor.warmup_prefix()
        feedback.info(
            f"Ready (Decision prefix {prefix_ms / 1000.0:.1f}s, Supervisor prefix {sup_prefix_ms / 1000.0:.1f}s). "
            "Type a command, press Enter on an empty line to speak, or type 'quit'."
        )
    else:
        feedback.info(
            f"Ready (prefix KV cache warmed in {prefix_ms / 1000.0:.1f}s). "
            "Type a command, press Enter on an empty line to speak, or type 'quit'."
        )

    stt_warmed = False
    try:
        while True:
            try:
                line = input("\nskydive> ").strip()
            except EOFError:
                break

            if line.lower() in {"quit", "exit", "q"}:
                break
            if line.lower() in {"clear", "reset"}:
                agent.clear_history()
                feedback.info("Cleared session history.")
                continue

            user_text = line
            if not user_text:
                if not stt_warmed:
                    feedback.info(f"Warming up STT model ({config.stt_model})...")
                    stt.warmup()
                    stt_warmed = True
                with tempfile.NamedTemporaryFile(suffix=".wav", delete=False) as tmp:
                    wav_path = Path(tmp.name)
                try:
                    rec = bridge.record_utterance(
                        out_path=wav_path,
                        mode=config.voice_mode,
                        on_event=lambda ev: _handle_record_event(feedback, ev),
                    )
                    if rec.get("status") != "ok":
                        feedback.warn(f"Voice capture ended with status: {rec.get('status')}")
                        continue
                    tr = stt.transcribe_file(wav_path)
                    if not tr.text:
                        feedback.warn(f"No speech detected ({tr.skipped_reason or 'empty'}).")
                        continue
                    feedback.show_transcript(tr.text, tr.latency_ms)
                    user_text = tr.text
                finally:
                    wav_path.unlink(missing_ok=True)

            result = agent.run_command(
                user_text=user_text,
                confirm_fn=lambda tc, v: _terminal_confirm(feedback, tc, v),
            )
            feedback.show_response(result.response, elapsed_ms=result.elapsed_ms)
    except KeyboardInterrupt:
        feedback.info("\nExiting Skydive REPL.")
    finally:
        feedback.stop_speaking()
        if feedback.hud is not None:
            feedback.hud.close()
    return 0


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="skydive",
        description="100% local English voice computer-use agent for Apple Silicon macOS.",
    )
    sub = parser.add_subparsers(dest="subcommand", required=True)

    p_doc = sub.add_parser("doctor", help="Check hardware, Swift bridge, macOS permissions, and cached models.")
    p_doc.add_argument("--prompt", action="store_true", help="Prompt macOS permission dialogs if not granted.")
    p_doc.add_argument("--ssh-target", default=None, help="Optional remote macOS VM SSH target (user@host).")

    p_run = sub.add_parser("run", help="Run a single text or pre-recorded WAV voice command.")
    p_run.add_argument("text", nargs="?", default=None, help="Command text to execute.")
    p_run.add_argument("--audio", dest="audio_path", default=None, help="Path to a WAV file to transcribe and run.")
    p_run.add_argument("--yes", action="store_true", help="Auto-approve CONFIRM-level actions (never overrides BLOCKED).")
    p_run.add_argument("--speak", action="store_true", help="Speak responses using macOS local TTS.")
    p_run.add_argument("--no-earcons", action="store_true", help="Disable macOS audio earcons.")
    p_run.add_argument("--no-hud", action="store_true", help="Disable the native floating macOS status HUD.")
    p_run.add_argument("--stt-model", default=None, help="Override MLX Whisper model repo.")
    p_run.add_argument("--llm-model", default=None, help="Override MLX Decision LLM repo.")
    p_run.add_argument("--supervisor-model", default=None, help="Override MLX small Supervisor LLM repo.")
    p_run.add_argument("--supervisor-mode", choices=["on_stop", "every_step"], default=None, help="Supervisor mode: on_stop (default, verify on finish) or every_step (stateless ADM per step).")
    p_run.add_argument("--no-supervisor", action="store_true", help="Disable the small LLM supervisor and use baseline stateful loop.")
    p_run.add_argument("--ssh-target", default=None, help="Execute GUI/OS actions on a remote macOS VM (user@host).")

    p_listen = sub.add_parser("listen", help="Run continuous local voice agent loop.")
    p_listen.add_argument("--mode", choices=["ptt", "vad"], default=None, help="Voice capture mode (default: ptt).")
    p_listen.add_argument("--speak", action="store_true", help="Speak responses using macOS local TTS.")
    p_listen.add_argument("--no-earcons", action="store_true", help="Disable macOS audio earcons.")
    p_listen.add_argument("--no-hud", action="store_true", help="Disable the native floating macOS status HUD.")
    p_listen.add_argument("--stt-model", default=None, help="Override MLX Whisper model repo.")
    p_listen.add_argument("--llm-model", default=None, help="Override MLX Decision LLM repo.")
    p_listen.add_argument("--supervisor-model", default=None, help="Override MLX small Supervisor LLM repo.")
    p_listen.add_argument("--supervisor-mode", choices=["on_stop", "every_step"], default=None, help="Supervisor mode: on_stop (default) or every_step.")
    p_listen.add_argument("--no-supervisor", action="store_true", help="Disable the small LLM supervisor and use baseline stateful loop.")
    p_listen.add_argument("--ssh-target", default=None, help="Execute GUI/OS actions on a remote macOS VM (user@host).")

    p_repl = sub.add_parser("repl", help="Interactive hybrid text + voice terminal REPL.")
    p_repl.add_argument("--mode", choices=["ptt", "vad"], default=None, help="Voice capture mode for empty-Enter recording.")
    p_repl.add_argument("--speak", action="store_true", help="Speak responses using macOS local TTS.")
    p_repl.add_argument("--no-earcons", action="store_true", help="Disable macOS audio earcons.")
    p_repl.add_argument("--no-hud", action="store_true", help="Disable the native floating macOS status HUD.")
    p_repl.add_argument("--stt-model", default=None, help="Override MLX Whisper model repo.")
    p_repl.add_argument("--llm-model", default=None, help="Override MLX Decision LLM repo.")
    p_repl.add_argument("--supervisor-model", default=None, help="Override MLX small Supervisor LLM repo.")
    p_repl.add_argument("--supervisor-mode", choices=["on_stop", "every_step"], default=None, help="Supervisor mode: on_stop (default) or every_step.")
    p_repl.add_argument("--no-supervisor", action="store_true", help="Disable the small LLM supervisor and use baseline stateful loop.")
    p_repl.add_argument("--ssh-target", default=None, help="Execute GUI/OS actions on a remote macOS VM (user@host).")

    p_logs = sub.add_parser("logs", help="Display recent commands and safety verdicts from the local audit log.")
    p_logs.add_argument("--limit", type=int, default=15, help="Number of recent entries to display (default: 15).")

    p_bench = sub.add_parser("benchmark", help="Run the 58-case live macOS VM production benchmark suite (zero simulation).")
    p_bench.add_argument("--llm-model", default=None, help="Override MLX Decision LLM repo to benchmark.")
    p_bench.add_argument("--supervisor-model", default=None, help="Override MLX small Supervisor LLM repo to benchmark.")
    p_bench.add_argument("--supervisor-mode", choices=["on_stop", "every_step"], default=None, help="Supervisor mode: on_stop (default) or every_step.")
    p_bench.add_argument("--no-supervisor", action="store_true", help="Disable the small LLM supervisor (baseline A/B mode).")
    p_bench.add_argument("--filter", dest="case_filter", default="", help="Only run cases matching substring in id or category.")
    p_bench.add_argument("--list", dest="list_cases", action="store_true", help="List all 58 live VM benchmark cases and exit without loading models.")
    p_bench.add_argument("--json-out", default=None, help="Optional path to save detailed JSON benchmark report.")
    p_bench.add_argument("--ssh-target", default=None, help="Remote macOS VM SSH target (user@host).")
    p_bench.add_argument("--browser", default=None, help="Target browser (default: Safari on remote VM, Helium locally).")
    p_bench.add_argument("--suite", choices=["full", "phase2", "phase3", "honest", "adm", "quick"], default="full", help="Suite size: full (58 tests), phase2 (8 tests), phase3 (10 tests), honest (6 tests), adm (4 tests), or quick (8 tests).")

    p_hw = sub.add_parser("hardware-test", help="Alias for `benchmark` (runs the live macOS VM test suite).")
    p_hw.add_argument("--llm-model", default=None, help="Override MLX Decision LLM repo.")
    p_hw.add_argument("--supervisor-model", default=None, help="Override MLX small Supervisor LLM repo.")
    p_hw.add_argument("--supervisor-mode", choices=["on_stop", "every_step"], default=None, help="Supervisor mode: on_stop (default) or every_step.")
    p_hw.add_argument("--no-supervisor", action="store_true", help="Disable the small LLM supervisor (baseline A/B mode).")
    p_hw.add_argument("--filter", dest="hw_filter", default="", help="Only run tests matching substring in id or category.")
    p_hw.add_argument("--json-out", default=None, help="Optional path to save detailed JSON report.")
    p_hw.add_argument("--ssh-target", default=None, help="Run GUI/OS actions against a remote macOS VM (user@host).")
    p_hw.add_argument("--browser", default=None, help="Target browser (default: Safari on remote VM, Helium locally).")
    p_hw.add_argument("--suite", choices=["full", "phase2", "phase3", "honest", "adm", "quick"], default="full", help="Suite size: full (58 tests), phase2 (8 tests), phase3 (10 tests), honest (6 tests), adm (4 tests), or quick (8 tests).")

    return parser


def main(argv: list[str] | None = None) -> None:
    parser = build_parser()
    args = parser.parse_args(argv)

    config = SkydiveConfig()
    if getattr(args, "stt_model", None):
        config.stt_model = args.stt_model
    if getattr(args, "llm_model", None):
        config.llm_model = args.llm_model
    if getattr(args, "supervisor_model", None):
        config.supervisor_model = args.supervisor_model
    if getattr(args, "supervisor_mode", None):
        config.supervisor_mode = args.supervisor_mode
    if getattr(args, "no_supervisor", False):
        config.supervisor_enabled = False
    if getattr(args, "ssh_target", None):
        config.ssh_target = args.ssh_target
    if getattr(args, "speak", False):
        config.speak_responses = True
    if getattr(args, "no_earcons", False):
        config.earcons = False
    if getattr(args, "no_hud", False):
        config.hud_enabled = False
    if getattr(args, "yes", False):
        config.auto_approve_all = True
    if getattr(args, "mode", None):
        config.voice_mode = args.mode

    if args.subcommand == "doctor":
        code = cmd_doctor(config, prompt_permissions=args.prompt)
    elif args.subcommand == "run":
        code = cmd_run(config, text=args.text, audio_path=args.audio_path)
    elif args.subcommand == "listen":
        code = cmd_listen(config)
    elif args.subcommand == "repl":
        code = cmd_repl(config)
    elif args.subcommand == "logs":
        code = cmd_logs(config, limit=args.limit)
    elif args.subcommand == "benchmark":
        from skydive.benchmark import get_benchmark_cases, run_vm_benchmark

        if args.list_cases:
            fb = FeedbackManager(earcons=False)
            cases = get_benchmark_cases(suite=args.suite, case_filter=args.case_filter)
            tbl = Table(title=f"Skydive Live VM Benchmark Cases ({len(cases)})")
            tbl.add_column("#", style="dim")
            tbl.add_column("ID", style="bold")
            tbl.add_column("Category", style="cyan")
            tbl.add_column("Description")
            for idx, c in enumerate(cases, start=1):
                tbl.add_row(str(idx), c.id, c.category, c.description)
            fb.console.print(tbl)
            code = 0
        else:
            report = run_vm_benchmark(
                model_id=config.llm_model,
                test_filter=args.case_filter,
                json_out=args.json_out,
                ssh_target=config.ssh_target,
                browser=getattr(args, "browser", None),
                suite=args.suite,
                supervisor_model=config.supervisor_model,
                use_supervisor=config.supervisor_enabled,
                supervisor_mode=config.supervisor_mode,
            )
            code = 0 if report.passed_count == report.total_count else 1
    elif args.subcommand == "hardware-test":
        from skydive.benchmark import run_vm_benchmark

        hw_report = run_vm_benchmark(
            model_id=config.llm_model,
            test_filter=args.hw_filter,
            json_out=args.json_out,
            ssh_target=config.ssh_target,
            browser=getattr(args, "browser", None),
            suite=getattr(args, "suite", "full"),
            supervisor_model=config.supervisor_model,
            use_supervisor=config.supervisor_enabled,
            supervisor_mode=config.supervisor_mode,
        )
        code = 0 if hw_report.passed_count == hw_report.total_count else 1
    else:
        code = 2

    sys.exit(code)


if __name__ == "__main__":
    main()
