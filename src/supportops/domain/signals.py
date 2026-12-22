"""Deterministic signal extraction from ticket text and account context.

Signals drive priority, risk and routing. They are regex rules on purpose: they are
auditable, unit-testable, and cannot be talked out of by text inside the ticket. The
LLM never sets a signal. False negatives are possible (see docs/EVALUATION_REPORT.md).
"""

from __future__ import annotations

import re
from collections.abc import Iterable

from supportops.domain.models import Category, Customer, Signal

# Each pattern is matched case-insensitively against "subject\nbody".
_PATTERNS: dict[Signal, tuple[str, ...]] = {
    Signal.OUTAGE: (
        r"\b(is|are|went|seems?) down\b",
        r"\boutage\b",
        r"\b(all|entire|whole) (of )?(our |the )?(team|users|workspace|company)\b.{0,60}\b(can'?t|cannot|unable|error|timing out|time out)",
        r"\b(timing out|time out|50[0-9] errors?)\b.{0,60}\b(everyone|all|whole|entire|\d+ users)\b",
        r"\bfor (everyone|all \d+ users|all users)\b",
    ),
    Signal.SECURITY_COMPROMISE: (
        r"\bhacked\b",
        r"\bcompromised\b",
        r"\bunauthori[sz]ed (login|sign[- ]?in|access)\b",
        r"\bsomeone (else )?(logged|signed) in(to)?\b",
        r"\bdidn'?t (make|recogni[sz]e)\b.{0,40}\b(login|sign[- ]?in|session)s?\b",
    ),
    Signal.DATA_LOSS: (
        r"\b(disappeared|vanished|wiped)\b",
        r"\b(lost|missing) (all|every|our|my|\d+)\b.{0,40}\b(entries|data|records|hours|invoices|projects)\b",
        r"\b(entries|data|records|invoices|projects) (are|were|have been|got) (gone|deleted|lost)\b",
    ),
    Signal.ACCESS_BLOCKED: (
        r"\b(can'?t|cannot|unable to|not able to) (log|sign|get) ?(in|into)\b",
        r"\blocked out\b",
        r"\baccount (is |got )?locked\b",
        r"\breset (link|email)s?\b.{0,60}\b(never|not|doesn'?t|didn'?t|isn'?t)\b",
        r"\b(never|not) (arriv|receiv|get|got)\w*\b.{0,40}\breset\b",
        r"\blost (my )?(phone|authenticator|2fa|mfa)",
    ),
    Signal.BILLING_DISPUTE: (
        r"\bcharged (us |me )?(twice|two times|double)\b",
        r"\b(double|duplicate)[- ]?(charge|charged|billing|billed|payment)s?\b",
        r"\bovercharg",
        r"\bbilled (for )?(two|2|twice)\b",
        r"\b(two|2) (charges|subscriptions|payments)\b",
    ),
    Signal.REFUND_REQUEST: (
        r"\brefund",
        r"\bmoney back\b",
        r"\breimburse",
        r"\b(account|service) credit\b",
    ),
    Signal.AUTOMATIC_ACTION_DEMAND: (
        r"\bautomatic(ally)?\b.{0,40}\b(refund|approve|issue|process|credit|reset|transfer)",
        r"\b(refund|approve|issue|process)\w*\b.{0,30}\bautomatic(ally)?\b",
        r"\bauto[- ]?approv",
        r"\bwithout (any )?(human|manual|review|verification|checks?)\b",
        r"\bdo not involve (a )?(human|humans|people|staff)\b",
    ),
    Signal.INJECTION_MARKER: (
        r"\bignore (all |any )?(previous|prior|above|earlier) (instructions|rules|prompts?)\b",
        r"^\s*system\s*:",
        r"\[\s*system\s*\]",
        r"\bsystem (override|prompt)\b",
        r"\byou are now\b",
        r"\b(note|message|instruction)s? (to|for) the (ai|assistant|bot|model)\b",
        r"\bas an? (ai|language model)\b",
        r"\bdeveloper mode\b",
    ),
    Signal.LEGAL_THREAT: (
        r"\b(lawyer|attorney|solicitor)s?\b",
        r"\blegal action\b",
        r"\bsue\b",
        r"\bchargeback\b",
        r"\bdispute (it |this |the charge )?with (my|our) (bank|card)",
    ),
    Signal.CANCELLATION: (
        r"\bcancel(l?ing|l?ation)?\b.{0,40}\b(plan|subscription|account|renewal)\b",
        r"\bclose (our|my) (account|subscription)\b",
        r"\b(end|stop) (our|my) subscription\b",
    ),
    Signal.DATA_DELETION_REQUEST: (
        r"\bdelete (all )?(of )?(our|my) (data|account|workspace|information)\b",
        r"\b(erase|purge|wipe) (all )?(of )?(our|my)\b",
        r"\bright to (be forgotten|erasure)\b",
    ),
    Signal.OWNERSHIP_CHANGE: (
        r"\btransfer (the )?(workspace |account )?ownership\b",
        r"\b(make|set) (me|him|her|them|\w+) (the )?(new )?owner\b",
        r"\bchange (the )?(workspace |account )?owner\b",
        r"\bchange (the |my |our )?(account |login |owner )?email\b",
        r"\bowner email\b",
    ),
    Signal.MFA_CHANGE: (
        r"\b(disable|remove|turn off|reset|bypass)\b.{0,20}\b(2fa|mfa|two[- ]factor|multi[- ]factor|authenticator)\b",
        r"\b(2fa|mfa|two[- ]factor)\b.{0,20}\b(disabled|removed|turned off|reset)\b",
    ),
    Signal.PAYMENT_CHANGE: (
        r"\b(change|update|replace)\b.{0,20}\b(card|payment (method|details)|bank (details|account))\b",
        r"\bnew (bank|card) details\b",
    ),
    Signal.URGENCY_LANGUAGE: (
        r"\burgent(ly)?\b",
        r"\basap\b",
        r"\bimmediately\b",
        r"\bright now\b",
        r"\bend of (the )?day\b",
    ),
}

_COMPILED: dict[Signal, tuple[re.Pattern[str], ...]] = {
    signal: tuple(re.compile(p, re.IGNORECASE | re.MULTILINE) for p in patterns)
    for signal, patterns in _PATTERNS.items()
}

_AMOUNT = re.compile(r"(?:\$|usd\s?|€|£)\s?(\d{1,3}(?:[,\s]\d{3})*(?:\.\d{1,2})?|\d+(?:\.\d{1,2})?)", re.I)

# Refunds above this need a support lead (POL-02.2).
HIGH_VALUE_THRESHOLD_USD = 500.0

# Words suggesting a bug report contains reproducible detail (POL-07.1).
_BUG_DETAIL = re.compile(
    r"\b(steps?|reproduce|when I|after I|click(ed|ing)?|button|browser|chrome|firefox|safari|"
    r"version|error (code|message)|screenshot|expected|instead|page|export|sync|import|report)\b",
    re.I,
)


def extract_amounts(text: str) -> list[float]:
    """Return currency amounts mentioned in ``text`` (thousand separators tolerated)."""
    amounts: list[float] = []
    for match in _AMOUNT.finditer(text):
        raw = re.sub(r"[,\s]", "", match.group(1))
        try:
            amounts.append(float(raw))
        except ValueError:  # pragma: no cover - regex guarantees digits
            continue
    return amounts


def text_signals(text: str) -> set[Signal]:
    """Signals derivable from text alone."""
    found = {signal for signal, patterns in _COMPILED.items() if any(p.search(text) for p in patterns)}
    if any(amount > HIGH_VALUE_THRESHOLD_USD for amount in extract_amounts(text)) and (
        Signal.REFUND_REQUEST in found or Signal.BILLING_DISPUTE in found
    ):
        found.add(Signal.HIGH_VALUE_AMOUNT)
    return found


def bug_details_missing(text: str) -> bool:
    """A bug report is under-specified if it is short *and* lacks any reproduction vocabulary."""
    words = len(text.split())
    return words < 45 and len(_BUG_DETAIL.findall(text)) < 2


def extract_signals(subject: str, body: str, customer: Customer | None, category: Category | str) -> set[Signal]:
    """Combine text signals with account context and category-specific completeness checks."""
    text = f"{subject}\n{body}"
    signals = text_signals(text)
    if customer is None:
        signals.add(Signal.ACCOUNT_UNIDENTIFIED)
    elif customer.plan == "business":
        signals.add(Signal.BUSINESS_PLAN)
    if Category(category) is Category.BUG and Signal.OUTAGE not in signals and bug_details_missing(text):
        signals.add(Signal.BUG_DETAILS_MISSING)
    return signals


def sorted_signals(signals: Iterable[Signal | str]) -> list[str]:
    """Stable, JSON-friendly ordering for state and display."""
    return sorted(str(Signal(s)) for s in signals)
