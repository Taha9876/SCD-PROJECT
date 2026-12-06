#!/usr/bin/env bash
# Build one image per module, tagged with the commit SHA (and nothing else).
#   scripts/build_images.sh [tag]        default tag: short SHA of HEAD
# For minikube, run `eval $(minikube docker-env)` first so the cluster sees the images.
set -euo pipefail
cd "$(dirname "$0")/.."
TAG="${1:-$(git rev-parse --short HEAD)}"
MODULES="gateway profile orchestrator scouts tools kb analyst ideation validators scorer verdict critic agentops"
for m in $MODULES; do
  echo "== $m"
  docker build -f "services/$m/Dockerfile" -t "ideagate/$m:$TAG" .
done
docker build -f jobs/ingestion/Dockerfile -t "ideagate/ingestion:$TAG" .
docker build -f jobs/evaluation/Dockerfile -t "ideagate/evaluation:$TAG" .
if [ -n "${UI_FROM_IMAGE:-}" ]; then     # UI unchanged: re-tag an image built earlier (slow npm registry)
  docker tag "$UI_FROM_IMAGE" "ideagate/ui:$TAG"
elif [ "${UI_PREBUILT:-0}" = "1" ]; then   # bundle built with `npm run build` (no npm inside Docker)
  docker build -f services/ui/Dockerfile.prebuilt -t "ideagate/ui:$TAG" services/ui
else
  docker build -t "ideagate/ui:$TAG" services/ui
fi
echo "built tag $TAG"
