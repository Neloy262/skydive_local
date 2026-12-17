# Skydive Local — Apple Silicon Voice Computer-Use Agent

A 100% local, English-only production voice computer-use agent for macOS on Apple Silicon (designed for M-series Macs with 16 GB unified memory).

## Architecture

```text
[Push-to-Talk (Right Option) or VAD via AVFoundation]
                        │  16 kHz mono PCM WAV
                        ▼
     [Local English STT: mlx-whisper (whisper-small.en-mlx, ~0.5 GB)]
        ├── Dynamic macOS installed-app vocabulary prompt + tight temperature cap
        └── RMS/duration silence anti-hallucination gate + spoken cancel guard
                        ▼
     [Agent Loop: Observe -> Decide -> Safety Gate -> Act -> Observe]
        ├── Decision Model: mlx-lm (mlx-community/Qwen3-4B-Instruct-2507-4bit, ~2.3 GB)
        │     └── Zero-cold-start Prefix KV Cache pre-warming (~95% prefix reuse)
        ├── Auto-Context: Live Frontmost Window UI + Active Selected Text + rolling 5-turn memory
        ├── 17 Tools: Apps, Deep Links, Web Search, Browser Tabs, Window Tiling, Vision OCR, Smooth Scroll, AX UI, System
        ├── Defense-in-Depth Safety: SAFE vs CONFIRM vs BLOCKED + ChatML token stripping + Prompt-Injection & Pipe-to-Shell Guard
        ├── Native Swift Bridge (bin/mac_bridge): AVFoundation, HID hotkeys, NSWorkspace, AXUIElement, Window Tiling, Vision OCR, CGEvent Scroll, Animated HUD
        └── Feedback & Audit: Pulsing frosted-glass macOS HUD pill + Markdown-free natural TTS + voice barge-in + secret-redacted JSONL audit log
```

Total unified memory footprint: **~3.8 GB** (both models stay warm in unified memory, **3.36 GB** peak Metal memory for the decision model with **94.9%** KV prefix cache reuse).

## Quickstart

1. **Install dependencies & compile the native Swift macOS bridge:**
   ```bash
   uv sync --python 3.12 --extra dev
   make build-bridge
   ```

2. **Check system status and grant macOS permissions:**
   ```bash
   uv run skydive doctor --prompt
   ```
   Grant your terminal app (e.g., Terminal, iTerm2, Ghostty, Rex, VS Code) access in:
   - **System Settings -> Privacy & Security -> Microphone** (for voice recording)
   - **System Settings -> Privacy & Security -> Accessibility** (for UI tree inspection, selected text, window tiling, clicking, scrolling, and typing)
   - **System Settings -> Privacy & Security -> Screen & System Audio Recording** (optional — only needed for `inspect_screen_ocr` Apple Vision OCR fallback on custom canvas/WebGL apps)

3. **Start the voice agent:**
   ```bash
   uv run skydive listen
   ```
   - **Push-to-Talk (default):** Hold **Right Option (`⌥`)** anywhere on macOS, speak your command in English, and release.
   - **Spoken Self-Repair & Mid-Utterance Cancel:** Say *"Open Safari — wait no, open Brave"* to self-correct, or end with *"scratch that, never mind"* to cancel with zero actions taken.
   - **Floating Animated macOS HUD:** A non-activating frosted-glass status pill with pulsing activity indicators and step/latency badges floats over all Spaces/fullscreen apps without stealing focus (disable with `--no-hud` or `SKYDIVE_NO_HUD=1`).
   - **Hands-Free VAD mode:** `uv run skydive listen --mode vad`
   - **Emergency Kill-Switch:** Press **Left Option + Right Option** together at any time to immediately abort execution.
   - **Natural Spoken Replies & Voice Barge-In:** Add `--speak` to hear responses via local macOS `say` (automatically strips Markdown symbols and long URLs); pressing Right Option immediately interrupts ongoing speech.

## Other CLI Modes

- **One-shot text command:**
  ```bash
  uv run skydive run "Snap this window to the left half, then open Safari and snap it to the right half"
  ```
- **One-shot pre-recorded WAV command:**
  ```bash
  uv run skydive run --audio /path/to/command.wav
  ```
- **Hybrid text + voice REPL** (type a command, or press `Enter` on an empty line to speak):
  ```bash
  uv run skydive repl
  ```
- **Inspect recent command audit log:**
  ```bash
  uv run skydive logs --limit 15
  ```

## Key Capabilities (17 Local Tools)

- **Apps & Deep Links:** `open_app`, `search_in_app` (App Store, Maps, Dictionary, Notes, Finder, etc.), `quit_app`, `create_note`, `find_files`
- **Browser & Tabs:** `web_search` (Google, YouTube, GitHub, DuckDuckGo, Wikipedia), `open_url`, `browser_control` (`get_current_tab`, `back`, `forward`, `reload`, `new_tab`, `close_tab`, `next_tab`, `prev_tab`)
- **Window Management:** `window_control` (`left_half`, `right_half`, `top_half`, `bottom_half`, `maximize`, `center`, `minimize`, `fullscreen`, `restore` via Quartz top-left AX geometry)
- **GUI, Vision OCR & Scrolling:** `list_ui_elements`, `inspect_screen_ocr` (Apple Vision `VNRecognizeTextRequest` fallback for canvas/Electron/WebGL apps), `scroll_view` (window-centered CoreGraphics scrolling with refreshed viewport UI), `click_ui_element` (with `target_label` grounding + safe ID reconciliation and auto `cmd+a` overwrite on pre-filled inputs), `keyboard_input`
- **System, Active Selection & Power Tools:** `system_control` (`status`, `set_volume`, `mute`, `unmute`, `dark_mode_*`, `get_clipboard`, `set_clipboard`, `get_selected_text`, `notify`, `screenshot`, `open_settings`), `run_applescript` (confirm + prompt-injection guard), `run_shell` (confirm + destructive/pipe-to-shell/credential blocklist)

## Configuration & Model Overrides

Override default MLX models and behavior via CLI flags (`--stt-model`, `--llm-model`, `--no-hud`) or environment variables:

| Variable | Default | Notes |
| :--- | :--- | :--- |
| `SKYDIVE_STT_MODEL` | `mlx-community/whisper-small.en-mlx` | ~0.5 GB English-only STT with macOS app-vocabulary prompting |
| `SKYDIVE_LLM_MODEL` | `mlx-community/Qwen3-4B-Instruct-2507-4bit` | ~2.3 GB dedicated non-thinking function-calling model (alternative: `mlx-community/Qwen3-8B-4bit`) |
| `SKYDIVE_VOICE_MODE` | `ptt` | `ptt` (Right Option) or `vad` (hands-free) |
| `SKYDIVE_NO_HUD` | `0` | Set to `1` (or pass `--no-hud`) to disable the floating macOS HUD |
| `SKYDIVE_NO_AUDIT` | `0` | Set to `1` to disable local JSONL audit logging (override path via `SKYDIVE_AUDIT_LOG`) |
| `SKYDIVE_SSH_TARGET` | *(unset)* | Optional `user@host` macOS VM target for remote `mac_bridge` & OS execution |
| `SKYDIVE_MAX_STEPS` | `8` | Maximum tool steps per command |
| `SKYDIVE_HISTORY_TURNS` | `5` | Rolling cross-command session memory depth |

## Live macOS VM Computer-Use Benchmark (38 Real Scenarios)

Every computer-use benchmark scenario executes end-to-end against a real macOS target or macOS VM (zero simulated environments or mocked OS state), verified by ground-truth AX trees, Quartz window geometry, TextEdit/Notes/clipboard/volume inspection, and live Safari fixture HTTP event telemetry:

```bash
# List all 38 live VM scenarios across 12 categories (Phase 1 + Phase 2)
.venv/bin/skydive benchmark --list

# Run the full 38-case live suite against a macOS VM (Host M4 MLX Brain + VM Hands)
.venv/bin/skydive benchmark --ssh-target mahmud@192.168.64.6 --browser Safari --suite full

# Run the 8-case Phase 2 hardening suite (forms/menus, TextEdit Save sheet, multi-tab, 10-turn soak, recovery/STT gates)
.venv/bin/skydive benchmark --ssh-target mahmud@192.168.64.6 --browser Safari --suite phase2

# Run the 8-case quick live smoke suite or filter by name/category
.venv/bin/skydive benchmark --ssh-target mahmud@192.168.64.6 --browser Safari --suite quick
.venv/bin/skydive benchmark --ssh-target mahmud@192.168.64.6 --browser Safari --filter "Safari"
```

Verified live macOS 26.6.2 UTM VM + Safari results with default `Qwen3-4B-Instruct-2507-4bit`:
- **Phase 1 Suite (30 cases):** **30/30 (100.0%)** — Voice STT **4/4**, Native GUI **4/4**, Window Geometry **2/2**, Safari Internet **6/6**, Multi-Turn **3/3**, Safari Interactive Fixtures **6/6**, System & Files **3/3**, Safety & Security **2/2**
- **Phase 2 Suite (`--suite phase2`, 8 cases):** **8/8 (100.0%)** — Phase 2: Forms & Menus **3/3**, Phase 2: Multi-Tab **1/1**, Phase 2: Long Soak **1/1** (10/10 turns + KV cache active), Phase 2: Error Recovery **3/3**
- **Quick Regression (`--suite quick`, 8 cases):** **8/8 (100.0%)**

## Running Tests & Remote VM Mode

Because macOS virtual machines (e.g. UTM / `Virtualization.framework`) do not expose Metal compute for MLX, Skydive supports a **"Host M4 MLX Brain + VM Hands"** mode via `--ssh-target user@host` (or `SKYDIVE_SSH_TARGET`). Whisper + Qwen3-4B run natively on your host Apple Silicon GPU while `bin/mac_bridge` and OS actions execute over persistent SSH inside the VM.

```bash
# Fast unit, Swift bridge, fixture server, and safety tests
.venv/bin/pytest -v -k "not e2e and not hardware" -W error::pytest.PytestUnhandledThreadExceptionWarning

# Check remote VM permissions & cross-compile/SHA-256 sync mac_bridge
.venv/bin/skydive doctor --ssh-target mahmud@192.168.64.6

# Run the 8-test quick live suite (`hardware-test` aliases `benchmark --suite quick`)
.venv/bin/skydive hardware-test --ssh-target mahmud@192.168.64.6 --browser Safari

# Run the live VM suite via pytest
SKYDIVE_RUN_HARDWARE=1 SKYDIVE_SSH_TARGET=mahmud@192.168.64.6 .venv/bin/pytest -v -m hardware

# Full local MLX end-to-end test (synthesizes spoken WAV -> Whisper -> Decision LLM -> macOS tool)
SKYDIVE_RUN_E2E=1 .venv/bin/pytest -v -m e2e
```
