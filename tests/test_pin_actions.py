"""Tests for pin_actions.py using a fixture workflow and a stub resolver."""

import sys
from pathlib import Path

SCRIPTS = Path(__file__).resolve().parents[1] / "scripts"
sys.path.insert(0, str(SCRIPTS))

import pin_actions  # noqa: E402


def test_pins_version_tags_preserves_context_and_skips_local_and_sha(
    tmp_path: Path, monkeypatch
) -> None:
    workflows = tmp_path / ".github" / "workflows"
    workflows.mkdir(parents=True)
    workflow = workflows / "fixture.yml"
    internal_sha = "d" * 40
    workflow.write_text(
        """name: Fixture
jobs:
  build:
    steps:
      - uses: actions/checkout@v4
      - uses: docker/build-push-action@v5 # build image
      - uses: ./.github/actions/local
      - uses: PetroSa2/petrosa-shared-workflows/.github/workflows/ci.yml@"""
        + internal_sha
        + " # internal workflow\n"
        + "      - uses: actions/setup-python@main\n",
        encoding="utf-8",
    )
    calls: list[tuple[str, str, str]] = []
    shas = {"v4": "a" * 40, "v5": "b" * 40}

    def stub(owner: str, repo: str, tag: str) -> str:
        calls.append((owner, repo, tag))
        return shas[tag]

    monkeypatch.setattr(pin_actions, "resolve_tag_sha", stub)
    changes = pin_actions.pin_workflows(workflows)

    result = workflow.read_text(encoding="utf-8")
    assert "actions/checkout@" + "a" * 40 + " # v4" in result
    assert "docker/build-push-action@" + "b" * 40 + " # v5 | build image" in result
    assert f"PetroSa2/petrosa-shared-workflows/.github/workflows/ci.yml@{internal_sha} # internal workflow" in result
    assert "uses: ./.github/actions/local" in result
    assert "actions/setup-python@main" in result
    assert calls == [("actions", "checkout", "v4"), ("docker", "build-push-action", "v5")]
    assert len(changes) == 2


def test_check_flags_unpinned_external_refs_but_skips_local_and_sha(tmp_path: Path) -> None:
    workflows = tmp_path / ".github" / "workflows"
    workflows.mkdir(parents=True)
    workflow = workflows / "fixture.yml"
    workflow.write_text(
        """jobs:
  build:
    steps:
      - uses: actions/checkout@"""
        + "a" * 40
        + " # v4\n"
        + "      - uses: ./.github/actions/local\n"
        + "      - uses: owner/action@main\n"
        + "      - uses: owner/another@v2.1.0\n",
        encoding="utf-8",
    )

    violations = pin_actions.unpinned_references(workflows)

    assert len(violations) == 2
    assert "owner/action@main" in violations[0]
    assert "owner/another@v2.1.0" in violations[1]


def test_check_mode_returns_nonzero_for_unpinned_ref(tmp_path: Path, capsys) -> None:
    workflows = tmp_path / ".github" / "workflows"
    workflows.mkdir(parents=True)
    (workflows / "fixture.yml").write_text(
        "jobs:\n  build:\n    steps:\n      - uses: actions/checkout@v4\n",
        encoding="utf-8",
    )

    status = pin_actions.main(["--root", str(workflows), "--check"])

    captured = capsys.readouterr()
    assert status == 1
    assert "actions/checkout@v4" in captured.err
