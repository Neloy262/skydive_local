"""End-to-end local MLX pipeline verification (Speech WAV -> mlx-whisper -> Qwen3-8B -> macOS tool)."""

import os
import subprocess
from pathlib import Path

import pytest

from skydive.agent import SkydiveAgent
from skydive.bridge import MacBridge
from skydive.config import SkydiveConfig
from skydive.feedback import FeedbackManager
from skydive.llm import DecisionModel
from skydive.stt import SpeechToText, load_wav_16k
from skydive.tools import ToolRegistry


@pytest.mark.e2e
@pytest.mark.skipif(
    os.getenv("SKYDIVE_RUN_E2E") != "1",
    reason="Set SKYDIVE_RUN_E2E=1 to run full local MLX Whisper + Qwen3-8B end-to-end test",
)
def test_e2e_voice_to_decision_to_system_status(tmp_path: Path):
    wav_path = tmp_path / "e2e_cmd.wav"
    phrase = "Check my system status and tell me the current volume level"
    subprocess.run(
        [
            "/usr/bin/say",
            "-o",
            str(wav_path),
            "--data-format=LEI16@16000",
            phrase,
        ],
        check=True,
        timeout=15.0,
    )
    samples, duration = load_wav_16k(wav_path)
    assert samples.size > 16000 and duration > 1.0, (
        "macOS say wrote empty audio (run outside sandbox so com.apple.speech.synthesis is reachable)"
    )

    cfg = SkydiveConfig(earcons=False)
    stt = SpeechToText(cfg.stt_model)
    tr = stt.transcribe_file(wav_path)
    lower_tx = tr.text.lower()
    assert "volume" in lower_tx or "status" in lower_tx, f"Unexpected transcript: {tr.text!r}"

    bridge = MacBridge(cfg.bridge_binary, cfg.bridge_source)
    bridge.ensure_compiled()
    llm = DecisionModel(cfg.llm_model, temperature=0.0, max_tokens=512)
    tools = ToolRegistry(bridge)
    feedback = FeedbackManager(earcons=False)
    agent = SkydiveAgent(cfg, bridge, llm, tools, feedback)

    result = agent.run_command(tr.text)
    assert not result.aborted
    assert any(step.tool_name == "system_control" for step in result.steps), (
        f"Expected system_control tool call, got steps: {[s.tool_name for s in result.steps]}"
    )
    assert result.response.strip()
    assert any(word in result.response.lower() for word in ("volume", "percent", "%", "muted", "battery"))
