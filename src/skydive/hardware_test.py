"""Backwards-compatible alias re-exporting the 30-case live VM suite from `skydive.benchmark`."""

from __future__ import annotations

from skydive.benchmark import (
    HardwareTestOutcome,
    HardwareTestReport,
    run_vm_benchmark as run_hardware_tests,
)

__all__ = [
    "HardwareTestOutcome",
    "HardwareTestReport",
    "run_hardware_tests",
]
