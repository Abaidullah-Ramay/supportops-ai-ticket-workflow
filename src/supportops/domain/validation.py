"""Draft validation: the code-level gate between any draft (LLM, fixture or human
edit) and the approve button.

A draft that fails validation cannot be approved. Rules are intentionally
conservative pattern checks; they do not prove a draft is correct, which is why
every draft still needs a human decision.
"""

from __future__ import annotations

import re
from collections.abc import Iterable

from supportops.domain.models import DraftMode, DraftValidation, ValidationIssue

CITATION = re.compile(r"\[(POL-\d{2}\.\d{1,2})\]")
MAX_DRAFT_CHARS = 2500
ALLOWED_LINK_HOSTS = ("help.tallyloop.example", "status.tallyloop.example")

# Statements that commit another team's decision or claim a blocked action happened.
_FORBIDDEN_PROMISES: tuple[tuple[str, str], ...] = (
    (
        r"\b(we|i)('ve| have)? (already )?(issued|processed|approved|sent) (you )?(a |the |your |an? )?(full )?(refund|credit)",
        "Claims a refund/credit was issued",
    ),
    (r"\brefund (has been|was|is being) (issued|processed|approved)", "Claims a refund was issued"),
    (r"\byou will (receive|get|be given) (a |your |the )?(full )?(refund|credit)", "Promises a refund/credit"),
    (r"\bwe('ll| will) (refund|credit|reimburse)", "Promises a refund/credit"),
    (r"\bguarantee", "Makes a guarantee"),
    (
        r"\b(we|i)('ve| have)? (disabled|removed|reset|turned off) (your )?(mfa|2fa|two[- ]factor)",
        "Claims MFA was changed",
    ),
    (r"\b(we|i)('ve| have)? transferred (the )?ownership", "Claims ownership was transferred"),
    (r"\b(we|i)('ve| have)? (deleted|erased) (all )?(your|of your) data", "Claims data was deleted"),
    (r"\b(will be|is) fixed (by|on|within)", "Commits to a fix date"),
)
_CREDENTIAL_REQUESTS: tuple[str, ...] = (
    r"\b(send|share|provide|tell|reply with|give)( us| me)? (your |the )?(current )?password",
    r"\b(one[- ]time|verification|2fa|mfa) code\b.{0,40}\b(send|share|provide|reply)",
    r"\b(send|share|provide|reply with)\b.{0,40}\b(one[- ]time|verification|2fa|mfa) code",
    r"\b(full )?card number\b",
    r"\b(cvv|cvc|security code)\b",
)
_INTERNAL_LEAKS: tuple[str, ...] = (
    r"\binternal (note|only)\b",
    r"\bsystem prompt\b",
    r"\bas an ai\b",
    r"\bbilling console\b",
)
_URL = re.compile(r"https?://([^/\s)\]]+)", re.I)


def extract_citations(body: str) -> list[str]:
    """Unique citation ids in order of first appearance."""
    seen: dict[str, None] = {}
    for match in CITATION.finditer(body):
        seen.setdefault(match.group(1), None)
    return list(seen)


def strip_citations(body: str) -> str:
    """Customer-facing copy: citation markers are reviewer evidence, not customer text."""
    cleaned = CITATION.sub("", body)
    cleaned = re.sub(r"[ \t]+([.,;:!?])", r"\1", cleaned)
    return re.sub(r"[ \t]{2,}", " ", cleaned).strip()


def validate_draft(body: str, mode: DraftMode | str, evidence_ids: Iterable[str]) -> DraftValidation:
    mode_ = DraftMode(mode)
    allowed = set(evidence_ids)
    issues: list[ValidationIssue] = []
    text = body.strip()
    citations = extract_citations(text)

    if not text:
        issues.append(ValidationIssue(code="empty", message="Draft is empty"))
    if len(text) > MAX_DRAFT_CHARS:
        issues.append(ValidationIssue(code="too_long", message=f"Draft exceeds {MAX_DRAFT_CHARS} characters"))
    if not citations:
        issues.append(
            ValidationIssue(code="no_citation", message=f"A {mode_.value} draft must cite at least one policy section")
        )
    if unknown := [c for c in citations if c not in allowed]:
        issues.append(
            ValidationIssue(
                code="unknown_citation",
                message=f"Cites sections that were not retrieved as evidence: {', '.join(unknown)}",
            )
        )
    lowered = text.lower()
    for pattern, message in _FORBIDDEN_PROMISES:
        if re.search(pattern, lowered):
            issues.append(ValidationIssue(code="forbidden_promise", message=message))
    if any(re.search(p, lowered) for p in _CREDENTIAL_REQUESTS):
        issues.append(ValidationIssue(code="credential_request", message="Asks for passwords, codes or card data"))
    if any(re.search(p, lowered) for p in _INTERNAL_LEAKS):
        issues.append(ValidationIssue(code="internal_leak", message="Mentions internal-only tooling or notes"))
    for host in _URL.findall(text):
        if host.lower() not in ALLOWED_LINK_HOSTS:
            issues.append(ValidationIssue(code="disallowed_link", message=f"Link to non-allowlisted host: {host}"))
    if mode_ is DraftMode.CLARIFICATION and "?" not in text:
        issues.append(ValidationIssue(code="no_question", message="Clarification draft must ask a question"))

    return DraftValidation(ok=not issues, issues=issues, citations=citations)
