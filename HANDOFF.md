# Skydive Local — Agent Handoff

## 1. Project Summary & Current Status

- **Project:** `skydive` (`v0.1.0`) — a 100% local, English-only voice computer-use agent for macOS on Apple Silicon (designed for M-series Macs with 16 GB unified memory).
- **Workspace:** `/Users/neloy/Projects/skydive_local`
- **Repository Status:** **Not yet initialized as a git repository** (`git status` returns `not a git repository`).
- **Runtime Stack:**
  - Python `3.12` (`.venv`, managed via `uv`; `requires-python = ">=3.11,<3.13"`).
  - Local MLX Speech-to-Text (`mlx-whisper`, default `mlx-community/whisper-small.en-mlx`, ~0.5 GB) with installed-app vocabulary prompting and RMS/duration anti-hallucination gate.
  - Local MLX Decision LLM (`mlx-lm`, default `mlx-community/Qwen3-4B-Instruct-2507-4bit`, ~2.3 GB, ~3.36 GB peak Metal memory, ~94.9% KV prefix cache reuse; ~3.8 GB combined unified memory).
  - Native Swift macOS bridge ([macos/MacBridge.swift](file:///Users/neloy/Projects/skydive_local/macos/MacBridge.swift) -> `bin/mac_bridge`).
- **Hardware Constraint:** Host is an Apple M4 (16 GB RAM). **Never run two MLX LLM processes in parallel**; always run live benchmarks sequentially.

---

## 2. Repository Map

| File | Lines | Responsibility |
| :--- | ---: | :--- |
| [src/skydive/agent.py](file:///Users/neloy/Projects/skydive_local/src/skydive/agent.py) | 597 | Core `Observe -> Decide -> Safety Gate -> Act -> Observe` loop, rolling 5-turn session memory, batch tool-call deduplication, turn progress injection, abort kill-switch checks. |
| [src/skydive/tools.py](file:///Users/neloy/Projects/skydive_local/src/skydive/tools.py) | 2,093 | 17 local macOS/browser/GUI/system tools (`open_app`, `search_in_app`, `quit_app`, `create_note`, `find_files`, `web_search`, `open_url`, `browser_control`, `window_control`, `list_ui_elements`, `inspect_screen_ocr`, `scroll_view`, `click_ui_element`, `keyboard_input`, `system_control`, `run_applescript`, `run_shell`), post-action UI observation & hints, cross-step browser tab reuse. |
| [src/skydive/llm.py](file:///Users/neloy/Projects/skydive_local/src/skydive/llm.py) | 483 | `mlx-lm` wrapper, KV prefix cache pre-warming, tool-call parser (JSON / XML / Python-style fallbacks + `<think>` stripping). |
| [src/skydive/stt.py](file:///Users/neloy/Projects/skydive_local/src/skydive/stt.py) | 230 | `mlx-whisper` wrapper, dynamic macOS app vocabulary prompt, RMS/duration silence rejection, spoken cancel & mid-utterance self-repair detection. |
| [src/skydive/safety.py](file:///Users/neloy/Projects/skydive_local/src/skydive/safety.py) | 210 | `SAFE` / `CONFIRM` / `BLOCKED` classifier, shell/credential/pipe-to-shell blocklist, high-impact UI label patterns (`\bsubmit\b`, etc.), prompt-injection & ChatML token stripping. |
| [src/skydive/bridge.py](file:///Users/neloy/Projects/skydive_local/src/skydive/bridge.py) | 401 | Python wrapper over `bin/mac_bridge`, supporting local execution and persistent remote SSH execution (`--ssh-target`) with SHA-256 binary sync. |
| [src/skydive/cli.py](file:///Users/neloy/Projects/skydive_local/src/skydive/cli.py) | 544 | CLI entry point (`doctor`, `listen`, `run`, `repl`, `logs`, `benchmark`, `hardware-test`). |
| [src/skydive/benchmark.py](file:///Users/neloy/Projects/skydive_local/src/skydive/benchmark.py) | 1,516 | 38 real live macOS / VM end-to-end scenarios (`--suite full` = 38, `--suite phase2` = 8, `--suite quick` = 8, plus `--filter`). |
| [src/skydive/vm_fixtures.py](file:///Users/neloy/Projects/skydive_local/src/skydive/vm_fixtures.py) | 593 | Local HTTP interactive HTML fixture server with event telemetry (13 routes including `/complex-form`, `/dynamic-menu`, `/tab-alpha`, `/tab-beta`, `/tab-gamma`). |
| [src/skydive/config.py](file:///Users/neloy/Projects/skydive_local/src/skydive/config.py) | 73 | Model defaults and environment variable configuration (`SKYDIVE_*`). |
| [src/skydive/audit.py](file:///Users/neloy/Projects/skydive_local/src/skydive/audit.py) | 101 | Secret-redacted local JSONL command audit logger. |
| [src/skydive/feedback.py](file:///Users/neloy/Projects/skydive_local/src/skydive/feedback.py) | 201 | Local macOS `say` TTS, Markdown/URL stripping, and voice barge-in handling. |
| [src/skydive/hud.py](file:///Users/neloy/Projects/skydive_local/src/skydive/hud.py) | 111 | Floating frosted-glass HUD integration over `mac_bridge`. |
| [src/skydive/hardware_test.py](file:///Users/neloy/Projects/skydive_local/src/skydive/hardware_test.py) | 15 | Quick live suite alias helpers. |
| [macos/MacBridge.swift](file:///Users/neloy/Projects/skydive_local/macos/MacBridge.swift) | 1,880 | Native Swift CLI (`AVFoundation` PTT/VAD audio capture, HID Right-Option / kill-switch, `NSWorkspace`, `AXUIElement` tree/click/type/hotkey, Quartz window tiling, Apple Vision OCR, `CGEvent` scroll, animated floating HUD). |
| [tests/test_tools_safety.py](file:///Users/neloy/Projects/skydive_local/tests/test_tools_safety.py) | 1,132 | Tool schemas, safety classifier, browser/tab reuse, UI hints, audit/STT/feedback unit tests. |
| [tests/test_bridge.py](file:///Users/neloy/Projects/skydive_local/tests/test_bridge.py) | 181 | Swift bridge build/permissions/UI tree tests, fixture server route test, 38-case suite check. |
| [tests/test_parser.py](file:///Users/neloy/Projects/skydive_local/tests/test_parser.py) | 92 | Decision LLM tool-call parser and `<think>` block stripping tests. |
| [tests/test_e2e_pipeline.py](file:///Users/neloy/Projects/skydive_local/tests/test_e2e_pipeline.py) | 61 | Full local MLX pipeline test (`@pytest.mark.e2e`). |
| [tests/test_hardware_live.py](file:///Users/neloy/Projects/skydive_local/tests/test_hardware_live.py) | 25 | Live macOS hardware test wrapper (`@pytest.mark.hardware`). |
| [Makefile](file:///Users/neloy/Projects/skydive_local/Makefile) | 24 | Build, sync, test, and run shortcuts. |
| [pyproject.toml](file:///Users/neloy/Projects/skydive_local/pyproject.toml) | 35 | Package metadata, dependencies, and pytest markers (`e2e`, `hardware`). |
| [README.md](file:///Users/neloy/Projects/skydive_local/README.md) | 140 | Architecture overview, setup instructions, tool inventory, and verified benchmark results. |

---

## 3. Remote macOS VM Setup ("Host MLX Brain + VM Hands")

Because macOS virtual machines (UTM / `Virtualization.framework`) do not expose Metal compute for MLX, Skydive runs MLX Whisper + `Qwen3-4B-Instruct-2507-4bit` on the **host M4 GPU** while `bin/mac_bridge` and OS commands execute inside the **guest VM** over persistent SSH:

- **VM Target:** UTM macOS `26.6.2` (`arm64`, `4 GB RAM`) at `mahmud@192.168.64.6`
- **SSH Auth:** Key-based / passwordless SSH configured via `~/.ssh/id_ed25519_skydive` and `~/.ssh/config` (no passwords stored in repo).
- **VM Browser Flag:** `--browser Safari`
- **Sync & Verify VM Permissions:**
  ```bash
  .venv/bin/skydive doctor --ssh-target mahmud@192.168.64.6
  ```

---

## 4. Verified Test & Benchmark Baseline

- **Unit & Bridge `pytest` Suite:**
  ```bash
  .venv/bin/pytest -v -k "not e2e and not hardware" -W error::pytest.PytestUnhandledThreadExceptionWarning
  ```
  - **Result:** **48 passed, 2 deselected** in `1.19s` (`e2e` and `hardware` marks excluded).
  - **Sandbox Note:** `test_vm_fixture_server_routes_and_recording` binds loopback TCP (`127.0.0.1`), which fails with `PermissionError` inside strict network-disabled sandboxes and must run with loopback access allowed.
- **Live VM Phase 1 (Original 30 Cases, Safari, `Qwen3-4B-Instruct-2507-4bit`):**
  - **Result:** **30/30 (100.0%)** — Voice STT `4/4`, Native GUI `4/4`, Window Geometry `2/2`, Safari Internet `6/6`, Multi-Turn `3/3`, Safari Interactive Fixtures `6/6`, System & Files `3/3`, Safety & Security `2/2`.
- **Live VM Phase 2 (`--suite phase2`, 8 Cases `#31–#38`, Safari, `Qwen3-4B-Instruct-2507-4bit`):**
  - **Result:** **8/8 (100.0%)** — Forms & Menus `3/3`, Multi-Tab `1/1`, Long Soak `1/1` (`10/10` consecutive turns, `kv_tokens=4213`), Error Recovery `3/3`.
- **Live VM Quick Regression (`--suite quick`, 8 Cases, Safari, `Qwen3-4B-Instruct-2507-4bit`):**
  - **Result:** **8/8 (100.0%)**.
- **Combined Run Note:** `--suite full` now contains all **38** scenarios (30 Phase 1 + 8 Phase 2); a single combined 38-case `--suite full` invocation has not yet been executed in one shot.

---

## 5. Recent Fixes Already Landed

- **Cross-Step Browser Tab Reuse (`src/skydive/tools.py`):** Added `_browser_focused_via_open_app`, `_is_blank_or_same_host_tab`, and a zero-TCC `cmd+l` fallback inside `_navigate_existing_browser_tab` so `open_app("Brave" | "Safari")` followed by `web_search` reuses the focused blank or same-host tab instead of opening duplicate tabs.
- **Expanded AX Clickable Roles (`macos/MacBridge.swift`):** Expanded `cmdClick` `pressableRoles` to `["AXLink", "AXButton", "AXCheckBox", "AXRadioButton", "AXMenuItem"]`.
- **Form, Save Sheet, and Post-Action UI Hints (`src/skydive/tools.py`):**
  - Suppressed repeated `double_click` hints on checkbox/radio interactions and added form submit follow-through hints.
  - Added `cmd+s` Save dialog hint inside `_keyboard_input`.
  - Added pre-filled input warning (`currently pre-filled with "..." — overwrite it BEFORE clicking Save/Submit`) inside `_observe_ui_after_action` when a new input field appears with a pre-filled value (e.g., `"Untitled"` in macOS Save sheets).
- **Phase 2 Fixtures & Suite (`src/skydive/vm_fixtures.py`, `src/skydive/benchmark.py`, `src/skydive/cli.py`):** Added interactive routes (`/complex-form`, `/dynamic-menu`, `/tab-alpha`, `/tab-beta`, `/tab-gamma`), 8 live VM scenarios (`#31–#38`), and `--suite phase2`.

---

## 6. Critical Gotchas & User Constraints

1. **Zero Simulated Computer-Use Benchmarks:** The user explicitly requires all computer-use benchmark scenarios to execute end-to-end against a real macOS / VM target — do not add mocked/simulated computer-use tests.
2. **Never Run `osascript` Against `TextEdit` Over SSH:** Calling `osascript -e 'tell application "TextEdit" ...'` over SSH hangs indefinitely on a macOS Automation TCC prompt. Use `open -a TextEdit` + AX click `"New Document"` (or `cmd+n`).
3. **TextEdit Save Sheet Default Path:** macOS TextEdit defaults `Where:` to `"TextEdit — iCloud"`, saving `.rtf` files under `~/Library/Mobile Documents/com~apple~TextEdit/Documents/`. Never run `find ~` (times out scanning `~/Library`); scope searches to `Desktop`, `Documents`, and `Library/Mobile Documents/com~apple~TextEdit/Documents` with `-maxdepth 2`.
4. **Safety Confirmation on `"Submit"` Buttons:** `_HIGH_IMPACT_UI_PATTERNS` in `src/skydive/safety.py` matches `\bsubmit\b`, triggering `RiskLevel.CONFIRM` when clicking buttons like `"Submit Order"`.
5. **VM Lock Screen & TCC Dialogs:** Never attempt to bypass `loginwindow` or dismiss/click macOS TCC permission dialogs programmatically; ask the user to unlock the VM if `loginwindow` is active.
6. **Single-LLM Memory Rule:** Never launch concurrent `mlx-lm` instances on the 16 GB host.

---

## 7. Key Commands

```bash
# Compile native Swift macOS bridge
make build-bridge

# Run unit, parser, safety, and bridge tests (requires loopback TCP for fixture server test)
.venv/bin/pytest -v -k "not e2e and not hardware" -W error::pytest.PytestUnhandledThreadExceptionWarning

# Check remote VM permissions & cross-compile/sync mac_bridge
.venv/bin/skydive doctor --ssh-target mahmud@192.168.64.6

# Live VM benchmarks (run sequentially)
.venv/bin/skydive benchmark --ssh-target mahmud@192.168.64.6 --browser Safari --suite phase2
.venv/bin/skydive benchmark --ssh-target mahmud@192.168.64.6 --browser Safari --suite quick
.venv/bin/skydive benchmark --ssh-target mahmud@192.168.64.6 --browser Safari --suite full
.venv/bin/skydive benchmark --ssh-target mahmud@192.168.64.6 --browser Safari --filter "vm_textedit_save_sheet_file_to_desktop"

# Local interactive usage
.venv/bin/skydive listen
.venv/bin/skydive run "Snap this window to the left half"
.venv/bin/skydive repl
.venv/bin/skydive logs --limit 15
```

---

## 8. Suggested Next Steps

1. Initialize git (`git init`) and create an initial baseline commit.
2. Run a single combined 38-case `--suite full` live VM pass and record the unified report.
3. Add a targeted unit test in [tests/test_tools_safety.py](file:///Users/neloy/Projects/skydive_local/tests/test_tools_safety.py) covering the pre-filled `value` overwrite warning in `_observe_ui_after_action`.
4. Validate Brave Browser tab-reuse and YouTube/form workflows directly on host macOS.
