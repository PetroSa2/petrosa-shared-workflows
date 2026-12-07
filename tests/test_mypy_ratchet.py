"""Tests for the opt-in reusable-workflow Mypy baseline ratchet."""

import os
import subprocess
from pathlib import Path

import yaml

WORKFLOW = (
    Path(__file__).resolve().parents[1] / ".github" / "workflows" / "ci-pipeline.yml"
)
STEP_NAME = "Enforce Mypy baseline"


def workflow() -> dict:
    return yaml.safe_load(WORKFLOW.read_text(encoding="utf-8"))


def ratchet_step() -> dict:
    return next(
        step
        for step in workflow()["jobs"]["test"]["steps"]
        if step.get("name") == STEP_NAME
    )


def run_ratchet(
    tmp_path: Path,
    *,
    baseline: str = "2\n",
    mypy_output: str = "",
    mypy_exit: int = 0,
) -> subprocess.CompletedProcess[str]:
    baseline_file = tmp_path / "baseline.txt"
    baseline_file.write_text(baseline, encoding="utf-8")
    mypy = tmp_path / "mypy"
    mypy.write_text(
        "#!/bin/sh\nprintf '%b\\n' \"$MYPY_OUTPUT\"\nexit \"$MYPY_EXIT\"\n",
        encoding="utf-8",
    )
    mypy.chmod(0o755)
    env = {
        **os.environ,
        "MYPY_BIN": "mypy",
        "MYPY_BASELINE_FILE": str(baseline_file),
        "MYPY_OUTPUT": mypy_output,
        "MYPY_EXIT": str(mypy_exit),
        "PATH": f"{tmp_path}:{os.environ['PATH']}",
    }
    return subprocess.run(
        ["bash", "-c", ratchet_step()["run"]],
        cwd=tmp_path,
        capture_output=True,
        text=True,
        env=env,
        check=False,
    )


def test_ratchet_is_opt_in_and_defaults_off() -> None:
    inputs = workflow()[True]["workflow_call"]["inputs"]
    assert inputs["mypy-ratchet"]["type"] == "boolean"
    assert inputs["mypy-ratchet"]["required"] is False
    assert inputs["mypy-ratchet"]["default"] is False
    assert ratchet_step()["if"] == "inputs.mypy-ratchet == true"


def test_new_mypy_errors_fail_the_baseline(tmp_path: Path) -> None:
    result = run_ratchet(
        tmp_path,
        baseline="1\n",
        mypy_output="pkg/a.py:1: error: first [misc]\\npkg/b.py:2: error: second [misc]",
        mypy_exit=1,
    )
    assert result.returncode == 1
    assert "Mypy found 2 errors; baseline is 1" in result.stdout


def test_same_mypy_error_count_passes(tmp_path: Path) -> None:
    result = run_ratchet(
        tmp_path,
        mypy_output="pkg/a.py:1: error: first [misc]\\npkg/b.py:2: error: second [misc]",
        mypy_exit=1,
    )
    assert result.returncode == 0, result.stdout + result.stderr
    assert "matches baseline: 2" in result.stdout


def test_fewer_mypy_errors_pass_and_recommend_lower_baseline(tmp_path: Path) -> None:
    result = run_ratchet(
        tmp_path,
        mypy_output="pkg/a.py:1: error: first [misc]",
        mypy_exit=1,
    )
    assert result.returncode == 0, result.stdout + result.stderr
    assert "lower .github/mypy-baseline.txt" in result.stdout


def test_fatal_mypy_run_fails_closed(tmp_path: Path) -> None:
    result = run_ratchet(tmp_path, mypy_output="configuration error", mypy_exit=2)
    assert result.returncode == 1
    assert "could not complete" in result.stdout


def test_invalid_baseline_fails(tmp_path: Path) -> None:
    result = run_ratchet(tmp_path, baseline="two\n")
    assert result.returncode == 1
    assert "must contain one non-negative integer" in result.stdout
