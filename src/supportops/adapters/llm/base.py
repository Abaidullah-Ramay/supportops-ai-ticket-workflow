"""Provider-neutral interfaces for the two model-backed steps: classify and draft.

The orchestration layer depends only on these protocols, so fixture and live
providers are interchangeable and tests inject fakes. Providers receive data, never
tools: they cannot trigger actions, routing or approvals.
"""

from __future__ import annotations

from dataclasses import asdict, dataclass, field
from typing import Any, Protocol

from supportops.domain.models import ClassificationResult, DraftContent, DraftMode, EvidenceItem


class ProviderError(RuntimeError):
    """Base class for provider failures. ``code`` is safe to show in the UI."""

    code = "provider_error"


class ProviderConfigError(ProviderError):
    code = "provider_not_configured"


class ProviderTimeout(ProviderError):
    code = "provider_timeout"


class ProviderRefusal(ProviderError):
    code = "provider_refusal"


class ProviderInvalidOutput(ProviderError):
    code = "provider_invalid_output"


class ProviderUnavailable(ProviderError):
    code = "provider_unavailable"


@dataclass(frozen=True)
class LLMUsage:
    provider: str
    model: str
    operation: str
    latency_ms: float
    input_tokens: int | None = None
    output_tokens: int | None = None
    # Estimate from configured list prices; None when unknown (fixture mode).
    estimated_cost_usd: float | None = None
    request_id: str | None = None

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass(frozen=True)
class TicketView:
    """What a provider may see about a ticket: content plus non-sensitive account context."""

    ticket_id: str
    subject: str
    body: str
    customer_plan: str | None
    customer_first_name: str | None


@dataclass(frozen=True)
class DraftRequest:
    ticket: TicketView
    mode: DraftMode
    category: str
    summary: str
    evidence: list[EvidenceItem]
    next_steps: list[str]
    questions: list[str] = field(default_factory=list)
    # Validator feedback from a rejected previous attempt (bounded redraft).
    previous_issues: list[str] = field(default_factory=list)


class Classifier(Protocol):
    name: str

    def classify(self, ticket: TicketView) -> tuple[ClassificationResult, LLMUsage]: ...


class Drafter(Protocol):
    name: str

    def draft(self, request: DraftRequest) -> tuple[DraftContent, LLMUsage]: ...
