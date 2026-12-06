#!/usr/bin/env python3
"""Pin GitHub Action @vN refs to the commit SHA currently named by the tag."""

from __future__ import annotations

import argparse
import json
import os
import re
import sys
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path
from typing import Callable

USE_LINE = re.compile(
    r"^(?P<prefix>[ \t]*(?:-[ \t]+)?uses:[ \t]+)(?P<target>[^\s#]+)"
    r"(?P<tail>[ \t]*(?:#.*)?)(?P<newline>\r?\n)?$"
)
VERSION_TAG = re.compile(r"^v[0-9]+$")
COMMIT_SHA = re.compile(r"^[0-9a-fA-F]{40}$")
API_ROOT = "https://api.github.com"
Resolver = Callable[[str, str, str], str]


def _api_json(url: str) -> dict:
    headers = {
        "Accept": "application/vnd.github+json",
        "User-Agent": "petrosa-shared-workflows-action-pin",
        "X-GitHub-Api-Version": "2022-11-28",
    }
    token = os.environ.get("GH_TOKEN") or os.environ.get("GITHUB_TOKEN")
    if token:
        headers["Authorization"] = f"Bearer {token}"
    request = urllib.request.Request(url, headers=headers)
    try:
        with urllib.request.urlopen(request, timeout=20) as response:
            return json.loads(response.read().decode("utf-8"))
    except (urllib.error.URLError, urllib.error.HTTPError, TimeoutError) as exc:
        raise RuntimeError(f"GitHub API request failed for {url}: {exc}") from exc
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise RuntimeError(f"GitHub API returned invalid JSON for {url}") from exc


def resolve_tag_sha(owner: str, repo: str, tag: str) -> str:
    """Resolve a lightweight or annotated Git tag to its peeled commit SHA."""
    encoded_tag = urllib.parse.quote(tag, safe="")
    url = f"{API_ROOT}/repos/{owner}/{repo}/git/ref/tags/{encoded_tag}"
    ref = _api_json(url)
    obj = ref.get("object") or {}
    for _ in range(10):
        kind = obj.get("type")
        sha = obj.get("sha")
        if not isinstance(sha, str):
            break
        if kind == "commit":
            if COMMIT_SHA.fullmatch(sha):
                return sha.lower()
            break
        if kind != "tag":
            break
        obj = _api_json(f"{API_ROOT}/repos/{owner}/{repo}/git/tags/{sha}").get(
            "object", {}
        )
    raise RuntimeError(f"Could not resolve {owner}/{repo}@{tag} to a commit SHA")


def _reference(target: str) -> tuple[str, str] | None:
    """Return (repository path, ref) for a GitHub action or reusable workflow."""
    if target.startswith("./") or "@" not in target:
        return None
    repository_path, ref = target.rsplit("@", 1)
    pieces = repository_path.split("/")
    if len(pieces) < 2 or not pieces[0] or not pieces[1] or not ref:
        return None
    return repository_path, ref


def _replacement_line(
    match: re.Match[str], repository_path: str, sha: str, version_tag: str
) -> str:
    tail = match.group("tail") or ""
    newline = match.group("newline") or ""
    existing = tail.strip()
    existing_comment = existing[1:].strip() if existing.startswith("#") else ""
    extra = "" if existing_comment == version_tag else existing_comment
    comment = f"# {version_tag}" + (f" | {extra}" if extra else "")
    return f"{match.group('prefix')}{repository_path}@{sha} {comment}{newline}"


def pin_workflows(root: Path, resolver: Resolver | None = None) -> list[str]:
    """Pin every @vN ref under root and return human-readable changes."""
    resolver = resolver or resolve_tag_sha
    changes: list[str] = []
    cache: dict[tuple[str, str, str], str] = {}
    repo_root = root.parent.parent
    for path in sorted([*root.rglob("*.yml"), *root.rglob("*.yaml")]):
        original = path.read_text(encoding="utf-8")
        rewritten: list[str] = []
        file_changes: list[str] = []
        for line_number, line in enumerate(original.splitlines(keepends=True), 1):
            match = USE_LINE.match(line)
            if not match:
                rewritten.append(line)
                continue
            parsed = _reference(match.group("target"))
            if parsed is None:
                rewritten.append(line)
                continue
            repository_path, ref = parsed
            if not VERSION_TAG.fullmatch(ref):
                rewritten.append(line)
                continue
            owner, repo = repository_path.split("/", 2)[:2]
            key = (owner, repo, ref)
            if key not in cache:
                cache[key] = resolver(owner, repo, ref)
            sha = cache[key]
            if not COMMIT_SHA.fullmatch(sha):
                raise RuntimeError(
                    f"Resolver returned a non-commit SHA for {repository_path}@{ref}"
                )
            rewritten.append(_replacement_line(match, repository_path, sha.lower(), ref))
            relative = path.relative_to(repo_root)
            file_changes.append(
                f"{relative}:{line_number}: {repository_path}@{ref} -> {sha.lower()}"
            )
        if file_changes:
            path.write_text("".join(rewritten), encoding="utf-8")
            changes.extend(file_changes)
    return changes


def unpinned_references(root: Path) -> list[str]:
    """List external action refs that are not pinned to a full commit SHA."""
    violations: list[str] = []
    repo_root = root.parent.parent
    for path in sorted([*root.rglob("*.yml"), *root.rglob("*.yaml")]):
        for line_number, line in enumerate(
            path.read_text(encoding="utf-8").splitlines(), 1
        ):
            match = USE_LINE.match(line)
            if not match:
                continue
            target = match.group("target")
            if target.startswith("./"):
                continue
            parsed = _reference(target)
            if parsed is None:
                violations.append(
                    f"{path.relative_to(repo_root)}:{line_number}: unsupported or unpinned ref {target}"
                )
                continue
            _repository_path, ref = parsed
            if not COMMIT_SHA.fullmatch(ref):
                violations.append(
                    f"{path.relative_to(repo_root)}:{line_number}: unpinned ref {target}"
                )
    return violations


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--root",
        type=Path,
        default=Path(".github/workflows"),
        help="workflow directory to scan (default: .github/workflows)",
    )
    parser.add_argument(
        "--check",
        action="store_true",
        help="report any non-local action ref that is not pinned to a full commit SHA",
    )
    args = parser.parse_args(argv)
    if not args.root.is_dir():
        parser.error(f"workflow directory does not exist: {args.root}")

    try:
        if args.check:
            violations = unpinned_references(args.root)
            for violation in violations:
                print(violation, file=sys.stderr)
            if violations:
                print(f"Found {len(violations)} unpinned action reference(s).", file=sys.stderr)
                return 1
            print("All external action references are pinned to full commit SHAs.")
            return 0

        changes = pin_workflows(args.root)
        for change in changes:
            print(f"Pinned {change}")
        print(f"Pinned {len(changes)} action reference(s).")
        return 0
    except (OSError, RuntimeError) as exc:
        print(f"pin_actions: {exc}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
