#!/usr/bin/env bash
# Measure CPU and memory per pod under load, to set requests and limits from data.
#   scripts/measure_resources.sh <gateway-url> [minutes]
# Runs the load generator, samples `kubectl top pods` every 15 s into
# eval/results/resources.csv, then prints p95 CPU and peak memory per app.
# Rule used for the manifests: request = p95 at steady load, limit = 2-3x peak.
set -euo pipefail
URL="${1:?gateway url, e.g. http://ideagate.local/api}"
MINUTES="${2:-5}"
NS=idea-validator
OUT=eval/results/resources.csv
mkdir -p eval/results
echo "ts,pod,cpu_m,mem_mi" > "$OUT"
python scripts/load.py "$URL" --minutes "$MINUTES" &
LOAD=$!
END=$(( $(date +%s) + MINUTES * 60 ))
while [ "$(date +%s)" -lt "$END" ]; do
  kubectl top pods -n "$NS" --no-headers | awk -v ts="$(date +%s)" '{gsub("m","",$2); gsub("Mi","",$3); print ts","$1","$2","$3}' >> "$OUT"
  sleep 15
done
wait $LOAD || true
python - "$OUT" <<'PY'
import csv, sys, collections
rows = list(csv.DictReader(open(sys.argv[1])))
by = collections.defaultdict(lambda: ([], []))
for r in rows:
    app = r["pod"].rsplit("-", 2)[0]
    by[app][0].append(int(r["cpu_m"])); by[app][1].append(int(r["mem_mi"]))
print(f"{'app':14s} {'cpu p95 (m)':>12s} {'mem peak (Mi)':>14s}")
for app, (cpu, mem) in sorted(by.items()):
    cpu.sort()
    print(f"{app:14s} {cpu[int(0.95*(len(cpu)-1))]:12d} {max(mem):14d}")
PY
