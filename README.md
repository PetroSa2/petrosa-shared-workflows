# Petrosa Shared Workflows

Reusable GitHub Actions workflows shared across Petrosa service repositories.

All reusable workflow jobs run on the `petrosa-org-runners` ARC scale set, except the `test` job of `ci-pipeline.yml`.
That job runs on `ubuntu-latest` when the calling repository is public, so that the long tests do not hold up rollouts
on the own runners. This is free for public repositories. For a private or internal caller, or when GitHub does not
send the visibility, the job runs on `petrosa-org-runners`.

## Available Workflows

### CI Pipeline (`ci-pipeline.yml`)

Unified CI pipeline for Petrosa Python microservices.

**Usage:**
```yaml
jobs:
  pipeline:
    name: CI Pipeline
    uses: PetroSa2/petrosa-shared-workflows/.github/workflows/ci-pipeline.yml@main
    with:
      service-name: 'your-service'
      image-name: 'yurisa2/petrosa-your-service'
      python-version: '3.11'
      skip-docker-build: true
    secrets: inherit
```

**Inputs:**
- `service-name` (required): Name of the service
- `image-name` (required): Docker image name
- `python-version` (optional, default: `3.11`): Python version
- `coverage-threshold` (optional, default: `40`): Min coverage %
- `skip-lint`, `skip-test`, `skip-security`, `skip-docker-build` (optional booleans)

## Image tag guard

Before pushing, the `build-and-push` job checks the registry. If the tag
(`vX-r<run>-<sha7>`) already exists, the job fails and nothing is pushed, so a
CI "Re-run all jobs" cannot replace a published image. Push a new commit to get
a new tag.

How a tag is judged: `docker buildx imagetools inspect` exiting 0 means the tag
exists. On a non-zero exit the Docker Hub registry API decides: HTTP 404 means
the tag is free, 200 means it exists, and anything else (401, 403, 429, 5xx, no
answer) fails the job, so a registry problem never lets a push through. The
CLI's error wording is not parsed. Only Docker Hub tags are supported; any
other registry fails closed. The Docker Hub credentials are used when present
and never printed.

Callers that set `skip-docker-build: true` push their image from their own
workflow, so the tag generated here is never pushed. For them the job is
skipped, as before, unless they also pass `image-tag`: the tag their own job
pushes. Then the guard logs in with the same Docker Hub secrets as the build
step and checks `image-name:image-tag`. A caller that uses `secrets: inherit`
supplies them as `DOCKERHUB_USERNAME` and `DOCKERHUB_TOKEN` (GitHub secret names
cannot contain hyphens); a caller that maps secrets explicitly can still pass
`dockerhub-username` and `dockerhub-token`. The build stays
skipped and its outputs stay empty. The input is optional; without it nothing
changes for a caller.

## Job timeouts

Every job in `ci-pipeline.yml` and `validate.yml` has an explicit
`timeout-minutes` (defensive; see [PetroSa2/petrosa_k8s#1064](https://github.com/PetroSa2/petrosa_k8s/issues/1064)).
A hung step now self-terminates instead of pinning a scarce
`petrosa-org-runners` slot for the 6h job default. See
[`docs/runbooks/hung-runner-mitigation.md`](./docs/runbooks/hung-runner-mitigation.md)
for the log signature, root-cause investigation, and manual mitigation.

### Agent Instructions Check (`agent-instructions.yml`)

Fails a PR when a repository has no `AGENTS.md`, keeps vendor-specific instruction files (`.cursorrules`, `.cursor/`,
`.github/prompts/`, ...), has pointer files (`CLAUDE.md`, `GEMINI.md`, `.github/copilot-instructions.md`) that are
not short pointers, or when `AGENTS.md` names a `make` target or a path that does not exist.

```yaml
jobs:
  instructions:
    uses: PetroSa2/petrosa-shared-workflows/.github/workflows/agent-instructions.yml@<sha>
```

### External Wording Check (`external-wording.yml`)

Fails a PR whose title, body, commit messages or added lines contain a term from the organisation Actions variable
`EXTERNAL_WORDING_TERMS` (one term per line or comma-separated; `word:term` matches a whole word). The terms are never
printed. An empty variable makes the check pass with a notice.

```yaml
jobs:
  wording:
    uses: PetroSa2/petrosa-shared-workflows/.github/workflows/external-wording.yml@<sha>
```
