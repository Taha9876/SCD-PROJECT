#!/usr/bin/env bash
# Start the local Jenkins for the delivery pipeline, wired to the minikube cluster:
# a flattened kubeconfig (API server on minikube's network), the cluster's Docker
# TLS certs (images are built straight into the cluster) and a random admin password.
set -euo pipefail
cd "$(dirname "$0")/.."
PROFILE="${MINIKUBE_PROFILE:-ideagate}"
mkdir -p .local/jenkins/docker-certs
IP="$(minikube -p "$PROFILE" ip)"
kubectl config view --flatten --minify --context "$PROFILE" \
  | sed -E "s#server: https://[^[:space:]]+#server: https://${IP}:8443#" > .local/jenkins/kubeconfig
cp "$HOME/.minikube/certs/ca.pem" "$HOME/.minikube/certs/cert.pem" "$HOME/.minikube/certs/key.pem" .local/jenkins/docker-certs/
[ -s .local/jenkins/admin_password ] || head -c 32 /dev/urandom | base64 | tr -dc 'A-Za-z0-9' | head -c 20 > .local/jenkins/admin_password
MINIKUBE_IP="$IP" MINIKUBE_NETWORK="$PROFILE" docker compose -f jenkins/docker-compose.yml up -d --build
echo "Jenkins: http://localhost:8081   user admin, password in .local/jenkins/admin_password"
