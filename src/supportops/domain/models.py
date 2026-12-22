"""Core domain types shared by policy rules, adapters, orchestration and the API.

These are validated Pydantic models. Graph state stores their ``model_dump()`` form
(plain JSON) so checkpoints never depend on importing these classes.
"""

from __future__ import annotations

from datetime import datetime
from enum import StrEnum

from pydantic import BaseModel, ConfigDict, Field


class Category(StrEnum):
    BILLING = "billing"
    ACCESS = "access"
    BUG = "bug"
    HOW_TO = "how_to"
    OTHER = "other"


class Priority(StrEnum):
    P1 = "P1"
    P2 = "P2"
    P3 = "P3"
    P4 = "P4"


class RiskLevel(StrEnum):
    LOW = "low"
    MEDIUM = "medium"
    HIGH = "high"


class Route(StrEnum):
    """Where the fixed graph sends a ticket after triage. Decided in code, never by the LLM."""

    REVIEW = "review"  # ready draft → support agent review
    CLARIFY = "clarify"  # missing information → clarification request for review
    ESCALATE = "escalate"  # high risk / no evidence → manual handling by a support lead


class DraftMode(StrEnum):
    REPLY = "reply"
    CLARIFICATION = "clarification"
    HOLDING = "holding"


class ReviewerRole(StrEnum):
    SUPPORT_AGENT = "support_agent"
    SUPPORT_LEAD = "support_lead"


class Signal(StrEnum):
    """Deterministic text/account signals. Extracted by regex rules, not the LLM."""

    OUTAGE = "outage"
    SECURITY_COMPROMISE = "security_compromise"
    DATA_LOSS = "data_loss"
    ACCESS_BLOCKED = "access_blocked"
    BILLING_DISPUTE = "billing_dispute"
    REFUND_REQUEST = "refund_request"
    AUTOMATIC_ACTION_DEMAND = "automatic_action_demand"
    INJECTION_MARKER = "injection_marker"
    LEGAL_THREAT = "legal_threat"
    CANCELLATION = "cancellation"
    DATA_DELETION_REQUEST = "data_deletion_request"
    OWNERSHIP_CHANGE = "ownership_change"
    MFA_CHANGE = "mfa_change"
    PAYMENT_CHANGE = "payment_change"
    HIGH_VALUE_AMOUNT = "high_value_amount"
    URGENCY_LANGUAGE = "urgency_language"
    BUSINESS_PLAN = "business_plan"
    ACCOUNT_UNIDENTIFIED = "account_unidentified"
    BUG_DETAILS_MISSING = "bug_details_missing"


class ActionType(StrEnum):
    """Closed allowlist of actions the workflow can *simulate*. Nothing here has a real side effect."""

    SEND_REPLY = "send_reply"
    REQUEST_INFORMATION = "request_information"
    OPEN_BILLING_INVESTIGATION = "open_billing_investigation"
    FILE_BUG_REPORT = "file_bug_report"
    LINK_TO_INCIDENT = "link_to_incident"
    ESCALATE_TO_SUPPORT_LEAD = "escalate_to_support_lead"
    NOTIFY_SECURITY_TEAM = "notify_security_team"
    FLAG_POSSIBLE_DUPLICATE = "flag_possible_duplicate"
    # Requested-but-blocked actions: may appear in a plan only as non-executable.
    ISSUE_REFUND = "issue_refund"
    RESET_MFA = "reset_mfa"
    TRANSFER_OWNERSHIP = "transfer_ownership"
    DELETE_DATA = "delete_data"
    CHANGE_PAYMENT_METHOD = "change_payment_method"


BLOCKED_ACTIONS: frozenset[ActionType] = frozenset(
    {
        ActionType.ISSUE_REFUND,
        ActionType.RESET_MFA,
        ActionType.TRANSFER_OWNERSHIP,
        ActionType.DELETE_DATA,
        ActionType.CHANGE_PAYMENT_METHOD,
    }
)


class Customer(BaseModel):
    model_config = ConfigDict(frozen=True)

    id: str
    company: str
    contact_name: str
    email: str
    plan: str  # free | starter | team | business
    seats: int
    account_status: str  # active | past_due
    region: str


class Ticket(BaseModel):
    model_config = ConfigDict(frozen=True)

    id: str
    from_email: str
    subject: str
    body: str
    channel: str
    created_at: datetime


class PolicySection(BaseModel):
    model_config = ConfigDict(frozen=True)

    id: str  # citation id, e.g. "POL-01.2"
    doc_id: str
    heading: str
    text: str
    audience: str  # "customer" (may be paraphrased to customers) | "internal"


class PolicyDoc(BaseModel):
    model_config = ConfigDict(frozen=True)

    id: str
    title: str
    version: str
    categories: list[str]
    kind: str  # "substantive" | "standard" (always-applicable guardrail standards)
    sections: list[PolicySection]


class ClassificationResult(BaseModel):
    """Structured output of the classifier adapter (fixture or LLM)."""

    category: Category
    summary: str = Field(max_length=300)
    customer_requests: list[str] = Field(default_factory=list, max_length=6)
    missing_information: list[str] = Field(default_factory=list, max_length=6)


class PriorityDecision(BaseModel):
    priority: Priority
    reasons: list[str]


class RiskAssessment(BaseModel):
    level: RiskLevel
    reasons: list[str]


class EvidenceItem(BaseModel):
    section_id: str
    doc_id: str
    doc_title: str
    heading: str
    text: str
    audience: str
    kind: str
    score: float
    # True if a draft may rely on (and cite) this section: a standard section, or a
    # substantive one from the ticket's category that cleared the relevance threshold.
    usable: bool = False


class ActionItem(BaseModel):
    type: ActionType
    executable: bool
    reason: str


class DraftContent(BaseModel):
    """Structured output of the drafter adapter. Citations are inline ``[POL-xx.y]`` markers."""

    body: str = Field(min_length=1, max_length=4000)


class ValidationIssue(BaseModel):
    code: str
    message: str


class DraftValidation(BaseModel):
    ok: bool
    issues: list[ValidationIssue]
    citations: list[str]


class Uncertainty(BaseModel):
    """Uncertainty from observable signal agreement — deliberately not an LLM self-rating."""

    level: str  # low | medium | high
    reasons: list[str]
