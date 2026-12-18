"""Workflow-level tests for the composite image tag promotion guard."""

import os
import subprocess
from dataclasses import dataclass
from pathlib import Path

import pytest
import yaml

ACTION = (
    Path(__file__).resolve().parents[1]
    / ".github"
    / "actions"
    / "guard-image-tag"
    / "action.yml"
)

CANDIDATE_DIGEST = "sha256:" + "a" * 64
OTHER_DIGEST = "sha256:" + "b" * 64
SUB_ONE = "c" * 64
SUB_TWO = "d" * 64

# The `[[ ... ]]` assertion needs an explicit `|| exit 1`: bash 3.2 ignores a failing `[[ ]]`
# under `set -e`, so without it the check would pass silently on macOS.
DOCKER_STUB = r"""#!/usr/bin/env bash
set -euo pipefail
printf '%s\n' "$*" >> "$CALL_LOG"

emit() {
  local ref="$1" digest="$2"
  if [[ "${INSPECT_FORMAT:-single}" == "index" ]]; then
    # Shaped like the real `docker buildx imagetools inspect` output of an image index: the
    # top-level Digest comes first and the sub-manifests are listed by name, with annotations
    # that mention other digests.
    printf 'Name:      docker.io/%s\n' "$ref"
    printf 'MediaType: application/vnd.oci.image.index.v1+json\n'
    printf 'Digest:    %s\n' "$digest"
    printf '           \nManifests: \n'
    printf '  Name:      docker.io/%s@sha256:%s\n' "$ref" "$SUB_ONE"
    printf '  MediaType: application/vnd.oci.image.manifest.v1+json\n'
    printf '  Platform:  linux/amd64\n\n'
    printf '  Name:      docker.io/%s@sha256:%s\n' "$ref" "$SUB_TWO"
    printf '  MediaType: application/vnd.oci.image.manifest.v1+json\n'
    printf '  Platform:  unknown/unknown\n'
    printf '    vnd.docker.reference.digest:              sha256:%s\n' "$SUB_ONE"
    printf '    vnd.docker.reference.type:                attestation-manifest\n'
  else
    printf 'Name: %s\nDigest: %s\n' "$ref" "$digest"
  fi
}

if [[ "$1 $2 $3" == "buildx imagetools inspect" ]]; then
  ref="$4"
  if [[ "$ref" == "$IMAGE:$CANDIDATE_TAG" ]]; then
    if [[ "${CANDIDATE_MODE:-ok}" == "fail" ]]; then
      echo 'ERROR: candidate not found' >&2
      exit 1
    fi
    if [[ "${CANDIDATE_MODE:-ok}" == "nodigest" ]]; then
      printf 'Name: %s\n' "$ref"
      exit 0
    fi
    emit "$ref" "$CANDIDATE_DIGEST"
    exit 0
  fi
  if [[ "$ref" == "$IMAGE:$TARGET_TAG" ]]; then
    if [[ -f "$PROMOTED_FILE" ]]; then
      if [[ "${PROMOTED_MODE:-ok}" == "fail" ]]; then
        echo 'ERROR: not found' >&2
        exit 1
      fi
      if [[ -n "${PROMOTED_FAILS:-}" ]]; then
        n=$(cat "$PROMOTED_FILE" 2>/dev/null || true)
        n=${n:-0}
        if (( n < PROMOTED_FAILS )); then
          echo $((n + 1)) > "$PROMOTED_FILE"
          echo 'ERROR: manifest lag' >&2
          exit 1
        fi
      fi
      emit "$ref" "${PROMOTED_DIGEST:-$CANDIDATE_DIGEST}"
      exit 0
    fi
    if [[ "$TARGET_MODE" == "missing" ]]; then
      echo 'ERROR: no such manifest' >&2
      exit 1
    fi
    if [[ "${TARGET_OUTPUT:-ok}" == "nodigest" ]]; then
      printf 'Name: %s\n' "$ref"
      exit 0
    fi
    emit "$ref" "$TARGET_DIGEST"
    exit 0
  fi
fi
if [[ "$1 $2 $3" == "buildx imagetools create" ]]; then
  shift 3
  [[ "$1" == "--prefer-index=false" && "$2" == "--tag" && "$3" == "$IMAGE:$TARGET_TAG" && "$4" == "$IMAGE:$CANDIDATE_TAG" ]] || exit 1
  if [[ "${CREATE_MODE:-ok}" == "fail" ]]; then
    exit 1
  fi
  touch "$PROMOTED_FILE"
  exit 0
fi
echo "unexpected docker arguments: $*" >&2
exit 2
"""

SLEEP_STUB = r"""#!/usr/bin/env bash
printf 'sleep %s\n' "$*" >> "$CALL_LOG"
"""

CURL_STUB = r"""#!/usr/bin/env bash
set -euo pipefail
printf '%s\n' "$*" >> "$CURL_LOG"
url="${!#}"
case "$url" in
  *auth.docker.io/token*)
    case "${TOKEN_MODE:-ok}" in
      ok) echo '{"token":"test-token","access_token":"test-token"}' ;;
      empty) echo '{}' ;;
      fail) exit 22 ;;
    esac
    ;;
  */manifests/*)
    if [[ "${HEAD_MODE:-ok}" == "fail" ]]; then
      exit 7
    fi
    printf '%s' "$REGISTRY_STATUS"
    ;;
  *) echo "unexpected curl URL: $url" >&2; exit 2 ;;
esac
"""


@dataclass
class Run:
    result: subprocess.CompletedProcess[str]
    calls: list[str]
    curl: list[str]

    @property
    def created(self) -> bool:
        return any("imagetools create" in call for call in self.calls)


def guard_script() -> str:
    action = yaml.safe_load(ACTION.read_text(encoding="utf-8"))
    return action["runs"]["steps"][0]["run"]


def run_guard(
    tmp_path: Path,
    *,
    target_mode: str,
    target_digest: str = OTHER_DIGEST,
    registry_status: str = "404",
    **overrides: str,
) -> Run:
    """Run the action's script with stub ``docker`` and ``curl``.

    ``overrides`` replace environment variables of the script (IMAGE, CANDIDATE_TAG,
    TARGET_TAG, REGISTRY_USERNAME, REGISTRY_TOKEN) or switch stub behaviour
    (INSPECT_FORMAT, CANDIDATE_MODE, PROMOTED_MODE, PROMOTED_DIGEST, TARGET_OUTPUT,
    CREATE_MODE, TOKEN_MODE, HEAD_MODE).
    """
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    for name, body in (("docker", DOCKER_STUB), ("curl", CURL_STUB), ("sleep", SLEEP_STUB)):
        path = bin_dir / name
        path.write_text(body, encoding="utf-8")
        path.chmod(0o755)
    call_log = tmp_path / "calls.log"
    curl_log = tmp_path / "curl.log"
    call_log.write_text("", encoding="utf-8")
    curl_log.write_text("", encoding="utf-8")
    promoted = tmp_path / "promoted"
    env = {
        **os.environ,
        "PATH": f"{bin_dir}:{os.environ['PATH']}",
        "IMAGE": "yurisa2/petrosa-demo",
        "CANDIDATE_TAG": "candidate-abc-1",
        "TARGET_TAG": "v1.0.0-r42-abcdef0",
        "CANDIDATE_DIGEST": CANDIDATE_DIGEST,
        "TARGET_DIGEST": (CANDIDATE_DIGEST if target_mode == "same" else target_digest),
        "TARGET_MODE": "present" if target_mode in {"same", "different"} else "missing",
        "REGISTRY_STATUS": registry_status,
        "CALL_LOG": str(call_log),
        "CURL_LOG": str(curl_log),
        "PROMOTED_FILE": str(promoted),
        "SUB_ONE": SUB_ONE,
        "SUB_TWO": SUB_TWO,
        "REGISTRY_USERNAME": "",
        "REGISTRY_TOKEN": "",
    }
    env.update(overrides)
    result = subprocess.run(
        ["bash", "-c", guard_script()],
        cwd=tmp_path,
        env=env,
        capture_output=True,
        text=True,
        check=False,
    )
    return Run(
        result,
        call_log.read_text(encoding="utf-8").splitlines(),
        curl_log.read_text(encoding="utf-8").splitlines(),
    )


# --- the three basic outcomes ------------------------------------------------------------------


def test_missing_target_tag_is_promoted_and_digest_verified(tmp_path: Path) -> None:
    run = run_guard(tmp_path, target_mode="missing")
    assert run.result.returncode == 0, (run.result.stdout, run.result.stderr)
    assert "missing; candidate may be promoted" in run.result.stdout
    assert run.created
    assert run.calls[-1].endswith(
        "imagetools inspect yurisa2/petrosa-demo:v1.0.0-r42-abcdef0"
    )


def test_same_digest_is_idempotent_without_promotion(tmp_path: Path) -> None:
    run = run_guard(tmp_path, target_mode="same")
    assert run.result.returncode == 0, (run.result.stdout, run.result.stderr)
    assert "no promotion needed" in run.result.stdout
    assert not run.created


def test_different_digest_fails_before_promotion(tmp_path: Path) -> None:
    run = run_guard(tmp_path, target_mode="different")
    assert run.result.returncode == 1
    assert "already has different digest" in run.result.stdout
    assert not run.created


# --- a missing tag is promoted only after the registry confirms it is missing ----------------


@pytest.mark.parametrize(
    "status", ["200", "301", "401", "403", "429", "500", "503", "000", ""]
)
def test_any_registry_answer_but_404_refuses_to_promote(
    tmp_path: Path, status: str
) -> None:
    run = run_guard(tmp_path, target_mode="missing", registry_status=status)
    assert run.result.returncode == 1, (run.result.stdout, run.result.stderr)
    assert not run.created
    assert "refusing to promote" in run.result.stdout


def test_a_200_answer_says_the_tag_exists_but_cannot_be_inspected(
    tmp_path: Path,
) -> None:
    run = run_guard(tmp_path, target_mode="missing", registry_status="200")
    assert "exists but imagetools could not inspect it" in run.result.stdout


@pytest.mark.parametrize("token_mode", ["fail", "empty"])
def test_no_registry_token_refuses_to_promote(tmp_path: Path, token_mode: str) -> None:
    run = run_guard(tmp_path, target_mode="missing", TOKEN_MODE=token_mode)
    assert run.result.returncode == 1, (run.result.stdout, run.result.stderr)
    assert not run.created
    assert "registry answered 000" in run.result.stdout


def test_a_failed_registry_lookup_refuses_to_promote(tmp_path: Path) -> None:
    run = run_guard(tmp_path, target_mode="missing", HEAD_MODE="fail")
    assert run.result.returncode == 1, (run.result.stdout, run.result.stderr)
    assert not run.created
    assert "registry answered 000" in run.result.stdout


@pytest.mark.parametrize(
    ("image", "repo"),
    [
        ("yurisa2/petrosa-demo", "yurisa2/petrosa-demo"),
        ("docker.io/yurisa2/petrosa-demo", "yurisa2/petrosa-demo"),
        ("index.docker.io/yurisa2/petrosa-demo", "yurisa2/petrosa-demo"),
        ("petrosa-demo", "library/petrosa-demo"),
    ],
)
def test_the_registry_lookup_names_the_docker_hub_repository(
    tmp_path: Path, image: str, repo: str
) -> None:
    run = run_guard(tmp_path, target_mode="missing", IMAGE=image)
    assert run.result.returncode == 0, (run.result.stdout, run.result.stderr)
    assert any(f"scope=repository:{repo}:pull" in line for line in run.curl)
    assert any(f"/v2/{repo}/manifests/v1.0.0-r42-abcdef0" in line for line in run.curl)


# --- the digest is checked after promotion --------------------------------------------------


def test_a_promoted_tag_with_another_digest_fails(tmp_path: Path) -> None:
    run = run_guard(tmp_path, target_mode="missing", PROMOTED_DIGEST=OTHER_DIGEST)
    assert run.result.returncode == 1, (run.result.stdout, run.result.stderr)
    assert run.created
    assert "promoted tag" in run.result.stdout
    assert OTHER_DIGEST in run.result.stdout
    assert "Promoted " not in run.result.stdout


def test_a_promoted_tag_that_cannot_be_inspected_fails(tmp_path: Path) -> None:
    run = run_guard(tmp_path, target_mode="missing", PROMOTED_MODE="fail")
    assert run.result.returncode == 1, (run.result.stdout, run.result.stderr)
    assert "promotion completed but" in run.result.stdout
    assert "Promoted " not in run.result.stdout


def _inspects_of_target(run: Run) -> int:
    return sum(
        1
        for c in run.calls
        if c.startswith("buildx imagetools inspect") and c.endswith(":v1.0.0-r42-abcdef0")
    )


def test_a_lagging_registry_is_retried_until_the_tag_is_visible(tmp_path: Path) -> None:
    run = run_guard(tmp_path, target_mode="missing", PROMOTED_FAILS="4")
    assert run.result.returncode == 0, (run.result.stdout, run.result.stderr)
    assert "Promoted " in run.result.stdout
    assert run.calls.count("sleep 2") == 4
    assert _inspects_of_target(run) == 6  # one pre-check, four failures, one success


def test_five_failed_inspects_print_the_error_and_fail(tmp_path: Path) -> None:
    run = run_guard(tmp_path, target_mode="missing", PROMOTED_FAILS="5")
    assert run.result.returncode == 1
    assert "ERROR: manifest lag" in run.result.stderr
    assert "promotion completed but" in run.result.stdout
    assert run.calls.count("sleep 2") == 4
    assert _inspects_of_target(run) == 6
    assert "Promoted " not in run.result.stdout


def test_a_different_digest_after_retries_is_still_refused(tmp_path: Path) -> None:
    run = run_guard(
        tmp_path, target_mode="missing", PROMOTED_FAILS="2", PROMOTED_DIGEST=OTHER_DIGEST
    )
    assert run.result.returncode == 1
    assert "promoted tag" in run.result.stdout
    assert "Promoted " not in run.result.stdout


def test_a_failed_promotion_is_not_reported_as_success(tmp_path: Path) -> None:
    run = run_guard(tmp_path, target_mode="missing", CREATE_MODE="fail")
    assert run.result.returncode != 0
    assert "Promoted " not in run.result.stdout


# --- index versus single image: only the top-level digest counts -----------------------------


def test_an_image_index_is_compared_by_its_top_level_digest(tmp_path: Path) -> None:
    run = run_guard(tmp_path, target_mode="same", INSPECT_FORMAT="index")
    assert run.result.returncode == 0, (run.result.stdout, run.result.stderr)
    assert f"already has candidate digest {CANDIDATE_DIGEST};" in run.result.stdout
    assert not run.created


def test_two_indexes_over_the_same_images_are_still_different(tmp_path: Path) -> None:
    run = run_guard(tmp_path, target_mode="different", INSPECT_FORMAT="index")
    assert run.result.returncode == 1
    assert f"already has different digest {OTHER_DIGEST};" in run.result.stdout
    assert SUB_ONE not in run.result.stdout
    assert SUB_TWO not in run.result.stdout
    assert not run.created


def test_an_index_is_promoted_and_verified_by_its_top_level_digest(
    tmp_path: Path,
) -> None:
    run = run_guard(tmp_path, target_mode="missing", INSPECT_FORMAT="index")
    assert run.result.returncode == 0, (run.result.stdout, run.result.stderr)
    assert f"at {CANDIDATE_DIGEST}." in run.result.stdout
    assert run.created


def test_a_candidate_without_a_digest_is_refused(tmp_path: Path) -> None:
    run = run_guard(tmp_path, target_mode="missing", CANDIDATE_MODE="nodigest")
    assert run.result.returncode == 1
    assert "returned no valid digest" in run.result.stdout
    assert not run.created


def test_a_candidate_that_cannot_be_inspected_is_refused(tmp_path: Path) -> None:
    run = run_guard(tmp_path, target_mode="missing", CANDIDATE_MODE="fail")
    assert run.result.returncode == 1
    assert "cannot be inspected" in run.result.stdout
    assert not run.created


def test_a_target_without_a_digest_is_refused(tmp_path: Path) -> None:
    run = run_guard(tmp_path, target_mode="different", TARGET_OUTPUT="nodigest")
    assert run.result.returncode == 1
    assert "returned no valid digest" in run.result.stdout
    assert not run.created


# --- inputs are validated before any registry call --------------------------------------------


@pytest.mark.parametrize(
    ("override", "message"),
    [
        ({"CANDIDATE_TAG": ""}, "are required"),
        ({"TARGET_TAG": ""}, "are required"),
        ({"IMAGE": ""}, "are required"),
        ({"CANDIDATE_TAG": "bad tag"}, "candidate-tag is not a valid image tag"),
        ({"CANDIDATE_TAG": "-lead"}, "candidate-tag is not a valid image tag"),
        ({"CANDIDATE_TAG": "a/b"}, "candidate-tag is not a valid image tag"),
        ({"CANDIDATE_TAG": "a" * 129}, "candidate-tag is not a valid image tag"),
        ({"TARGET_TAG": "bad tag"}, "target-tag is not a valid image tag"),
        ({"TARGET_TAG": ".lead"}, "target-tag is not a valid image tag"),
        ({"TARGET_TAG": "a:b"}, "target-tag is not a valid image tag"),
        ({"TARGET_TAG": "a" * 129}, "target-tag is not a valid image tag"),
        ({"IMAGE": "yurisa2/petrosa-demo:v1"}, "must not include a tag or digest"),
        (
            {"IMAGE": "yurisa2/petrosa-demo@sha256:" + "a" * 64},
            "must not include a tag or digest",
        ),
        ({"IMAGE": "https://hub.docker.com/yurisa2/x"}, "must not include a tag"),
        ({"IMAGE": "yurisa2/pet rosa"}, "must not contain whitespace"),
        ({"IMAGE": "ghcr.io/yurisa2/petrosa-demo"}, "only Docker Hub repositories"),
        ({"IMAGE": "registry.example.com/team/x"}, "only Docker Hub repositories"),
    ],
)
def test_invalid_inputs_are_refused_before_any_docker_call(
    tmp_path: Path, override: dict[str, str], message: str
) -> None:
    run = run_guard(tmp_path, target_mode="missing", **override)
    assert run.result.returncode == 1, (run.result.stdout, run.result.stderr)
    assert message in run.result.stdout
    assert run.calls == []
    assert run.curl == []


def test_valid_tag_edges_are_accepted(tmp_path: Path) -> None:
    run = run_guard(
        tmp_path,
        target_mode="missing",
        CANDIDATE_TAG="_" + "a" * 127,
        TARGET_TAG="9.9-x_y",
    )
    assert run.result.returncode == 0, (run.result.stdout, run.result.stderr)


# --- registry credentials ------------------------------------------------------------------


# The step fails, but its error line is lost today: `fail` runs inside the command
# substitution that computes the registry status, so nothing is printed. This test pins
# the exit code and the absence of a promotion, not the message.
@pytest.mark.parametrize(
    "creds",
    [
        {"REGISTRY_USERNAME": "someone", "REGISTRY_TOKEN": ""},
        {"REGISTRY_USERNAME": "", "REGISTRY_TOKEN": "s3cr3t-token-value"},
    ],
)
def test_half_a_credential_pair_refuses_to_promote(
    tmp_path: Path, creds: dict[str, str]
) -> None:
    run = run_guard(tmp_path, target_mode="missing", **creds)
    assert run.result.returncode != 0, (run.result.stdout, run.result.stderr)
    assert not run.created
    assert not any("manifests" in line for line in run.curl)


def test_a_credential_pair_never_appears_on_a_command_line(tmp_path: Path) -> None:
    token = "s3cr3t-token-value"
    run = run_guard(
        tmp_path,
        target_mode="missing",
        REGISTRY_USERNAME="someone",
        REGISTRY_TOKEN=token,
    )
    assert run.result.returncode == 0, (run.result.stdout, run.result.stderr)
    assert run.created
    assert any("--config" in line for line in run.curl)
    joined = "\n".join(run.curl + run.calls) + run.result.stdout + run.result.stderr
    assert token not in joined
    assert "someone" not in joined
