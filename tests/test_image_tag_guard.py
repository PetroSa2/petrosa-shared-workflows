"""Tests for the image tag guard: registry outcomes, log handling and wiring."""

import os
import re
import subprocess
from pathlib import Path

import yaml

WORKFLOW = (
    Path(__file__).resolve().parents[1] / ".github" / "workflows" / "ci-pipeline.yml"
)
GUARD = "Refuse to overwrite an existing image tag"
USER, TOKEN = "SENTINEL_USER", "SENTINEL_TOKEN"


def job() -> dict:
    return yaml.safe_load(WORKFLOW.read_text(encoding="utf-8"))["jobs"][
        "build-and-push"
    ]


def step(name: str) -> dict:
    return next(s for s in job()["steps"] if s["name"] == name)


DOCKER_STUB = """#!/bin/sh
# Stand-in for `docker buildx imagetools inspect`: only the exit status and the
# text depend on DOCKER_MODE; the guard must not depend on the text.
case "$DOCKER_MODE" in
  exists) printf "Name:      x\\nDigest:    sha256:abc\\nAUTH_TOKEN=private\\n"; exit 0 ;;
  notfound) echo "docker.io/example/service:v1: not found" >&2; exit 1 ;;
  unknown) echo "ERROR: manifest unknown" >&2; exit 1 ;;
  other) echo "some wording no classifier knows AUTH_TOKEN=private" >&2; exit 1 ;;
esac
"""

CURL_STUB = """#!/bin/sh
# Stand-in for curl. Token requests return a token unless TOKEN_MODE=fail;
# manifest requests print MANIFEST_STATUS (what `-w %{http_code}` would).
echo "$*" >> "$STUB_LOG"
prev=""
for a in "$@"; do
  if [ "$prev" = "--config" ]; then
    grep -q 'user = "SENTINEL_USER:SENTINEL_TOKEN"' "$a" && echo "config_user=yes" >> "$STUB_LOG"
  fi
  prev="$a"
  url="$a"
done
case "$url" in
  *auth.docker.io/token*)
    [ "$TOKEN_MODE" = fail ] && exit 22
    echo '{"token":"tok123","access_token":"tok123"}' ;;
  */manifests/*)
    [ "$MANIFEST_MODE" = down ] && exit 7
    printf '%s' "$MANIFEST_STATUS" ;;
esac
"""


def run_guard(
    tmp_path: Path,
    docker: str,
    status: str = "404",
    tags: str = "docker.io/example/service:v1",
    creds: bool = False,
    token_fail: bool = False,
    registry_down: bool = False,
) -> tuple[subprocess.CompletedProcess[str], str]:
    for name, body in (("docker", DOCKER_STUB), ("curl", CURL_STUB)):
        path = tmp_path / name
        path.write_text(body, encoding="utf-8")
        path.chmod(0o755)
    log = tmp_path / "stub.log"
    log.write_text("", encoding="utf-8")
    env = {
        **os.environ,
        "PATH": f"{tmp_path}:{os.environ['PATH']}",
        "DOCKER_MODE": docker,
        "MANIFEST_STATUS": status,
        "TOKEN_MODE": "fail" if token_fail else "ok",
        "MANIFEST_MODE": "down" if registry_down else "up",
        "STUB_LOG": str(log),
        "TAGS": tags,
    }
    env.pop("DH_USER", None)
    env.pop("DH_TOKEN", None)
    if creds:
        env["DH_USER"], env["DH_TOKEN"] = USER, TOKEN
    # A caller workspace holds only the caller repo: run the step's own
    # script from an empty directory so no file of this repo is available.
    workspace = tmp_path / "caller"
    workspace.mkdir(exist_ok=True)
    result = subprocess.run(
        ["bash", "-c", step(GUARD)["run"]],
        cwd=workspace,
        capture_output=True,
        text=True,
        env=env,
        check=False,
    )
    return result, log.read_text(encoding="utf-8")


def test_free_tag_passes_on_registry_404_whatever_the_cli_says(tmp_path: Path) -> None:
    for i, mode in enumerate(("notfound", "unknown", "other")):
        result, _ = run_guard(_sub(tmp_path, i), mode)
        assert result.returncode == 0, (mode, result.stdout, result.stderr)
        assert "Tag docker.io/example/service:v1 is free." in result.stdout


def _sub(tmp_path: Path, i: int) -> Path:
    path = tmp_path / f"case{i}"
    path.mkdir()
    return path


def test_existing_tag_fails_and_shows_the_digest_only(tmp_path: Path) -> None:
    result, _ = run_guard(tmp_path, "exists", status="200")
    assert result.returncode == 1
    assert "already exists (digest sha256:abc)" in result.stdout
    assert "AUTH_TOKEN" not in result.stdout + result.stderr


def test_tag_the_cli_missed_but_the_registry_lists_fails(tmp_path: Path) -> None:
    result, _ = run_guard(tmp_path, "other", status="200")
    assert result.returncode == 1
    assert "already exists" in result.stdout


def test_registry_errors_fail_closed(tmp_path: Path) -> None:
    for i, status in enumerate(("401", "403", "429", "500")):
        result, _ = run_guard(_sub(tmp_path, i), "other", status=status)
        assert result.returncode == 1, status
        assert f"registry answered {status}" in result.stdout
        assert "AUTH_TOKEN" not in result.stdout + result.stderr


def test_unreachable_registry_or_failed_token_fails_closed(tmp_path: Path) -> None:
    down, _ = run_guard(_sub(tmp_path, 0), "other", registry_down=True)
    no_token, _ = run_guard(_sub(tmp_path, 1), "other", token_fail=True)
    for result in (down, no_token):
        assert result.returncode == 1
        assert "registry answered 000" in result.stdout


def test_every_tag_is_checked(tmp_path: Path) -> None:
    result, _ = run_guard(tmp_path, "exists", tags="a/b:v1\nc/d:v2")
    assert result.returncode == 1
    assert "a/b:v1 already exists" in result.stdout


def test_non_docker_hub_registry_fails_closed(tmp_path: Path) -> None:
    result, log = run_guard(tmp_path, "other", tags="ghcr.io/org/img:v1")
    assert result.returncode == 1
    assert "only Docker Hub" in result.stdout
    assert "manifests" not in log


def test_credentials_are_used_but_never_printed_or_passed_as_arguments(
    tmp_path: Path,
) -> None:
    result, log = run_guard(tmp_path, "other", creds=True)
    assert result.returncode == 0
    assert "config_user=yes" in log
    everything = result.stdout + result.stderr + log
    assert USER not in everything.replace("config_user=yes", "")
    assert TOKEN not in everything
    # Without credentials the lookup is anonymous.
    anon, anon_log = run_guard(_sub(tmp_path, 9), "other")
    assert anon.returncode == 0
    assert "config_user=yes" not in anon_log


def test_guard_runs_from_an_empty_caller_workspace(tmp_path: Path) -> None:
    result, _ = run_guard(tmp_path, "notfound")
    assert result.returncode == 0
    assert "scripts/" not in step(GUARD)["run"]


def test_skip_build_callers_check_their_own_tag_and_log_in() -> None:
    build = job()
    assert "inputs.image-tag != ''" in build["if"]
    assert "inputs.skip-docker-build != true" in build["if"]
    # The login step is the existing one and always runs when the job runs.
    assert "if" not in step("Log in to Docker Hub")
    assert step("Build and push Docker image")["if"] == "inputs.skip-docker-build != true"
    tags = step(GUARD)["env"]["TAGS"]
    assert "steps.meta.outputs.tags" in tags
    assert "inputs.image-name" in tags and "inputs.image-tag" in tags
    # The new input is additive and optional.
    declared = yaml.safe_load(WORKFLOW.read_text(encoding="utf-8"))[True]["workflow_call"]
    assert declared["inputs"]["image-tag"]["default"] == ""
    assert declared["inputs"]["image-tag"]["required"] is False


def _secret_names(expression: str) -> list[str]:
    return re.findall(r"secrets\.([A-Za-z0-9_-]+)", expression)


def test_guard_reads_the_secrets_the_login_step_reads() -> None:
    login = step("Log in to Docker Hub")["with"]
    env = step(GUARD)["env"]
    # One source of truth: the guard's credentials are the login step's.
    assert env["DH_USER"] == login["username"]
    assert env["DH_TOKEN"] == login["password"]


def test_login_secret_names_exist_for_callers_that_use_inherit() -> None:
    login = step("Log in to Docker Hub")["with"]
    # GitHub secret names cannot contain hyphens, so a caller using
    # `secrets: inherit` can only hold the underscore names; at least one name
    # each credential reads must be a name that can exist.
    valid = re.compile(r"[A-Za-z_][A-Za-z0-9_]*")
    for field, org_name in (("username", "DOCKERHUB_USERNAME"), ("password", "DOCKERHUB_TOKEN")):
        names = _secret_names(login[field])
        assert org_name in names, (field, names)
        assert any(valid.fullmatch(n) for n in names), (field, names)
    # The names callers that map secrets explicitly use keep working.
    assert "dockerhub-username" in _secret_names(login["username"])
    assert "dockerhub-token" in _secret_names(login["password"])


def test_workflow_declares_both_secret_spellings_as_optional() -> None:
    declared = yaml.safe_load(WORKFLOW.read_text(encoding="utf-8"))[True]["workflow_call"][
        "secrets"
    ]
    for name in ("dockerhub-username", "dockerhub-token", "DOCKERHUB_USERNAME", "DOCKERHUB_TOKEN"):
        assert declared[name]["required"] is False, name
