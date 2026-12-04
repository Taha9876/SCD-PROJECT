"""Versioned configuration, rubrics and prompts.

Search order: an explicit directory from the environment (on Kubernetes, a
mounted ConfigMap such as ``/etc/ideagate/config``), then the copy baked into
the image (``/app/config``), then the repository checkout.
"""

from __future__ import annotations

import hashlib
import re
from functools import lru_cache
from pathlib import Path
from typing import Any

import yaml

from . import settings

_HERE = Path(__file__).resolve()


def _candidates(kind: str) -> list[Path]:
    paths: list[Path] = []
    if explicit := settings.env(f"{kind.upper()}_DIR"):
        paths.append(Path(explicit))
    paths.append(Path("/etc/ideagate") / kind)
    # /app/ideagate_common/configfiles.py -> /app/<kind>
    paths.append(_HERE.parents[1] / kind)
    # <repo>/libs/common/ideagate_common/configfiles.py -> <repo>/<kind>
    if len(_HERE.parents) > 3:
        paths.append(_HERE.parents[3] / kind)
    return paths


def find_dir(kind: str) -> Path:
    for path in _candidates(kind):
        if path.is_dir():
            return path
    raise FileNotFoundError(f"no {kind}/ directory found in {[str(p) for p in _candidates(kind)]}")


def file_version(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()[:10]


@lru_cache(maxsize=64)
def _load_yaml_cached(path: str, mtime: float) -> dict[str, Any]:
    with open(path, encoding="utf-8") as fh:
        return yaml.safe_load(fh) or {}


def load_yaml(name: str, kind: str = "config") -> dict[str, Any]:
    path = find_dir(kind) / name
    return _load_yaml_cached(str(path), path.stat().st_mtime)


def config_version(name: str, kind: str = "config") -> str:
    return file_version(find_dir(kind) / name)


def load_rubric(dimension: str) -> dict[str, Any]:
    rubric = load_yaml(f"{dimension}.yaml", kind="rubrics")
    rubric.setdefault("id", f"{dimension}@v{rubric.get('version', 1)}")
    return rubric


def rubric_id(dimension: str) -> str:
    return str(load_rubric(dimension)["id"])


def rubric_set_version() -> str:
    """One short id for the whole rubric set; changes when any rubric changes."""
    folder = find_dir("rubrics")
    digest = hashlib.sha256()
    for path in sorted(folder.glob("*.yaml")):
        digest.update(path.name.encode())
        digest.update(path.read_bytes())
    return "r-" + digest.hexdigest()[:8]


_FRONT = re.compile(r"^---\n(.*?)\n---\n", re.S)


def load_prompt(name: str) -> tuple[str, str]:
    """Return (prompt text, "name@vN") for prompts/<name>.md."""
    path = find_dir("prompts") / f"{name}.md"
    raw = path.read_text(encoding="utf-8")
    version = "1"
    if match := _FRONT.match(raw):
        meta = yaml.safe_load(match.group(1)) or {}
        version = str(meta.get("version", 1))
        raw = raw[match.end():]
    return raw.strip(), f"{name}@v{version}"


def registry() -> dict[str, list[dict[str, str]]]:
    """Every prompt and rubric with its declared version and content hash."""
    out: dict[str, list[dict[str, str]]] = {"prompts": [], "rubrics": [], "config": []}
    for kind, pattern in (("prompts", "*.md"), ("rubrics", "*.yaml"), ("config", "*.yaml")):
        try:
            folder = find_dir(kind)
        except FileNotFoundError:
            continue
        for path in sorted(folder.glob(pattern)):
            entry = {"name": path.stem, "sha": file_version(path)}
            if kind == "rubrics":
                entry["id"] = rubric_id(path.stem)
            elif kind == "prompts":
                entry["id"] = load_prompt(path.stem)[1]
            out[kind].append(entry)
    return out
