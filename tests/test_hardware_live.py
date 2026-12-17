"""Live real-hardware / VM macOS E2E pytest entrypoint (gated by SKYDIVE_RUN_HARDWARE=1)."""

import os

import pytest

from skydive.benchmark import run_vm_benchmark


@pytest.mark.hardware
@pytest.mark.skipif(
    os.getenv("SKYDIVE_RUN_HARDWARE") != "1",
    reason="Set SKYDIVE_RUN_HARDWARE=1 to run the live macOS VM test suite",
)
def test_live_hardware_suite():
    report = run_vm_benchmark(
        ssh_target=os.getenv("SKYDIVE_SSH_TARGET", "").strip() or None,
        browser=os.getenv("SKYDIVE_HARDWARE_BROWSER", "").strip() or None,
        suite=os.getenv("SKYDIVE_HARDWARE_SUITE", "full").strip() or "full",
    )
    min_required = max(1, int(report.total_count * 0.9))
    assert report.passed_count >= min_required, (
        f"Live VM suite scored {report.passed_count}/{report.total_count}: "
        + "; ".join(f"{o.id}={'PASS' if o.passed else 'FAIL'}({o.detail})" for o in report.outcomes)
    )
