#!/usr/bin/env bash
# Create the ideagate-secrets Secret with random passwords (nothing is written to Git).
# Optional: export LLM_API_KEY / GITHUB_TOKEN before running to include them.
set -euo pipefail
NS=idea-validator
rand() { head -c 48 /dev/urandom | base64 | tr -dc 'A-Za-z0-9' | head -c "$1"; }
PGPASS="$(rand 24)"
kubectl get ns "$NS" >/dev/null 2>&1 || kubectl create namespace "$NS"
kubectl create secret generic ideagate-secrets -n "$NS" \
  --from-literal=postgres-user=ideagate \
  --from-literal=postgres-password="$PGPASS" \
  --from-literal=app-database-url="postgresql+psycopg://ideagate:${PGPASS}@postgres:5432/app" \
  --from-literal=kb-database-url="postgresql+psycopg://ideagate:${PGPASS}@postgres:5432/kb" \
  --from-literal=jwt-secret="$(rand 48)" \
  --from-literal=llm-api-key="${LLM_API_KEY:-}" \
  --from-literal=github-token="${GITHUB_TOKEN:-}" \
  --dry-run=client -o yaml | kubectl apply -f -
echo "secret ideagate-secrets ready in $NS"
