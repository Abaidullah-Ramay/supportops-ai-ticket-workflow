"""Weighted keyword prior over ticket categories.

Used two ways: (1) as the deterministic fixture classifier, and (2) as an
independent prior that the uncertainty indicator compares against the live LLM's
choice. Terms were chosen from the policy handbook and *development* tickets only.
"""

from __future__ import annotations

import re

from supportops.domain.models import Category

_TERMS: dict[Category, dict[str, float]] = {
    Category.BILLING: {
        r"\bcharge[sd]?\b": 2.0,
        r"\bcharged\b": 1.0,
        r"\binvoices?\b": 1.0,
        r"\bbill(ed|ing)?\b": 1.5,
        r"\brefund\w*": 2.5,
        r"\bmoney back\b": 2.5,
        r"\bpayments?\b": 1.5,
        r"\bsubscriptions?\b": 1.5,
        r"\bcancel\w*": 2.0,
        r"\brenew\w*": 1.5,
        r"\bplan\b": 1.0,
        r"\bcard\b": 1.0,
        r"\bprorat\w*": 2.0,
        r"\bchargeback\b": 2.5,
        r"\bcredit\b": 1.5,
        r"\bprice|pricing|pay\b": 1.0,
        r"\bline items?\b": 1.5,
    },
    Category.ACCESS: {
        r"\blog ?in\b": 2.0,
        r"\bsign ?in\b": 2.0,
        r"\bpassword\b": 2.5,
        r"\breset\b": 1.5,
        r"\blocked out\b": 2.5,
        r"\blocked\b": 1.0,
        r"\b2fa|mfa|two[- ]factor|authenticator\b": 2.5,
        r"\bhacked|compromised|unauthori[sz]ed\b": 2.5,
        r"\bsessions?\b": 1.0,
        r"\baccount email\b": 2.0,
        r"\bowner email\b": 2.0,
        r"\bget (back )?in(to)?\b": 1.5,
        r"\baccess\b": 1.0,
        r"\bsso\b": 2.0,
    },
    Category.BUG: {
        r"\bbug\b": 2.5,
        r"\berrors?\b": 2.0,
        r"\bbroken\b": 2.5,
        r"\bnot working\b": 2.5,
        r"\bcrash\w*": 2.5,
        r"\bdoes nothing\b": 2.0,
        r"\bnothing happens\b": 2.0,
        r"\bdown\b": 2.0,
        r"\boutage\b": 2.5,
        r"\b50[0-9]\b": 2.0,
        r"\btiming out|timeouts?\b": 2.0,
        r"\bdisappeared|vanished|deleted\b": 1.5,
        r"\bsteps to reproduce\b": 2.5,
        r"\bexpected\b": 1.0,
        r"\bsync\w*\b": 1.0,
        r"\bfix\b": 1.0,
        r"\bwrong\b": 1.0,
        r"\bdoubl\w*\b": 0.5,
        r"\bunavailable\b": 2.0,
    },
    Category.HOW_TO: {
        r"\bhow (do|can|should) (i|we)\b": 2.5,
        r"\bwhere (do|can) (i|we)\b": 2.5,
        r"\bapi\b": 2.0,
        r"\bapi key\b": 1.5,
        r"\binvite\w*\b": 2.0,
        r"\bteammates?\b": 1.5,
        r"\bmembers?\b": 1.0,
        r"\bwebhooks?\b": 2.0,
        r"\bintegrat\w*": 1.0,
        r"\brate limits?\b": 2.0,
        r"\bwhat'?s the (quickest|best) way\b": 2.5,
        r"\bturn .{0,30} into\b": 1.0,
        r"\bset ?up\b": 1.0,
        r"\bexport\b": 0.5,
    },
    Category.OTHER: {
        r"\broadmap\b": 2.5,
        r"\bsuggest\w*\b": 2.5,
        r"\bfeature request\b": 2.5,
        r"\bidea\b": 2.0,
        r"\bwould be (great|nice|lovely)\b": 2.0,
        r"\blove the product\b": 1.5,
        r"\bdark mode\b": 2.0,
        r"\bdelete all\b": 2.0,
        r"\berase\b": 2.0,
        r"\berasure\b": 2.0,
        r"\bownership\b": 2.5,
        r"\bnew owner\b": 2.5,
        r"\bplan to offer\b": 2.0,
        r"\bcompliment\b": 2.0,
        r"\bgdpr\b": 2.0,
    },
}

_COMPILED = {cat: [(re.compile(p, re.IGNORECASE), w) for p, w in terms.items()] for cat, terms in _TERMS.items()}

# Deterministic tie-break order when scores are equal.
_TIE_ORDER = [Category.BILLING, Category.ACCESS, Category.BUG, Category.HOW_TO, Category.OTHER]


def category_scores(text: str) -> dict[str, float]:
    """Sum of weights of distinct matched terms per category (each term counts once)."""
    return {
        cat.value: round(sum(w for pattern, w in patterns if pattern.search(text)), 2)
        for cat, patterns in _COMPILED.items()
    }


def best_category(scores: dict[str, float]) -> Category:
    top = max(scores.values(), default=0.0)
    if top <= 0:
        return Category.OTHER
    return next(cat for cat in _TIE_ORDER if scores[cat.value] == top)
