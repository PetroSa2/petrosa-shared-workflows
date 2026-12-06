"""Tests for the image tag guard's registry outcomes and log handling."""

import os
import subprocess
from pathlib import Path

SCRIPT = Path(__file__).resolve().parents[1] / "scripts" / "check_image_tags.sh"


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
    return subprocess.run(
        ["bash", str(SCRIPT), "docker.io/example/service:v1"],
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
