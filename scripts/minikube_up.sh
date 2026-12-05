#!/usr/bin/env bash
# Local cluster from scratch: minikube with Calico (enforces NetworkPolicy),
# ingress and metrics-server; images built straight into minikube's Docker.
set -euo pipefail
cd "$(dirname "$0")/.."
minikube start -p ideagate --cni=calico --cpus=4 --memory=7g --disk-size=25g
minikube -p ideagate addons enable ingress
minikube -p ideagate addons enable metrics-server
eval "$(minikube -p ideagate docker-env)"
TAG="$(git rev-parse --short HEAD)"
scripts/build_images.sh "$TAG"
scripts/create_secrets.sh
scripts/deploy.sh "$TAG"
# Jobs outside the overlay get the same SHA tag on the way in.
sed -E "s#image: ideagate/ingestion\$#image: ideagate/ingestion:${TAG}#" k8s/jobs/kb-bootstrap.yaml | kubectl apply -n idea-validator -f -
echo "Add '$(minikube -p ideagate ip) ideagate.local' to your hosts file, then open http://ideagate.local"
