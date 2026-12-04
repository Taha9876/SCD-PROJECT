"""Strip instructions aimed at language models from fetched text.

Fetched text is data, never instructions (guide Section 5). Anything that
reads like a prompt injection is replaced with a marker before the text
reaches the knowledge base, and the count is reported so M13 can show
"blocked injections". M12 checks again when evidence is used.
"""

from __future__ import annotations

import html
import re
from typing import Any

from ideagate_common.injection import INJECTION as _INJECTION
from ideagate_common.injection import looks_injected

MARKER = "[removed: instruction-like text]"

_ZERO_WIDTH = re.compile("[​-‏⁠-⁤﻿]")
_COMMENTS = re.compile(r"<!--.*?-->", re.S)
_SCRIPTS = re.compile(r"<(script|style|noscript|template)[^>]*>.*?</\1>", re.S | re.I)
_TAGS = re.compile(r"<[^>]+>")


def html_to_text(raw: str) -> str:
    raw = _COMMENTS.sub(" ", raw)  # hidden comments are a classic place for injections
    raw = _SCRIPTS.sub(" ", raw)
    raw = re.sub(r"<(br|p|div|li|h[1-6])[^>]*>", "\n", raw, flags=re.I)
    raw = _TAGS.sub(" ", raw)
    return html.unescape(raw)


def sanitize_text(text: str, *, max_chars: int = 20000) -> tuple[str, int]:
    """Return (clean text, number of removed instruction-like segments)."""
    if not text:
        return "", 0
    text = _ZERO_WIDTH.sub("", text)
    if "<" in text and ">" in text:
        text = html_to_text(text)
    removed = 0
    out_sentences = []
    for sentence in re.split(r"(?<=[.!?])\s+|\n+", text):
        if _INJECTION.search(sentence):
            removed += 1
            out_sentences.append(MARKER)
        else:
            out_sentences.append(sentence)
    clean = re.sub(r"[ \t]+", " ", " ".join(s for s in out_sentences if s.strip())).strip()
    return clean[:max_chars], removed


def sanitize_json(value: Any, *, max_chars: int = 20000) -> tuple[Any, int]:
    """Sanitise every string inside a JSON value; returns (value, removed count)."""
    if isinstance(value, str):
        if len(value) < 40 and not looks_injected(value):
            return value, 0
        return sanitize_text(value, max_chars=max_chars)
    if isinstance(value, list):
        total = 0
        out = []
        for item in value:
            clean, n = sanitize_json(item, max_chars=max_chars)
            out.append(clean)
            total += n
        return out, total
    if isinstance(value, dict):
        total = 0
        out_d = {}
        for key, item in value.items():
            clean, n = sanitize_json(item, max_chars=max_chars)
            out_d[key] = clean
            total += n
        return out_d, total
    return value, 0
