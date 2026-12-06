"""Workflow-level tests for the composite image tag promotion guard."""

import os
import subprocess
from pathlib import Path

import yaml

ACTION = (
    Path(__file__).resolve().parents[1]
    / ".github"
    / "actions"
    / "guard-image-tag"
    / "action.yml"
)

DOCKER_STUB = r"""#!/usr/bin/env bash
set -euo pipefail
printf '%s\n' "$*" >> "$CALL_LOG"
if [[ "$1 $2 $3" == "buildx imagetools inspect" ]]; then
  ref="$4"
  if [[ "$ref" == "$IMAGE:$CANDIDATE_TAG" ]]; then
    printf 'Name: %s\nDigest: %s\n' "$ref" "$CANDIDATE_DIGEST"
    exit 0
  fi
  if [[ "$ref" == "$IMAGE:$TARGET_TAG" ]]; then
    if [[ -f "$PROMOTED_FILE" ]]; then
      printf 'Name: %s\nDigest: %s\n' "$ref" "$CANDIDATE_DIGEST"
      exit 0
    fi
    if [[ "$TARGET_MODE" == "missing" ]]; then
      echo 'ERROR: no such manifest' >&2
      exit 1
    fi
    printf 'Name: %s\nDigest: %s\n' "$ref" "$TARGET_DIGEST"
    exit 0
  fi
fi
if [[ "$1 $2 $3" == "buildx imagetools create" ]]; then
  shift 3
  [[ "$1" == "--prefer-index=false" && "$2" == "--tag" && "$3" == "$IMAGE:$TARGET_TAG" && "$4" == "$IMAGE:$CANDIDATE_TAG" ]]
  touch "$PROMOTED_FILE"
  exit 0
fi
echo "unexpected docker arguments: $*" >&2
exit 2
"""

CURL_STUB = r"""#!/usr/bin/env bash
set -euo pipefail
url="${!#}"
case "$url" in
  *auth.docker.io/token*) echo '{"token":"test-token"}' ;;
  */manifests/*) printf '%s' "$REGISTRY_STATUS" ;;
  *) echo "unexpected curl URL: $url" >&2; exit 2 ;;
esac
"""


def guard_script() -> str:
    action = yaml.safe_load(ACTION.read_text(encoding="utf-8"))
    return action["runs"]["steps"][0]["run"]


def run_guard(
    tmp_path: Path,
    *,
    target_mode: str,
    target_digest: str = "sha256:" + "b" * 64,
    registry_status: str = "404",
) -> tuple[subprocess.CompletedProcess[str], list[str]]:
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    for name, body in (("docker", DOCKER_STUB), ("curl", CURL_STUB)):
        path = bin_dir / name
        path.write_text(body, encoding="utf-8")
        path.chmod(0o755)
    call_log = tmp_path / "calls.log"
    promoted = tmp_path / "promoted"
    candidate_digest = "sha256:" + "a" * 64
    env = {
        **os.environ,
        "PATH": f"{bin_dir}:{os.environ['PATH']}",
        "IMAGE": "yurisa2/petrosa-demo",
        "CANDIDATE_TAG": "candidate-abc-1",
        "TARGET_TAG": "v1.0.0-r42-abcdef0",
        "CANDIDATE_DIGEST": candidate_digest,
        "TARGET_DIGEST": candidate_digest if target_mode == "same" else target_digest,
        "TARGET_MODE": "present" if target_mode in {"same", "different"} else "missing",
        "REGISTRY_STATUS": registry_status,
        "CALL_LOG": str(call_log),
        "PROMOTED_FILE": str(promoted),
        "REGISTRY_USERNAME": "",
        "REGISTRY_TOKEN": "",
    }
    result = subprocess.run(
        ["bash", "-c", guard_script()],
        cwd=tmp_path,
        env=env,
        capture_output=True,
        text=True,
        check=False,
    )
    calls = call_log.read_text(encoding="utf-8").splitlines()
    return result, calls


def test_missing_target_tag_is_promoted_and_digest_verified(tmp_path: Path) -> None:
    result, calls = run_guard(tmp_path, target_mode="missing")
    assert result.returncode == 0, (result.stdout, result.stderr)
    assert "missing; candidate may be promoted" in result.stdout
    assert any("imagetools create" in call for call in calls)
    assert calls[-1].endswith("imagetools inspect yurisa2/petrosa-demo:v1.0.0-r42-abcdef0")


def test_same_digest_is_idempotent_without_promotion(tmp_path: Path) -> None:
    result, calls = run_guard(tmp_path, target_mode="same")
    assert result.returncode == 0, (result.stdout, result.stderr)
    assert "no promotion needed" in result.stdout
    assert not any("imagetools create" in call for call in calls)


def test_different_digest_fails_before_promotion(tmp_path: Path) -> None:
    result, calls = run_guard(tmp_path, target_mode="different")
    assert result.returncode == 1
    assert "already has different digest" in result.stdout
    assert not any("imagetools create" in call for call in calls)
