# Guard and promote an image tag

This composite action promotes a Docker Hub candidate tag to a final tag only
when the final tag is absent or already resolves to the candidate's digest.
An existing different digest fails before promotion. Equal digests are an
idempotent success.

Build and push the candidate under a unique tag, such as
`candidate-${{ github.sha }}-${{ github.run_attempt }}`. Log in to Docker Hub
before calling the action so Buildx can inspect the candidate. Pass
`registry-username` and `registry-token` when the repository needs credentials
for the Docker Hub existence check; omit both for public repositories.

Inputs:

- `image`: Docker Hub repository without a tag, for example `yurisa2/petrosa-cio`.
- `candidate-tag`: existing candidate tag containing the image to promote.
- `target-tag`: final tag to create or verify.
- `registry-username` and `registry-token`: optional paired credentials for
  the Docker Hub Registry API lookup.

For a missing final tag, the action promotes the candidate with
`docker buildx imagetools create --prefer-index=false` and verifies the resulting digest,
preserving a single-platform manifest instead of wrapping it in a new index. The
candidate tag remains available for debugging or later cleanup. A registry
response other than confirmed HTTP 404 is treated as an error when Buildx
cannot inspect the target.

The check and promotion are separate registry operations. Callers must
serialize promotions for each image and target tag. Treat `latest` as an
explicitly mutable alias and update it separately after the guarded release
tag succeeds.
