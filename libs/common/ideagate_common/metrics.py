"""A small Prometheus-compatible metrics registry.

Every service exposes ``GET /metrics`` in the Prometheus text format, and
``GET /metrics?format=json`` for the AgenticOps dashboard page. Kept in-house
(about 100 lines) so each image carries no extra client library.
"""

from __future__ import annotations

import threading
from collections import defaultdict
from typing import Any

LabelKey = tuple[tuple[str, str], ...]

DEFAULT_BUCKETS = (0.005, 0.01, 0.025, 0.05, 0.1, 0.25, 0.5, 1, 2.5, 5, 10, 30)


def _key(labels: dict[str, str] | None) -> LabelKey:
    return tuple(sorted((k, str(v)) for k, v in (labels or {}).items()))


def _fmt_labels(key: LabelKey, extra: dict[str, str] | None = None) -> str:
    items = list(key) + sorted((extra or {}).items())
    if not items:
        return ""
    body = ",".join(f'{k}="{str(v).replace(chr(34), chr(39))}"' for k, v in items)
    return "{" + body + "}"


class _Metric:
    kind = "untyped"

    def __init__(self, name: str, help_text: str) -> None:
        self.name = name
        self.help = help_text
        self._lock = threading.Lock()


class Counter(_Metric):
    kind = "counter"

    def __init__(self, name: str, help_text: str) -> None:
        super().__init__(name, help_text)
        self.values: dict[LabelKey, float] = defaultdict(float)

    def inc(self, value: float = 1.0, /, **labels: str) -> None:
        with self._lock:
            self.values[_key(labels)] += value

    def total(self, **labels: str) -> float:
        want = set(_key(labels))
        return sum(v for k, v in self.values.items() if want <= set(k))

    def render(self) -> list[str]:
        return [f"{self.name}{_fmt_labels(k)} {v}" for k, v in self.values.items()]


class Gauge(Counter):
    kind = "gauge"

    def set(self, value: float, /, **labels: str) -> None:
        with self._lock:
            self.values[_key(labels)] = value


class Histogram(_Metric):
    kind = "histogram"

    def __init__(self, name: str, help_text: str, buckets: tuple[float, ...] = DEFAULT_BUCKETS) -> None:
        super().__init__(name, help_text)
        self.buckets = buckets
        self.counts: dict[LabelKey, list[int]] = {}
        self.sums: dict[LabelKey, float] = defaultdict(float)
        self.totals: dict[LabelKey, int] = defaultdict(int)

    def observe(self, value: float, /, **labels: str) -> None:
        key = _key(labels)
        with self._lock:
            counts = self.counts.setdefault(key, [0] * len(self.buckets))
            for i, bound in enumerate(self.buckets):
                if value <= bound:
                    counts[i] += 1
            self.sums[key] += value
            self.totals[key] += 1

    def mean(self, **labels: str) -> float:
        key = _key(labels)
        n = self.totals.get(key, 0)
        return self.sums[key] / n if n else 0.0

    def render(self) -> list[str]:
        lines: list[str] = []
        for key, counts in self.counts.items():
            for bound, count in zip(self.buckets, counts, strict=True):
                lines.append(f"{self.name}_bucket{_fmt_labels(key, {'le': str(bound)})} {count}")
            lines.append(f"{self.name}_bucket{_fmt_labels(key, {'le': '+Inf'})} {self.totals[key]}")
            lines.append(f"{self.name}_sum{_fmt_labels(key)} {self.sums[key]}")
            lines.append(f"{self.name}_count{_fmt_labels(key)} {self.totals[key]}")
        return lines


class Registry:
    def __init__(self) -> None:
        self._metrics: dict[str, _Metric] = {}
        self._lock = threading.Lock()

    def _get(self, cls: type, name: str, help_text: str, **kwargs: Any) -> Any:
        with self._lock:
            metric = self._metrics.get(name)
            if metric is None:
                metric = cls(name, help_text, **kwargs)
                self._metrics[name] = metric
            return metric

    def counter(self, name: str, help_text: str = "") -> Counter:
        return self._get(Counter, name, help_text)

    def gauge(self, name: str, help_text: str = "") -> Gauge:
        return self._get(Gauge, name, help_text)

    def histogram(self, name: str, help_text: str = "", buckets: tuple[float, ...] = DEFAULT_BUCKETS) -> Histogram:
        return self._get(Histogram, name, help_text, buckets=buckets)

    def render(self) -> str:
        out: list[str] = []
        for metric in self._metrics.values():
            out.append(f"# HELP {metric.name} {metric.help}")
            out.append(f"# TYPE {metric.name} {metric.kind}")
            out.extend(metric.render())  # type: ignore[attr-defined]
        return "\n".join(out) + "\n"

    def snapshot(self) -> dict[str, Any]:
        snap: dict[str, Any] = {}
        for metric in self._metrics.values():
            if isinstance(metric, Histogram):
                snap[metric.name] = [
                    {"labels": dict(k), "count": metric.totals[k], "sum": round(metric.sums[k], 6)}
                    for k in metric.counts
                ]
            elif isinstance(metric, Counter):
                snap[metric.name] = [{"labels": dict(k), "value": v} for k, v in metric.values.items()]
        return snap


REGISTRY = Registry()
