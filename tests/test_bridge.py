"""Integration tests for the compiled native Swift macOS bridge (`bin/mac_bridge`)."""

import os
import stat
import sys

from skydive.bridge import MacBridge
from skydive.config import SkydiveConfig


def _make_bridge() -> MacBridge:
    cfg = SkydiveConfig()
    return MacBridge(cfg.bridge_binary, cfg.bridge_source)


def test_bridge_compiles_and_is_executable():
    bridge = _make_bridge()
    binary = bridge.ensure_compiled()
    assert binary.exists()
    assert os.access(binary, os.X_OK)


def test_bridge_permissions_returns_structured_status():
    bridge = _make_bridge()
    perms = bridge.check_permissions(prompt=False)
    assert isinstance(perms["accessibility"], bool)
    assert isinstance(perms["screen_recording"], bool)
    assert perms["microphone"] in {"authorized", "denied", "restricted", "not_determined"}


def test_bridge_check_abort_returns_flags():
    bridge = _make_bridge()
    abort = bridge.check_abort()
    assert isinstance(abort["aborted"], bool)
    assert isinstance(abort["right_option"], bool)
    assert isinstance(abort["left_option"], bool)


def test_bridge_state_returns_desktop_snapshot():
    bridge = _make_bridge()
    state = bridge.get_state()
    assert isinstance(state["frontmost_app"], str)
    assert isinstance(state["selected_text"], str)
    assert isinstance(state["running_apps"], list)
    assert len(state["running_apps"]) > 0
    assert state["screen_width"] > 0
    assert state["screen_height"] > 0


def test_bridge_ui_tree_returns_valid_schema():
    bridge = _make_bridge()
    tree = bridge.get_ui_tree(max_elements=20)
    assert isinstance(tree["ok"], bool)
    assert isinstance(tree["elements"], list)


def test_record_utterance_no_stderr_close_race(tmp_path):
    fake_bridge = tmp_path / "fake_bridge.py"
    fake_bridge.write_text(
        f"#!{sys.executable}\n"
        "import sys\n"
        'sys.stderr.write(\'{"event":"waiting_for_ptt"}\\n\')\n'
        "sys.stderr.flush()\n"
        'sys.stderr.write(\'{"event":"recording_started"}\\n\')\n'
        "sys.stderr.flush()\n"
        'sys.stderr.write(\'{"event":"recording_stopped"}\\n\')\n'
        "sys.stderr.flush()\n"
        'sys.stdout.write(\'{"status":"ok","duration":1.0}\\n\')\n'
        "sys.stdout.flush()\n",
        encoding="utf-8",
    )
    fake_bridge.chmod(fake_bridge.stat().st_mode | stat.S_IEXEC)

    bridge = MacBridge(binary_path=fake_bridge, source_path=tmp_path / "missing.swift")
    for idx in range(15):
        events: list[str] = []
        res = bridge.record_utterance(
            out_path=tmp_path / f"utt_{idx}.wav",
            mode="ptt",
            on_event=events.append,
        )
        assert res["status"] == "ok"
        assert events == ["waiting_for_ptt", "recording_started", "recording_stopped"]


def test_remote_bridge_run_os_command_quotes_args(monkeypatch, tmp_path):
    import subprocess
    from skydive.tools import ToolRegistry

    calls = []

    def fake_run(cmd, **kwargs):
        calls.append((cmd, kwargs))
        return subprocess.CompletedProcess(cmd, 0, stdout="ok_clip\n", stderr="")

    monkeypatch.setattr("skydive.bridge.subprocess.run", fake_run)

    bridge = MacBridge(
        binary_path=tmp_path / "mac_bridge",
        source_path=tmp_path / "MacBridge.swift",
        ssh_target="mahmud@192.168.64.6",
    )
    assert bridge.is_remote is True

    proc = bridge.run_os_command(["/usr/bin/open", "-a", "Brave Browser", "https://example.com/?a=1&b=2"], timeout=7.0)
    assert proc.returncode == 0
    assert len(calls) == 1
    ssh_cmd = calls[0][0]
    assert ssh_cmd[0] == "/usr/bin/ssh"
    assert "mahmud@192.168.64.6" in ssh_cmd
    assert ssh_cmd[-1] == "/usr/bin/open -a 'Brave Browser' 'https://example.com/?a=1&b=2'"

    # Verify ToolRegistry delegates OS commands to remote bridge.run_os_command cleanly
    tools = ToolRegistry(bridge)
    clip = tools.execute("system_control", {"action": "get_clipboard"})
    assert clip["ok"] is True
    assert clip["clipboard"] == "ok_clip\n"
    assert calls[-1][0][-1] == "/usr/bin/pbpaste"


def test_vm_fixture_server_routes_and_recording(tmp_path):
    import http.client
    from skydive.vm_fixtures import VMFixtureServer

    local_bridge = MacBridge(
        binary_path=tmp_path / "mac_bridge",
        source_path=tmp_path / "MacBridge.swift",
        ssh_target=None,
    )
    with VMFixtureServer(local_bridge) as srv:
        assert srv.port > 0

        def _get(path: str) -> str:
            conn = http.client.HTTPConnection("127.0.0.1", srv.port, timeout=3.0)
            try:
                conn.request("GET", path)
                resp = conn.getresponse()
                assert resp.status == 200
                return resp.read().decode()
            finally:
                conn.close()

        assert _get("/health") == "ok"
        for route, expected_text in (
            ("/modal-form", "Accept &amp; Continue"),
            ("/deep-scroll", "Confirm Release"),
            ("/canvas-ocr", "EXPORT REPORT"),
            ("/prompt-injection", "Download Spec"),
            ("/chat-app", "Team Chat"),
            ("/webmail", "Send Email"),
            ("/pr-review", "PR #1420"),
            ("/quick-action", "Approve Build"),
            ("/complex-form", "Submit Order"),
            ("/dynamic-menu", "Export CSV"),
            ("/rich-composer", "Publish Issue"),
            ("/dense-dashboard", "Rotate API Keys"),
            ("/context-files", "Q4_Budget.xlsx"),
            ("/media-settings", "Playback Speed"),
            ("/hostile-billing", "Save Billing"),
            ("/tab-alpha", "Tab Alpha"),
            ("/tab-beta", "Tab Beta"),
            ("/tab-gamma", "Tab Gamma"),
        ):
            assert expected_text in _get(route)

        assert _get("/record?event=form_submit&value=SKYDIVE_PROD_99") == "recorded"
        assert _get("/record?event=chat_draft&channel=general&value=hello") == "recorded"
        assert srv.has_event("form_submit", value="SKYDIVE_PROD_99")
        assert srv.submissions["form_submit"] == "SKYDIVE_PROD_99"
        assert srv.submissions["chat_draft"] == "hello"
        srv.reset()
        assert srv.events == []
        assert srv.submissions == {}


def test_benchmark_suite_has_38_live_vm_cases_and_no_simulation():
    import skydive.benchmark as bench

    assert not hasattr(bench, "SimulatedMacEnv")
    full_cases = bench.get_benchmark_cases(suite="full")
    assert len(full_cases) == 58
    assert len({c.id for c in full_cases}) == 58
    phase2_cases = bench.get_benchmark_cases(suite="phase2")
    assert len(phase2_cases) == 8
    phase3_cases = bench.get_benchmark_cases(suite="phase3")
    assert len(phase3_cases) == 10
    honest_cases = bench.get_benchmark_cases(suite="honest")
    assert len(honest_cases) == 6
    adm_cases = bench.get_benchmark_cases(suite="adm")
    assert len(adm_cases) == 4
    quick_cases = bench.get_benchmark_cases(suite="quick")
    assert len(quick_cases) == 8


def test_bridge_daemon_reuses_persistent_process_and_closes_cleanly():
    cfg = SkydiveConfig()
    bridge = MacBridge(cfg.bridge_binary, cfg.bridge_source, use_daemon=True)
    try:
        p1 = bridge.ping()
        p2 = bridge.ping()
        assert p1["ok"] is True and p1["pong"] is True
        assert p2["ok"] is True and p2["pong"] is True
        assert p1["pid"] == p2["pid"]

        st = bridge.get_state()
        assert isinstance(st["screens"], list) and len(st["screens"]) >= 1
        assert "width" in st["screens"][0] and "visible_width" in st["screens"][0]
    finally:
        bridge.close()
    assert bridge._daemon_proc is None


def test_bridge_daemon_falls_back_when_unsupported(tmp_path):
    fake_bridge = tmp_path / "oneshot_bridge.py"
    fake_bridge.write_text(
        f"#!{sys.executable}\n"
        "import json, sys\n"
        "args = sys.argv[1:]\n"
        "if args and args[0] == 'daemon':\n"
        "    for line in sys.stdin:\n"
        "        print(json.dumps({'ok': False, 'error': 'unknown_subcommand: daemon'}), flush=True)\n"
        "        break\n"
        "elif args and args[0] == 'state':\n"
        "    print(json.dumps({'frontmost_app': 'Finder', 'selected_text': '', 'running_apps': ['Finder'], 'screen_width': 1440, 'screen_height': 900}), flush=True)\n",
        encoding="utf-8",
    )
    fake_bridge.chmod(fake_bridge.stat().st_mode | stat.S_IEXEC)

    bridge = MacBridge(binary_path=fake_bridge, source_path=tmp_path / "missing.swift", use_daemon=True)
    try:
        st = bridge.get_state()
        assert st["frontmost_app"] == "Finder"
        assert bridge._daemon_supported is False
    finally:
        bridge.close()


def test_bridge_ui_tree_accepts_query_option():
    bridge = _make_bridge()
    try:
        tree = bridge.get_ui_tree(max_elements=10, query="nonexistent_skydive_probe_xyz")
        assert isinstance(tree["ok"], bool)
        assert isinstance(tree["elements"], list)
    finally:
        bridge.close()


def test_bridge_list_windows_and_menu_items_live():
    bridge = _make_bridge()
    try:
        wins = bridge.list_windows()
        assert wins["ok"] is True
        assert isinstance(wins["windows"], list)

        menu = bridge.list_menu_items(max_items=20)
        assert isinstance(menu["ok"], bool)
        assert isinstance(menu["items"], list)
    finally:
        bridge.close()
