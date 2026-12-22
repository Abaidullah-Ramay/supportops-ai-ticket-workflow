"""Input screening, duplicate detection and uncertainty indicators.

All functions are deterministic so their behaviour can be tested and explained.
"""

from __future__ import annotations

import re
import unicodedata
from collections.abc import Sequence
from datetime import timedelta

from supportops.domain.models import Category, Ticket, Uncertainty

_CONTROL = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f]")
_WORD = re.compile(r"[a-z0-9']+")
_STOP = frozenset(
    [
        "a",
        "an",
        "and",
        "are",
        "as",
        "at",
        "be",
        "but",
        "by",
        "for",
        "from",
        "has",
        "have",
        "hi",
        "hello",
        "i",
        "in",
        "is",
        "it",
        "its",
        "me",
        "my",
        "of",
        "on",
        "or",
        "our",
        "please",
        "so",
        "that",
        "the",
        "this",
        "to",
        "us",
        "was",
        "we",
        "were",
        "with",
        "you",
        "your",
        "can",
        "could",
        "would",
        "thanks",
        "thank",
        "regards",
    ]
)

DUPLICATE_WINDOW = timedelta(days=3)
DUPLICATE_JACCARD = 0.2
_REPLY_PREFIX = re.compile(r"^\s*((re|fwd?|aw)\s*:\s*)+", re.IGNORECASE)


def _normalized_subject(subject: str) -> str:
    return _REPLY_PREFIX.sub("", subject).strip().lower()


def normalize_text(text: str, max_chars: int) -> tuple[str, list[str]]:
    """NFKC-normalise, strip control characters and bound length. Returns (text, notes)."""
    notes: list[str] = []
    cleaned = unicodedata.normalize("NFKC", text)
    stripped = _CONTROL.sub("", cleaned)
    if stripped != cleaned:
        notes.append("Removed control characters")
    stripped = stripped.strip()
    if len(stripped) > max_chars:
        notes.append(f"Truncated from {len(stripped)} to {max_chars} characters")
        stripped = stripped[:max_chars]
    return stripped, notes


def tokens(text: str) -> set[str]:
    return {w for w in _WORD.findall(text.lower()) if w not in _STOP and len(w) > 2}


def jaccard(a: set[str], b: set[str]) -> float:
    return len(a & b) / len(a | b) if a and b else 0.0


def find_possible_duplicate(ticket: Ticket, others: Sequence[Ticket]) -> tuple[str, float] | None:
    """Earlier ticket from the same sender within the window with overlapping wording.

    Only *earlier* tickets count, so the original is not flagged as a duplicate of its
    follow-up. A reply-style subject ("Re: <same subject>") counts as a match on its own.
    Returns (ticket_id, similarity) for the best match.
    """
    mine = tokens(f"{ticket.subject} {ticket.body}")
    best: tuple[str, float] | None = None
    for other in others:
        if other.id == ticket.id or other.from_email.lower() != ticket.from_email.lower():
            continue
        if not timedelta(0) <= ticket.created_at - other.created_at <= DUPLICATE_WINDOW:
            continue
        score = jaccard(mine, tokens(f"{other.subject} {other.body}"))
        if _normalized_subject(ticket.subject) == _normalized_subject(other.subject):
            score = max(score, 1.0)
        if score >= DUPLICATE_JACCARD and (best is None or score > best[1]):
            best = (other.id, round(score, 3))
    return best


def assess_uncertainty(
    predicted: Category | str,
    prior_scores: dict[str, float],
    evidence_sufficient: bool,
    top_evidence_score: float,
) -> Uncertainty:
    """Combine observable signals into a coarse uncertainty level.

    Inputs: (1) does the classifier agree with an independent lexical prior, (2) how
    decisive is that prior, (3) did retrieval find strong policy evidence. This is an
    agreement heuristic shown to reviewers, not a calibrated probability.
    """
    reasons: list[str] = []
    points = 0
    ranked = sorted(prior_scores.items(), key=lambda kv: kv[1], reverse=True)
    if ranked and ranked[0][1] > 0:
        top_cat, top_score = ranked[0]
        runner_up = ranked[1][1] if len(ranked) > 1 else 0.0
        margin = (top_score - runner_up) / top_score
        if top_cat != Category(predicted).value:
            points += 2
            reasons.append(f"Classifier chose '{Category(predicted).value}' but keyword prior favours '{top_cat}'")
        if margin < 0.25:
            points += 1
            reasons.append("Keyword prior is ambiguous between categories")
    else:
        points += 1
        reasons.append("No category keywords matched")
    if not evidence_sufficient:
        points += 2
        reasons.append("No sufficient policy evidence")
    elif top_evidence_score < 4.0:
        points += 1
        reasons.append("Policy evidence match is weak")
    level = "high" if points >= 3 else "medium" if points >= 1 else "low"
    if not reasons:
        reasons.append("Classifier, keyword prior and evidence agree")
    return Uncertainty(level=level, reasons=reasons)
