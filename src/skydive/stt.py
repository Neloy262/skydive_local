"""Local English Speech-to-Text engine using Apple MLX Whisper."""

from __future__ import annotations

import time
import wave
from dataclasses import dataclass
from pathlib import Path

import numpy as np

MIN_AUDIO_DURATION_SEC = 0.30
MIN_PEAK_AMPLITUDE = 0.008
MIN_RMS_AMPLITUDE = 0.0018
NO_SPEECH_PROB_THRESHOLD = 0.75

_SILENCE_HALLUCINATIONS = {
    "thank you.",
    "thank you",
    "thanks for watching.",
    "thanks for watching",
    "you",
    "bye.",
    "bye",
}


@dataclass
class TranscriptionResult:
    text: str
    duration: float
    latency_ms: float = 0.0
    skipped_reason: str | None = None


def load_wav_16k(wav_path: str | Path) -> tuple[np.ndarray, float]:
    """Read a PCM WAV file via stdlib wave and return (float32 16kHz mono array, duration_sec)."""
    path = Path(wav_path)
    with wave.open(str(path), "rb") as wf:
        n_channels = wf.getnchannels()
        sampwidth = wf.getsampwidth()
        framerate = wf.getframerate()
        n_frames = wf.getnframes()

        if n_frames <= 0 or framerate <= 0:
            return np.zeros(0, dtype=np.float32), 0.0

        raw = wf.readframes(n_frames)

    if sampwidth == 2:
        samples = np.frombuffer(raw, dtype=np.int16).astype(np.float32) / 32768.0
    elif sampwidth == 4:
        samples = np.frombuffer(raw, dtype=np.int32).astype(np.float32) / 2147483648.0
    elif sampwidth == 1:
        samples = (np.frombuffer(raw, dtype=np.uint8).astype(np.float32) - 128.0) / 128.0
    else:
        raise ValueError(f"Unsupported WAV sample width: {sampwidth} bytes")

    if n_channels > 1:
        samples = samples.reshape(-1, n_channels).mean(axis=1)

    duration = float(len(samples)) / float(framerate)

    if framerate != 16000 and len(samples) > 1:
        target_len = max(1, int(round(len(samples) * 16000.0 / float(framerate))))
        old_idx = np.linspace(0.0, 1.0, num=len(samples), endpoint=True)
        new_idx = np.linspace(0.0, 1.0, num=target_len, endpoint=True)
        samples = np.interp(new_idx, old_idx, samples).astype(np.float32)

    return samples.astype(np.float32, copy=False), duration


_CORE_MACOS_VOCAB = [
    "macOS",
    "Finder",
    "Safari",
    "Brave",
    "Chrome",
    "Xcode",
    "Terminal",
    "Rex",
    "App Store",
    "System Settings",
    "YouTube",
    "GitHub",
    "Discord",
    "Slack",
    "Spotify",
    "VS Code",
    "Notes",
    "Calculator",
    "Wi-Fi",
    "Bluetooth",
]


def build_macos_vocabulary_prompt(max_chars: int = 240) -> str:
    """Build a compact Whisper initial_prompt biased toward installed macOS app names."""
    seen: set[str] = set()
    terms: list[str] = []

    def _add(term: str) -> None:
        cleaned = term.strip()
        if not cleaned or len(cleaned) > 32:
            return
        key = cleaned.lower()
        if key in seen:
            return
        seen.add(key)
        terms.append(cleaned)

    for base in _CORE_MACOS_VOCAB:
        _add(base)

    for app_dir in (Path("/Applications"), Path("/System/Applications")):
        try:
            if not app_dir.is_dir():
                continue
            for entry in sorted(app_dir.iterdir()):
                if entry.suffix.lower() == ".app":
                    _add(entry.stem)
        except OSError:
            continue

    prefix = "macOS commands and apps: "
    parts: list[str] = []
    current_len = len(prefix)
    for term in terms:
        sep = ", " if parts else ""
        if current_len + len(sep) + len(term) > max_chars:
            break
        parts.append(term)
        current_len += len(sep) + len(term)
    return (prefix + ", ".join(parts))[:max_chars]


class SpeechToText:
    def __init__(
        self,
        model_id: str = "mlx-community/whisper-small.en-mlx",
        initial_prompt: str | None = None,
    ) -> None:
        self.model_id = model_id
        self.initial_prompt = (
            initial_prompt if initial_prompt is not None else build_macos_vocabulary_prompt()
        )
        self._warmed_up = False

    def _is_english_only_model(self) -> bool:
        return ".en" in self.model_id.lower()

    def _transcribe_kwargs(self) -> dict:
        kwargs: dict = {
            "path_or_hf_repo": self.model_id,
            "condition_on_previous_text": False,
            "temperature": (0.0, 0.2),
        }
        if self.initial_prompt:
            kwargs["initial_prompt"] = self.initial_prompt
        if not self._is_english_only_model():
            kwargs["language"] = "en"
        return kwargs

    def warmup(self) -> float:
        """Load weights into Apple Silicon unified memory and compile Metal shaders."""
        import mlx_whisper

        t0 = time.perf_counter()
        dummy = np.zeros(8000, dtype=np.float32)
        mlx_whisper.transcribe(dummy, **self._transcribe_kwargs())
        self._warmed_up = True
        return (time.perf_counter() - t0) * 1000.0

    def transcribe_array(self, audio: np.ndarray, duration: float) -> TranscriptionResult:
        """Transcribe a 16kHz float32 mono numpy array with silence anti-hallucination gates."""
        if audio.size == 0 or duration < MIN_AUDIO_DURATION_SEC:
            return TranscriptionResult(
                text="",
                duration=duration,
                latency_ms=0.0,
                skipped_reason="silence_or_too_short",
            )

        peak = float(np.max(np.abs(audio)))
        rms = float(np.sqrt(np.mean(audio.astype(np.float64) ** 2)))
        if peak < MIN_PEAK_AMPLITUDE or rms < MIN_RMS_AMPLITUDE:
            return TranscriptionResult(
                text="",
                duration=duration,
                latency_ms=0.0,
                skipped_reason="silence_or_too_short",
            )

        import mlx_whisper

        t0 = time.perf_counter()
        result = mlx_whisper.transcribe(audio, **self._transcribe_kwargs())
        elapsed_ms = (time.perf_counter() - t0) * 1000.0
        self._warmed_up = True

        segments = result.get("segments") or []
        if segments and all(
            float(seg.get("no_speech_prob", 0.0)) > NO_SPEECH_PROB_THRESHOLD
            for seg in segments
        ):
            return TranscriptionResult(
                text="",
                duration=duration,
                latency_ms=elapsed_ms,
                skipped_reason="no_speech_detected",
            )

        text = str(result.get("text", "")).strip()
        if rms < 0.005 and text.lower() in _SILENCE_HALLUCINATIONS:
            return TranscriptionResult(
                text="",
                duration=duration,
                latency_ms=elapsed_ms,
                skipped_reason="low_energy_artifact",
            )

        return TranscriptionResult(
            text=text,
            duration=duration,
            latency_ms=elapsed_ms,
        )

    def transcribe_file(self, wav_path: str | Path) -> TranscriptionResult:
        audio, duration = load_wav_16k(wav_path)
        return self.transcribe_array(audio, duration)
