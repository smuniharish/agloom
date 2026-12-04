"""Durable recovery after a real process crash, using a SQLite checkpointer."""

from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path

import pytest

from crash_scenario import CRASH_EXIT_CODE

SCENARIO = Path(__file__).with_name("crash_scenario.py")


def run(mode: str, flavor: str, directory: Path) -> subprocess.CompletedProcess[str]:
    environment = {
        **os.environ,
        "PYTHONPATH": os.pathsep.join(
            [str(SCENARIO.parent), os.environ.get("PYTHONPATH", "")]
        ),
    }
    return subprocess.run(
        [sys.executable, str(SCENARIO), mode, flavor, str(directory)],
        capture_output=True,
        text=True,
        timeout=120,
        env=environment,
        check=False,
    )


@pytest.mark.parametrize("flavor", ["sync", "async"])
def test_a_crashed_run_resumes_in_a_new_process_without_repeating_work(
    flavor: str, tmp_path: Path
) -> None:
    crashed = run("crash", flavor, tmp_path)
    assert crashed.returncode == CRASH_EXIT_CODE, crashed.stderr
    ledger = tmp_path / "ledger.txt"
    assert ledger.read_text(encoding="utf-8").splitlines() == ["fact"]

    resumed = run("resume", flavor, tmp_path)
    assert resumed.returncode == 0, resumed.stderr
    assert resumed.stdout.strip().splitlines()[-1] == "recovered"
    # The researcher's tool completed before the crash and is not run again.
    assert ledger.read_text(encoding="utf-8").splitlines() == ["fact"]
