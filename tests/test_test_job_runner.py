"""The Test job uses GitHub's machines only for a public caller and shares no path-bound cache (#58)."""

from pathlib import Path

import pytest
import yaml

WORKFLOW = (
    Path(__file__).resolve().parents[1] / ".github" / "workflows" / "ci-pipeline.yml"
)
JOBS = yaml.safe_load(WORKFLOW.read_text(encoding="utf-8"))["jobs"]


def _test_job_runner(visibility: str | None) -> str:
    """What GitHub makes of ``runs-on``: its ``&&`` and ``||`` return an operand, as in Python."""
    expression = JOBS["test"]["runs-on"].removeprefix("${{").removesuffix("}}").strip()
    for github, python in {
        "github.event.repository.visibility": "visibility",
        "&&": "and",
        "||": "or",
    }.items():
        expression = expression.replace(github, python)
    return eval(expression, {"__builtins__": {}}, {"visibility": visibility})  # noqa: S307


@pytest.mark.parametrize(
    ("visibility", "runner"),
    [
        ("public", "ubuntu-latest"),
        ("private", "petrosa-org-runners"),
        ("internal", "petrosa-org-runners"),
        ("", "petrosa-org-runners"),
        (None, "petrosa-org-runners"),
    ],
)
def test_only_a_public_caller_uses_githubs_machines(
    visibility: str | None, runner: str
) -> None:
    assert _test_job_runner(visibility) == runner


def test_every_other_job_stays_on_the_own_runners() -> None:
    runners = {name: job["runs-on"] for name, job in JOBS.items() if name != "test"}
    assert set(runners.values()) == {"petrosa-org-runners"}


def test_path_bound_caches_name_the_machine_type() -> None:
    caches = [
        step["with"]
        for step in JOBS["test"]["steps"]
        if step.get("uses", "").startswith("actions/cache@")
    ]
    assert {cache["path"] for cache in caches} == {".venv", "~/.cache/pre-commit"}
    for cache in caches:
        for key in [cache["key"], cache.get("restore-keys", cache["key"])]:
            assert "${{ runner.environment }}" in key
