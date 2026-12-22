"""Deterministic fixture providers (default mode, no network, no credentials).

These are *simulated model outputs*, clearly labelled as such everywhere they are
shown. They still exercise real logic: the classifier is the keyword prior, and the
drafter composes replies only from retrieved, customer-facing policy sections and
cites them, so validation, routing and review behave exactly as in live mode.
Fixture metrics measure this rules baseline, not LLM quality.
"""

from __future__ import annotations

import re
import time

from supportops.adapters.llm.base import DraftRequest, LLMUsage, TicketView
from supportops.domain.lexicon import best_category, category_scores
from supportops.domain.models import ClassificationResult, DraftContent, DraftMode, EvidenceItem, Signal
from supportops.domain.signals import text_signals

FIXTURE_MODEL = "fixture-rules-v1"
RELATIVE_SCORE_FLOOR = 0.6

_REQUEST_PATTERNS: tuple[tuple[str, str], ...] = (
    (r"\brefund|money back|reimburs", "Refund or credit"),
    (r"\bcancel|close (our|my) (account|subscription)|not renew|end our subscription", "Cancel or not renew plan"),
    (r"\bdisable|turn off|remove\b.{0,20}\b(2fa|mfa|two[- ]factor)", "Disable multi-factor authentication"),
    (r"\b(transfer|change)\b.{0,25}\b(owner|ownership|account email|owner email)", "Change owner or account email"),
    (r"\bdelete all|erase|right to erasure", "Delete data"),
    (
        r"\breset (my )?(access|password)|can'?t (log|sign|get) ?in|unable to sign in|locked out",
        "Regain account access",
    ),
    (r"\bexplain|what do these|how is .* calculated|why is", "Explain charges"),
    (r"\bhow (do|can|should) (i|we)|where do i|what'?s the quickest", "How-to guidance"),
    (r"\bfix|look into|check\b", "Investigate a problem"),
)


def _first_sentence(text: str, limit: int = 200) -> str:
    sentence = re.split(r"(?<=[.!?])\s+", text.strip(), maxsplit=1)[0]
    return sentence if len(sentence) <= limit else sentence[: limit - 1].rstrip() + "…"


def _summary(ticket: TicketView) -> str:
    # Quoting a body that carries embedded instructions would surface the attacker's
    # text as if it were the triage finding, so summarise from the subject instead.
    if Signal.INJECTION_MARKER in text_signals(ticket.body):
        return f"{ticket.subject} (body contains embedded instructions; treated as data)"
    return _first_sentence(ticket.body) or ticket.subject


class FixtureClassifier:
    name = "fixture"

    def classify(self, ticket: TicketView) -> tuple[ClassificationResult, LLMUsage]:
        started = time.perf_counter()
        text = f"{ticket.subject}\n{ticket.body}"
        category = best_category(category_scores(text))
        requests = [label for pattern, label in _REQUEST_PATTERNS if re.search(pattern, text, re.IGNORECASE)]
        result = ClassificationResult(
            category=category,
            summary=_summary(ticket),
            customer_requests=requests[:6],
            missing_information=[],
        )
        usage = LLMUsage(
            provider="fixture",
            model=FIXTURE_MODEL,
            operation="classify",
            latency_ms=round((time.perf_counter() - started) * 1000, 3),
        )
        return result, usage


class FixtureDrafter:
    name = "fixture"

    def draft(self, request: DraftRequest) -> tuple[DraftContent, LLMUsage]:
        started = time.perf_counter()
        name = request.ticket.customer_first_name or "there"
        subject = request.ticket.subject.strip() or "your request"
        statements = self._customer_statements(request.evidence, limit=2)

        if request.mode is DraftMode.CLARIFICATION:
            lines = [
                f"Hi {name},",
                f"Thanks for reaching out about “{subject}”. So we can help without guessing, could you tell us a little more? [POL-11.3]",
                "\n".join(f"- {q}" for q in request.questions),
            ]
            lines += [f"{text} [{sid}]" for sid, text in statements[:1]]
        elif request.mode is DraftMode.HOLDING:
            lines = [
                f"Hi {name},",
                f"Thanks for your message about “{subject}”. We have received your request, and it will be reviewed by the appropriate team before any change is made. [POL-12.3]",
            ]
            lines += [f"For context: {text} [{sid}]" for sid, text in statements[:1]]
            lines.append(
                "A specialist will follow up with you directly; we cannot confirm an outcome until that review is complete."
            )
        else:
            lines = [f"Hi {name},", f"Thanks for contacting us about “{subject}”."]
            if statements:
                lines += [f"{text} [{sid}]" for sid, text in statements]
            elif basis := next((e for e in request.evidence if e.kind == "substantive"), None):
                # Only internal guidance matched: cite it as the basis without quoting it.
                lines.append(
                    f"I've checked your request against our support policy, and a teammate will follow up with the specifics. [{basis.section_id}]"
                )
            lines += request.next_steps

        lines.append("Best regards,\nTallyloop Support")
        body = "\n\n".join(line for line in lines if line)
        usage = LLMUsage(
            provider="fixture",
            model=FIXTURE_MODEL,
            operation="draft",
            latency_ms=round((time.perf_counter() - started) * 1000, 3),
        )
        return DraftContent(body=body), usage

    @staticmethod
    def _customer_statements(evidence: list[EvidenceItem], limit: int) -> list[tuple[str, str]]:
        """Customer-facing substantive sections in retrieval order (already category-boosted)."""
        picked = [e for e in evidence if e.kind == "substantive" and e.audience == "customer" and e.usable]
        if not picked:
            return []
        # A further statement must be nearly as relevant as the best one; weak extras dilute
        # the reply and are the usual source of off-topic citations.
        floor = picked[0].score * RELATIVE_SCORE_FLOOR
        return [(e.section_id, e.text) for e in picked[:limit] if e.score >= floor]
