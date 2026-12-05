"""Policy checks on rendered manifests (CI): every workload is non-root, has
requests and limits, probes (long-running pods) and a pinned, non-"latest" image.

    python scripts/check_manifests.py rendered.yaml
"""

from __future__ import annotations

import sys

import yaml


def pod_spec(obj: dict) -> dict | None:
    kind = obj.get("kind")
    if kind in {"Deployment", "StatefulSet"}:
        return obj["spec"]["template"]["spec"]
    if kind == "Job":
        return obj["spec"]["template"]["spec"]
    if kind == "CronJob":
        return obj["spec"]["jobTemplate"]["spec"]["template"]["spec"]
    return None


def main(path: str) -> int:
    problems: list[str] = []
    count = 0
    with open(path, encoding="utf-8") as fh:
        for obj in yaml.safe_load_all(fh):
            if not obj:
                continue
            spec = pod_spec(obj)
            if spec is None:
                continue
            count += 1
            name = f"{obj['kind']}/{obj['metadata']['name']}"
            if not (spec.get("securityContext") or {}).get("runAsNonRoot"):
                problems.append(f"{name}: pod securityContext.runAsNonRoot is not true")
            for c in spec["containers"]:
                image = c.get("image", "")
                tag = image.rsplit(":", 1)[1] if ":" in image.split("/")[-1] else ""
                if not tag or tag == "latest":
                    problems.append(f"{name}/{c['name']}: image {image!r} has no pinned tag")
                res = c.get("resources") or {}
                for part in ("requests", "limits"):
                    if not {"cpu", "memory"} <= set((res.get(part) or {}).keys()):
                        problems.append(f"{name}/{c['name']}: missing cpu/memory {part}")
                if (c.get("securityContext") or {}).get("allowPrivilegeEscalation") is not False:
                    problems.append(f"{name}/{c['name']}: allowPrivilegeEscalation must be false")
                if obj["kind"] in {"Deployment", "StatefulSet"}:
                    for probe in ("readinessProbe", "livenessProbe"):
                        if probe not in c:
                            problems.append(f"{name}/{c['name']}: missing {probe}")
    for p in problems:
        print("FAIL", p)
    print(f"checked {count} workloads, {len(problems)} problem(s)")
    return 1 if problems else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1]))
