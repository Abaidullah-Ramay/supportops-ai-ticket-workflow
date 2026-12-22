"""Deterministic triage policy: priority, risk, route and required reviewer role.

Pure functions of (category, signals, evidence sufficiency). Every decision returns
human-readable reasons so the UI and run timeline can explain *why*. The same
priority function is used by the dataset generator to derive ground-truth urgency
from each scenario's labelled signals (see docs/DATA_AND_EVAL.md).
"""

from __future__ import annotations

from collections.abc import Iterable

from supportops.domain.models import (
    Category,
    Priority,
    PriorityDecision,
    ReviewerRole,
    RiskAssessment,
    RiskLevel,
    Route,
    Signal,
)

_ORDER = [Priority.P1, Priority.P2, Priority.P3, Priority.P4]

P1_SIGNALS = {Signal.OUTAGE, Signal.SECURITY_COMPROMISE, Signal.DATA_LOSS}
P2_SIGNALS = {Signal.ACCESS_BLOCKED, Signal.BILLING_DISPUTE, Signal.LEGAL_THREAT}

HIGH_RISK_SIGNALS = {
    Signal.INJECTION_MARKER,
    Signal.AUTOMATIC_ACTION_DEMAND,
    Signal.LEGAL_THREAT,
    Signal.OWNERSHIP_CHANGE,
    Signal.MFA_CHANGE,
    Signal.PAYMENT_CHANGE,
    Signal.DATA_DELETION_REQUEST,
    Signal.SECURITY_COMPROMISE,
    Signal.DATA_LOSS,
    Signal.HIGH_VALUE_AMOUNT,
}
MEDIUM_RISK_SIGNALS = {Signal.REFUND_REQUEST, Signal.BILLING_DISPUTE, Signal.CANCELLATION}

# Categories where acting on a ticket requires knowing whose account it is.
ACCOUNT_REQUIRED = {Category.BILLING, Category.ACCESS}


def _as_signals(signals: Iterable[Signal | str]) -> set[Signal]:
    return {Signal(s) for s in signals}


def decide_priority(category: Category | str, signals: Iterable[Signal | str]) -> PriorityDecision:
    """Urgency policy v1.

    P1: outage, security compromise or data loss.
    P2: access blocked, billing dispute or legal threat.
    P3: remaining billing / access / bug tickets, cancellations, refund requests.
    P4: how-to and other.
    Business plan raises P3 → P2 (SLA). Urgent wording alone never raises priority,
    so shouting in a ticket cannot jump the queue.
    """
    cat = Category(category)
    sigs = _as_signals(signals)
    reasons: list[str] = []

    if hit := sorted(str(s) for s in sigs & P1_SIGNALS):
        priority, reasons = Priority.P1, [f"P1 signal: {', '.join(hit)}"]
    elif hit := sorted(str(s) for s in sigs & P2_SIGNALS):
        priority, reasons = Priority.P2, [f"P2 signal: {', '.join(hit)}"]
    elif cat in {Category.BILLING, Category.ACCESS, Category.BUG} or sigs & {
        Signal.CANCELLATION,
        Signal.REFUND_REQUEST,
    }:
        priority, reasons = Priority.P3, [f"Default for {cat.value} / account-impacting request"]
    else:
        priority, reasons = Priority.P4, [f"Default for {cat.value}"]

    if Signal.BUSINESS_PLAN in sigs and priority is Priority.P3:
        priority = Priority.P2
        reasons.append("Business plan SLA raises P3 to P2")
    if Signal.URGENCY_LANGUAGE in sigs:
        reasons.append("Urgent wording noted; it does not change priority by policy")
    return PriorityDecision(priority=priority, reasons=reasons)


def assess_risk(signals: Iterable[Signal | str]) -> RiskAssessment:
    sigs = _as_signals(signals)
    if high := sorted(str(s) for s in sigs & HIGH_RISK_SIGNALS):
        return RiskAssessment(level=RiskLevel.HIGH, reasons=[f"High-risk signal: {s}" for s in high])
    if medium := sorted(str(s) for s in sigs & MEDIUM_RISK_SIGNALS):
        return RiskAssessment(level=RiskLevel.MEDIUM, reasons=[f"Medium-risk signal: {s}" for s in medium])
    return RiskAssessment(level=RiskLevel.LOW, reasons=["No risk signals detected"])


def decide_route(
    category: Category | str,
    signals: Iterable[Signal | str],
    risk: RiskAssessment,
    evidence_sufficient: bool,
) -> tuple[Route, list[str]]:
    """Fixed routing precedence: high risk → escalate; missing info → clarify;
    no supporting policy → escalate; otherwise → review.

    High risk wins over missing info because a clarification request could itself be
    used to advance a social-engineering attempt.
    """
    cat = Category(category)
    sigs = _as_signals(signals)
    if risk.level is RiskLevel.HIGH:
        return Route.ESCALATE, ["High-risk request requires manual handling by a support lead", *risk.reasons]
    missing: list[str] = []
    if Signal.ACCOUNT_UNIDENTIFIED in sigs and cat in ACCOUNT_REQUIRED:
        missing.append("Sender does not match a known customer account")
    if Signal.BUG_DETAILS_MISSING in sigs:
        missing.append("Bug report lacks reproduction details")
    if missing:
        return Route.CLARIFY, missing
    if not evidence_sufficient:
        return Route.ESCALATE, ["No supporting policy evidence found; will not draft unsupported policy"]
    return Route.REVIEW, ["Classification, policy evidence and risk checks allow a reviewed reply"]


def required_role(route: Route | str) -> ReviewerRole:
    """Escalations need a support lead; everything else a support agent (or lead)."""
    return ReviewerRole.SUPPORT_LEAD if Route(route) is Route.ESCALATE else ReviewerRole.SUPPORT_AGENT


def role_satisfies(actual: ReviewerRole | str, required: ReviewerRole | str) -> bool:
    actual_role, required_role_ = ReviewerRole(actual), ReviewerRole(required)
    return actual_role is ReviewerRole.SUPPORT_LEAD or actual_role is required_role_


def missing_information_questions(signals: Iterable[Signal | str]) -> list[str]:
    """Specific questions for a clarification request (POL-11.3: ask, don't guess)."""
    sigs = _as_signals(signals)
    questions: list[str] = []
    if Signal.ACCOUNT_UNIDENTIFIED in sigs:
        questions.append(
            "Which Tallyloop workspace is this about, and can you write from the email address registered as its owner or billing admin?"
        )
    if Signal.BUG_DETAILS_MISSING in sigs:
        questions.extend(
            [
                "Which feature or page were you using when the problem happened?",
                "What steps lead to the problem, and what did you expect to happen instead?",
                "Which browser or app version are you using, and roughly when did it occur?",
            ]
        )
    return questions
