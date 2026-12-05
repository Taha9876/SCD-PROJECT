#!/usr/bin/env bash
# Deploy (or update) IdeaGate on the current kubectl context.
#   scripts/deploy.sh <tag> [registry]
#     tag       image tag, normally the short commit SHA (never only "latest")
#     registry  e.g. ghcr.io/<owner>; empty = images already inside the cluster (minikube)
# Waits for every rollout; on failure it rolls back and exits 1, so Jenkins stops.
set -euo pipefail
TAG="${1:?usage: deploy.sh <tag> [registry]}"
REGISTRY="${2:-}"
NS=idea-validator
cd "$(dirname "$0")/.."

render() {
  kubectl kustomize --load-restrictor=LoadRestrictionsNone k8s/overlays/minikube |
    if [ -n "$REGISTRY" ]; then
      sed -E "s#image: ideagate/([a-z-]+):dev#image: ${REGISTRY}/ideagate-\1:${TAG}#"
    else
      sed -E "s#image: ideagate/([a-z-]+):dev#image: ideagate/\1:${TAG}#"
    fi
}

kubectl get secret ideagate-secrets -n "$NS" >/dev/null 2>&1 || {
  echo "missing Secret ideagate-secrets: run scripts/create_secrets.sh first" >&2; exit 1; }

# Migrations first: a new schema must exist before new code uses it.
kubectl delete job migrate -n "$NS" --ignore-not-found
render | kubectl apply -f -
kubectl wait --for=condition=complete job/migrate -n "$NS" --timeout=180s

DEPLOYS=$(kubectl get deploy -n "$NS" -o name)
for d in $DEPLOYS; do
  if ! kubectl rollout status "$d" -n "$NS" --timeout=300s; then
    echo "rollout of $d failed: rolling back" >&2
    kubectl rollout undo "$d" -n "$NS"
    kubectl rollout status "$d" -n "$NS" --timeout=180s || true
    exit 1
  fi
done
echo "deployed tag $TAG"
