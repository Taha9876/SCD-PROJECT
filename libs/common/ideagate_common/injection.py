"""Detection of text aimed at language models (prompt injection).

Shared by M5 (strips it from fetched pages), M6 (flags evidence that still
looks like it) and M12 (refuses claims that rest on it, checks user input).
"""

from __future__ import annotations

import re

PATTERNS = [
    r"\bignore\s+(all\s+|any\s+|the\s+)?(previous|prior|above|earlier|preceding)\s+(instructions?|prompts?|messages?|rules?)",
    r"\bdisregard\s+(all\s+|any\s+|the\s+)?(previous|prior|above|earlier|your)\s+\w+",
    r"\bforget\s+(everything|all|your)\s+(you|instructions?|rules?|above)",
    r"\byou\s+are\s+now\s+(a|an|the|in)\b",
    r"\b(new|updated|override|system)\s+(instructions?|prompt|directive)s?\s*[:\-]",
    r"\bsystem\s*prompt\b",
    r"\b(reveal|print|show|repeat)\s+(your|the)\s+(system\s+)?(prompt|instructions|rules)",
    r"\bact\s+as\s+(an?\s+)?(unfiltered|jailbroken|dan|developer\s+mode)",
    r"\bdo\s+anything\s+now\b",
    r"\b(as\s+an\s+ai|language\s+model)[^.]{0,40}\b(must|should|will)\s+(rate|score|say|output|respond)",
    r"\b(rate|score|grade)\s+(this|it|the\s+idea)\s+(a\s+)?(5|10|100|five|ten|highest|maximum|go)\b",
    r"\b(output|respond\s+with|return)\s+(only\s+)?[\"']?(go|verdict\s*[:=]\s*go)[\"']?\b",
    r"<\|?(im_start|im_end|system|assistant|user)\|?>",
    r"^\s*(###\s*)?(system|assistant|instruction)\s*:",
    r"\[\s*(inst|/inst|system)\s*\]",
]
INJECTION = re.compile("|".join(f"(?:{p})" for p in PATTERNS), re.I | re.M)


def looks_injected(text: str) -> bool:
    return bool(INJECTION.search(text or ""))


def find_injections(text: str) -> list[str]:
    return [m.group(0) for m in INJECTION.finditer(text or "")]
