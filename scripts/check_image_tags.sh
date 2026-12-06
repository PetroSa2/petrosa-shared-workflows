#!/usr/bin/env bash
# Refuse an existing image tag without exposing registry client diagnostics.
set -euo pipefail

tags=${1:-}
while IFS= read -r tag; do
  [[ -z "$tag" ]] && continue

  if output=$(docker buildx imagetools inspect "$tag" 2>&1); then
    digest=$(printf '%s\n' "$output" | sed -n 's/^Digest:[[:space:]]*//p' | head -n1)
    echo "::error::Image tag $tag already exists (digest ${digest:-unknown}). Refusing to overwrite it. Push a new commit to get a new tag."
    exit 1
  elif grep -qiE 'manifest unknown|no such manifest' <<< "$output"; then
    echo "Tag $tag is free."
  else
    echo "::error::Could not check whether $tag exists; refusing to push."
    exit 1
  fi
done <<< "$tags"
