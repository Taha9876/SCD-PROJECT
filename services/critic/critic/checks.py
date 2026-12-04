"""Claim checking, input rail and approval gate (pure logic, unit-tested)."""

from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Any

import numpy as np

from ideagate_common.injection import find_injections
from ideagate_common.schemas import Claim, ClaimCheck, EvidenceItem
from ideagate_common.text import overlap

SUPPORT_THRESHOLD = 0.34
LEXICAL_WEIGHT = 0.5

EMAIL = re.compile(r"[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}")
PHONE = re.compile(r"(?<!\d)(?:\+?\d[\d\s\-()]{8,}\d)(?!\d)")
CONTROL = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f]")


def support_score(claim: str, quote: str, cosine: float | None) -> float:
    lex = overlap(claim, quote)
    if cosine is None:
        return round(lex, 4)
    return round(LEXICAL_WEIGHT * lex + (1 - LEXICAL_WEIGHT) * max(0.0, cosine), 4)


def check_claim(claim: Claim, evidence: dict[str, EvidenceItem], cosines: dict[str, float] | None = None,
                threshold: float = SUPPORT_THRESHOLD) -> ClaimCheck:
    missing = [i for i in claim.evidence_ids if i not in evidence]
    usable = [evidence[i] for i in claim.evidence_ids if i in evidence]
    flagged = [e.evidence_id for e in usable if "instruction-like" in e.flags or find_injections(e.quote)]
    usable = [e for e in usable if e.evidence_id not in flagged]
    if not claim.evidence_ids:
        return ClaimCheck(claim_id=claim.claim_id, supported=False, support=0.0,
                          reason="The claim cites no evidence.")
    if not usable:
        why = "cites unknown evidence ids" if missing else "its only evidence looks like an instruction to a model"
        return ClaimCheck(claim_id=claim.claim_id, supported=False, support=0.0, reason=f"The claim {why}.",
                          flagged_ids=flagged)
    scored = sorted(((support_score(claim.text, e.quote, (cosines or {}).get(e.evidence_id)), e) for e in usable),
                    key=lambda t: (-t[0], t[1].evidence_id))
    best, best_ev = scored[0]
    supporting = [e.evidence_id for s, e in scored if s >= threshold]
    if best >= threshold:
        reason = f"Supported by [{best_ev.evidence_id}] ({best_ev.card_name}): \"{best_ev.quote[:160]}\""
    else:
        reason = (f"Not supported: the best evidence [{best_ev.evidence_id}] matches only {best:.0%} "
                  f"of the claim (needs {threshold:.0%}).")
    if missing:
        reason += f" Unknown ids ignored: {', '.join(missing[:3])}."
    return ClaimCheck(claim_id=claim.claim_id, supported=best >= threshold, support=best, reason=reason,
                      supporting_ids=supporting, flagged_ids=flagged)


@dataclass
class RailResult:
    allowed: bool
    text: str
    issues: list[str]

    def as_dict(self) -> dict[str, Any]:
        return {"allowed": self.allowed, "text": self.text, "issues": self.issues}


def input_rail(text: str, *, max_chars: int = 2000) -> RailResult:
    issues: list[str] = []
    clean = CONTROL.sub("", text or "").strip()
    if len(clean) > max_chars:
        clean = clean[:max_chars]
        issues.append(f"trimmed to {max_chars} characters")
    if EMAIL.search(clean):
        clean = EMAIL.sub("[email removed]", clean)
        issues.append("removed an email address (not needed and not stored)")
    if PHONE.search(clean):
        clean = PHONE.sub("[number removed]", clean)
        issues.append("removed a phone number")
    injections = find_injections(clean)
    if injections:
        issues.append("instructions aimed at the system were found: " + "; ".join(sorted(set(injections))[:3]))
        return RailResult(False, clean, issues)
    if len(clean) < 3:
        return RailResult(False, clean, issues + ["too short"])
    return RailResult(True, clean, issues)


def approval_needed(spent_usd: float, estimate_usd: float, budget_usd: float) -> dict[str, Any]:
    after = spent_usd + estimate_usd
    needed = after > budget_usd + 1e-12
    return {
        "needs_approval": needed,
        "spent_usd": round(spent_usd, 5), "estimate_usd": round(estimate_usd, 5), "budget_usd": round(budget_usd, 5),
        "reason": (f"This step costs about ${estimate_usd:.3f}; with ${spent_usd:.3f} already spent the run would "
                   f"reach ${after:.3f}, over its ${budget_usd:.3f} budget.") if needed else "within budget",
    }


def cosine_map(claim_vec: np.ndarray, ev_ids: list[str], ev_vecs: np.ndarray) -> dict[str, float]:
    return {eid: float(v @ claim_vec) for eid, v in zip(ev_ids, ev_vecs, strict=True)}
