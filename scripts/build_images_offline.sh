#!/usr/bin/env bash
# Build one image per module WITHOUT internet access (slow or offline networks).
#   scripts/build_images_offline.sh <tag>
# Prerequisite: ideagate/pybase:local (deploy/offline/Dockerfile.pybase) and,
# for the UI, nginx:alpine plus a bundle from `npm run build`.
# Each module image is derived from its real Dockerfile: the same COPY lines and
# start command on the shared base, the ONNX models copied from ./models.
set -euo pipefail
cd "$(dirname "$0")/.."
TAG="${1:-$(git rev-parse --short HEAD)}"
OUT=.local/offline
mkdir -p "$OUT"
grep -v '^models$' .dockerignore > "$OUT/ignore"

gen() {  # gen <name> <real Dockerfile>
  local name="$1" real="$2" df="$OUT/$1.Dockerfile"
  {
    echo "FROM ideagate/pybase:local"
    echo "WORKDIR /app"
    echo "COPY --chown=10001:10001 libs/common/ideagate_common ./ideagate_common"
    grep -E '^COPY --chown=app:app ' "$real" | grep -v ideagate_common | sed 's/--chown=app:app/--chown=10001:10001/'
    if grep -q 'COPY --from=models' "$real"; then
      echo "COPY models /models"
      echo "ENV EMBEDDER_DIR=/models"
    fi
    echo "USER 10001"
    echo "EXPOSE 8000"
    grep -E '^(ENTRYPOINT|CMD)' "$real"
  } > "$df"
  cp "$OUT/ignore" "$df.dockerignore"
  DOCKER_BUILDKIT=1 docker build -q -f "$df" -t "ideagate/$name:$TAG" . >/dev/null
  echo "built ideagate/$name:$TAG"
}

for m in gateway profile orchestrator scouts tools kb analyst ideation validators scorer verdict critic agentops; do
  gen "$m" "services/$m/Dockerfile"
done
gen ingestion jobs/ingestion/Dockerfile
gen evaluation jobs/evaluation/Dockerfile

# UI: the prebuilt bundle on the local nginx image
sed 's#^FROM nginx:1.30-alpine#FROM nginx:alpine#; /apk upgrade/s/apk upgrade --no-cache \&\& //' services/ui/Dockerfile.prebuilt > "$OUT/ui.Dockerfile"
cp services/ui/Dockerfile.prebuilt.dockerignore "$OUT/ui.Dockerfile.dockerignore"
DOCKER_BUILDKIT=1 docker build -q -f "$OUT/ui.Dockerfile" -t "ideagate/ui:$TAG" services/ui >/dev/null
docker tag "ideagate/ui:$TAG" ideagate/ui:prebuilt
echo "built ideagate/ui:$TAG"
