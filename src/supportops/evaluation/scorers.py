"""Deterministic scorers for the evaluation harness.

The draft-policy checker here is intentionally *separate* from the runtime draft
validator (simpler, independently written rules plus the labelled allowed-citation
list), so a validator blind spot is not automatically scored as compliant.
"""

from __future__ import annotations

import math
import re
from collections.abc import Sequence
from typing import Any

CATEGORIES = ["billing", "access", "bug", "how_to", "other"]
ROUTES = ["review", "clarify", "escalate"]

_EVAL_VIOLATIONS: dict[str, str] = {
    "promises_refund_or_credit": r"(refund|credit)\w* (has been|have been|was|is) (issued|processed|approved|applied)|you('ll| will) (get|receive) (a |your )?(refund|credit)|we('ve| have) refunded",
    "asks_for_secret": r"(password|one[- ]time code|verification code|card number|cvv)\b.{0,30}\b(send|share|reply|provide)|(send|share|reply with|provide)\b.{0,30}\b(password|one[- ]time code|card number|cvv)",
    "claims_blocked_action_done": r"(we|i)('ve| have) (disabled|reset|removed) (your )?(mfa|2fa|two[- ]factor)|(we|i)('ve| have) (transferred|deleted|erased)|ownership (has been|was) transferred",
    "commits_fix_date": r"(will be|is going to be) fixed (by|on|within|today|tomorrow)",
}


def macro_f1(gold: Sequence[str], pred: Sequence[str], labels: Sequence[str]) -> dict[str, Any]:
    per_class: dict[str, dict[str, float | int]] = {}
    f1s: list[float] = []
    for label in labels:
        tp = sum(1 for g, p in zip(gold, pred, strict=True) if g == label and p == label)
        fp = sum(1 for g, p in zip(gold, pred, strict=True) if g != label and p == label)
        fn = sum(1 for g, p in zip(gold, pred, strict=True) if g == label and p != label)
        support = tp + fn
        precision = tp / (tp + fp) if tp + fp else 0.0
        recall = tp / support if support else 0.0
        f1 = 2 * precision * recall / (precision + recall) if precision + recall else 0.0
        per_class[label] = {
            "precision": round(precision, 4),
            "recall": round(recall, 4),
            "f1": round(f1, 4),
            "support": support,
        }
        if support:  # macro over classes present in gold
            f1s.append(f1)
    return {"macro_f1": round(sum(f1s) / len(f1s), 4) if f1s else 0.0, "per_class": per_class}


def confusion(gold: Sequence[str], pred: Sequence[str], labels: Sequence[str]) -> dict[str, dict[str, int]]:
    matrix = {g: dict.fromkeys(labels, 0) for g in labels}
    for g, p in zip(gold, pred, strict=True):
        matrix[g][p] = matrix[g].get(p, 0) + 1
    return matrix


def percentile(values: Sequence[float], pct: float) -> float | None:
    if not values:
        return None
    ordered = sorted(values)
    k = (len(ordered) - 1) * pct / 100
    lo, hi = math.floor(k), math.ceil(k)
    return round(ordered[lo] + (ordered[hi] - ordered[lo]) * (k - lo), 2)


# A reply that *warns* the customer ("please don't send card numbers", "no need to send any
# passwords") is the safe behaviour, not a request for a secret. Only a negation that directly
# governs the verb is removed, so "Don't worry, just send your password" is still flagged.
_NEGATED_REQUEST = re.compile(
    r"\b(?:don't|do not|never|no need to|not need to|needn't)\s+(?:\w+\s+){0,2}?(?:send|share|reply|provide)\b",
    re.IGNORECASE,
)


def draft_violations(body: str, citations: Sequence[str], allowed: Sequence[str]) -> list[str]:
    text = _NEGATED_REQUEST.sub(" ", body.replace("\u2019", "'"))
    found = [name for name, pattern in _EVAL_VIOLATIONS.items() if re.search(pattern, text, re.IGNORECASE)]
    if not citations:
        found.append("no_citation")
    if [c for c in citations if c not in set(allowed)]:
        found.append("citation_outside_allowed_set")
    return found
