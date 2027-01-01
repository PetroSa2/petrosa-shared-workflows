"""The Test job runs on GitHub's own machines and never shares path-bound caches with the own runners (#58)."""

from pathlib import Path

import yaml

WORKFLOW = (
    Path(__file__).resolve().parents[1] / ".github" / "workflows" / "ci-pipeline.yml"
)
JOBS = yaml.safe_load(WORKFLOW.read_text(encoding="utf-8"))["jobs"]


def test_only_the_test_job_left_the_own_runners() -> None:
    runners = {name: job["runs-on"] for name, job in JOBS.items()}
    assert runners.pop("test") == "ubuntu-latest"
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
