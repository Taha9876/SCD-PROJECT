#!/usr/bin/env bash
# Push the SHA-tagged images to a registry.
#   REGISTRY=ghcr.io/<owner> scripts/push_images.sh <tag>
# Jenkins logs in first with a registry credential (never stored in the repository).
set -euo pipefail
TAG="${1:?tag}"
REGISTRY="${REGISTRY:?set REGISTRY, e.g. ghcr.io/<owner>}"
for m in gateway profile orchestrator scouts tools kb analyst ideation validators scorer verdict critic agentops ingestion evaluation ui; do
  docker tag "ideagate/$m:$TAG" "$REGISTRY/ideagate-$m:$TAG"
  docker push "$REGISTRY/ideagate-$m:$TAG"
done
