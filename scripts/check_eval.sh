#!/usr/bin/env bash
# Wait for the nightly evaluation Job and fail if it reported FAIL against the baseline.
set -euo pipefail
NS=idea-validator
kubectl wait --for=condition=complete job/eval -n "$NS" --timeout=1800s || {
  kubectl logs job/eval -n "$NS" | tail -40; echo "evaluation job failed"; exit 1; }
LOG=$(kubectl logs job/eval -n "$NS")
echo "$LOG" | tail -40
echo "$LOG" | grep -q "^PASS " || { echo "evaluation below baseline"; exit 1; }
