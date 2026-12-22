"""BM25 policy retrieval over citable policy sections.

Design: every section is a document. Retrieval is category-aware — sections from
documents tagged with the predicted category get a multiplicative boost, while
"standard" documents (communication/security standards) are always attached as
context but never count as substantive evidence. Evidence is *sufficient* only if a
substantive section clears an absolute BM25 score threshold, which is what lets the
workflow abstain (escalate) instead of drafting unsupported policy.
"""

from __future__ import annotations

import re
from dataclasses import dataclass

from rank_bm25 import BM25Okapi

from supportops.domain.models import EvidenceItem, PolicyDoc, PolicySection

_TOKEN = re.compile(r"[a-z0-9]+")
_STOP = frozenset(
    [
        "a",
        "an",
        "and",
        "are",
        "as",
        "at",
        "be",
        "by",
        "can",
        "do",
        "for",
        "from",
        "has",
        "have",
        "how",
        "i",
        "if",
        "in",
        "is",
        "it",
        "its",
        "me",
        "my",
        "not",
        "of",
        "on",
        "or",
        "our",
        "please",
        "so",
        "that",
        "the",
        "their",
        "them",
        "then",
        "there",
        "this",
        "to",
        "us",
        "was",
        "we",
        "were",
        "what",
        "when",
        "which",
        "will",
        "with",
        "you",
        "your",
    ]
)


def _stem(tok: str) -> str:
    """Tiny suffix normaliser so inflections meet: outage/outages, charge/charged/charges."""
    if tok.endswith("ies") and len(tok) > 4:
        tok = tok[:-3] + "y"
    elif tok.endswith("ing") and len(tok) > 5:
        tok = tok[:-3]
    elif tok.endswith("ed") and len(tok) > 4:
        tok = tok[:-2]
    elif tok.endswith("s") and not tok.endswith("ss") and len(tok) > 3:
        tok = tok[:-1]
    if tok.endswith("e") and len(tok) > 3:
        tok = tok[:-1]
    return tok


def tokenize(text: str) -> list[str]:
    out: list[str] = []
    for tok in _TOKEN.findall(text.lower()):
        if tok in _STOP or len(tok) < 2:
            continue
        out.append(_stem(tok))
    return out


@dataclass(frozen=True)
class RetrievalResult:
    evidence: list[EvidenceItem]
    sufficient: bool
    top_substantive_score: float


class PolicyIndex:
    CATEGORY_BOOST = 1.5
    MIN_SUBSTANTIVE_SCORE = 3.0
    TOP_K = 5

    def __init__(self, policies: list[PolicyDoc]) -> None:
        self._docs = {doc.id: doc for doc in policies}
        self._sections: list[PolicySection] = [s for doc in policies for s in doc.sections]
        if not self._sections:
            raise ValueError("Policy index needs at least one section")
        corpus = [tokenize(f"{s.heading} {s.text} {self._docs[s.doc_id].title}") for s in self._sections]
        self._bm25 = BM25Okapi(corpus)

    @property
    def section_ids(self) -> set[str]:
        return {s.id for s in self._sections}

    def section(self, section_id: str) -> PolicySection | None:
        return next((s for s in self._sections if s.id == section_id), None)

    def _item(self, section: PolicySection, score: float, usable: bool) -> EvidenceItem:
        doc = self._docs[section.doc_id]
        return EvidenceItem(
            section_id=section.id,
            doc_id=doc.id,
            doc_title=doc.title,
            heading=section.heading,
            text=section.text,
            audience=section.audience,
            kind=doc.kind,
            score=round(score, 3),
            usable=usable,
        )

    def search(self, query: str, category: str) -> RetrievalResult:
        scores = self._bm25.get_scores(tokenize(query))
        substantive: list[tuple[float, PolicySection]] = []
        standards: list[tuple[float, PolicySection]] = []
        for raw, section in zip(scores, self._sections, strict=True):
            doc = self._docs[section.doc_id]
            score = float(raw) * (self.CATEGORY_BOOST if category in doc.categories else 1.0)
            (standards if doc.kind == "standard" else substantive).append((score, section))

        substantive.sort(key=lambda pair: (-pair[0], pair[1].id))
        top = [pair for pair in substantive[: self.TOP_K] if pair[0] > 0]
        top_score = top[0][0] if top else 0.0
        # Only sections from the predicted category's documents can make evidence sufficient,
        # so a stray keyword match in an unrelated policy does not license a reply.
        in_category = [
            s for score, s in top if score >= self.MIN_SUBSTANTIVE_SCORE and category in self._docs[s.doc_id].categories
        ]
        sufficient = bool(in_category)

        # Standard sections (communication and security rules) are always attached so the
        # drafter and reviewer see them; they are ordered by relevance but never make
        # evidence "sufficient" on their own.
        standards.sort(key=lambda pair: (-pair[0], pair[1].id))
        attached = standards
        usable_ids = {s.id for s in in_category}
        evidence = [self._item(s, score, s.id in usable_ids) for score, s in top] + [
            self._item(s, score, True) for score, s in attached
        ]
        return RetrievalResult(evidence=evidence, sufficient=sufficient, top_substantive_score=round(top_score, 3))
