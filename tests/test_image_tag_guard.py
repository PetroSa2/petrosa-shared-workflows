"""Tests for the image tag guard's registry outcomes and log handling."""

import os
import subprocess
from pathlib import Path

import yaml

WORKFLOW = (
    Path(__file__).resolve().parents[1] / ".github" / "workflows" / "ci-pipeline.yml"
)


def guard_step() -> dict:
    job = yaml.safe_load(WORKFLOW.read_text(encoding="utf-8"))["jobs"]["build-and-push"]
    return next(
        s
        for s in job["steps"]
        if s["name"] == "Refuse to overwrite an existing image tag"
    )


def run_guard(tmp_path: Path, mode: str) -> subprocess.CompletedProcess[str]:
    docker = tmp_path / "docker"
    docker.write_text(
        "#!/bin/sh\n"
        'case "$MODE" in\n'
        '  existing) printf "Name: test\\nDigest: sha256:abc\\nAUTH_TOKEN=private\\n"; exit 0 ;;\n'
        '  missing) echo "ERROR: manifest unknown" >&2; exit 1 ;;\n'
        '  error) echo "transport lookup host not found; unauthorized AUTH_TOKEN=private" >&2; exit 1 ;;\n'
        "esac\n",
        encoding="utf-8",
    )
    docker.chmod(0o755)
    env = {**os.environ, "PATH": f"{tmp_path}:{os.environ['PATH']}", "MODE": mode}
    # A caller workspace holds only the caller repo: run the step's own
    # script from an empty directory so no file of this repo is available.
    workspace = tmp_path / "caller"
    workspace.mkdir()
    env["TAGS"] = "docker.io/example/service:v1"
    return subprocess.run(
        ["bash", "-c", guard_step()["run"]],
        cwd=workspace,
        capture_output=True,
        text=True,
        env=env,
        check=False,
    )


def test_missing_tag_is_allowed(tmp_path: Path) -> None:
    result = run_guard(tmp_path, "missing")
    assert result.returncode == 0
    assert "Tag docker.io/example/service:v1 is free." in result.stdout


def test_existing_tag_fails_without_echoing_registry_output(tmp_path: Path) -> None:
    result = run_guard(tmp_path, "existing")
    assert result.returncode == 1
    assert "already exists (digest sha256:abc)" in result.stdout
    assert "AUTH_TOKEN" not in result.stdout + result.stderr


def test_registry_error_fails_closed_without_echoing_details(tmp_path: Path) -> None:
    result = run_guard(tmp_path, "error")
    assert result.returncode == 1
    assert "Could not check whether" in result.stdout
    assert "AUTH_TOKEN" not in result.stdout + result.stderr


def test_guard_step_needs_no_file_from_this_repository() -> None:
    assert "scripts/" not in guard_step()["run"]
