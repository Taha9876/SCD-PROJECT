#!/usr/bin/env bash
# NetworkPolicy test (guide 9.3): a non-M5 pod must NOT reach the internet; M5 must.
# Needs a CNI that enforces policies (minikube start --cni=calico).
set -uo pipefail
NS=idea-validator
URL="https://hn.algolia.com/api/v1/search?query=test&hitsPerPage=1"
probe='import urllib.request,sys
try:
    urllib.request.urlopen(sys.argv[1], timeout=6); print("REACHED")
except Exception as e:
    print("BLOCKED", type(e).__name__)'

echo "== from kb (not M5): expect BLOCKED"
KB=$(kubectl get pod -n "$NS" -l app=kb -o jsonpath='{.items[0].metadata.name}')
OUT_KB=$(kubectl exec -n "$NS" "$KB" -- python -c "$probe" "$URL")
echo "$OUT_KB"

echo "== from tools (M5): expect REACHED"
TOOLS=$(kubectl get pod -n "$NS" -l app=tools -o jsonpath='{.items[0].metadata.name}')
OUT_TOOLS=$(kubectl exec -n "$NS" "$TOOLS" -- python -c "$probe" "$URL")
echo "$OUT_TOOLS"

echo "== from kb through M5 /fetch: expect status 200"
kubectl exec -n "$NS" "$KB" -- python -c 'import json,urllib.request
req=urllib.request.Request("http://tools:8000/fetch", data=json.dumps({"url": "https://hn.algolia.com/api/v1/search?query=test&hitsPerPage=1"}).encode(), headers={"Content-Type": "application/json"})
print("M5 fetch status:", json.load(urllib.request.urlopen(req, timeout=30))["status"])'

case "$OUT_KB$OUT_TOOLS" in
  BLOCKED*REACHED*) echo "PASS: only M5 reaches the internet"; exit 0 ;;
  *) echo "FAIL: policy not enforced as expected"; exit 1 ;;
esac
