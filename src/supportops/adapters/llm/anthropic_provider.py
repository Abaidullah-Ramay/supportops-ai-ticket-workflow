"""Live provider: Claude via the official Anthropic Python SDK.

Uses ``messages.parse`` structured outputs so responses are schema-constrained and
then re-validated with Pydantic. Bounded by: request timeout, SDK retries (transient
errors only), ``max_tokens``, effort level, and the per-run call/cost budget enforced
by the orchestration layer. Server-side refusal fallback is enabled by default
(``SUPPORTOPS_LLM_REFUSAL_FALLBACK``); a final refusal becomes ``ProviderRefusal`` and
the workflow escalates to a human.
"""

from __future__ import annotations

import time
from typing import Any, Literal, TypeVar

import anthropic
from pydantic import BaseModel, ValidationError

from supportops.adapters.llm.base import (
    DraftRequest,
    LLMUsage,
    ProviderConfigError,
    ProviderError,
    ProviderInvalidOutput,
    ProviderRefusal,
    ProviderTimeout,
    ProviderUnavailable,
    TicketView,
)
from supportops.adapters.llm.prompts import (
    CLASSIFY_SYSTEM,
    DRAFT_SYSTEM,
    classify_user_message,
    draft_user_message,
)
from supportops.config import Settings
from supportops.domain.models import ClassificationResult, DraftContent

FALLBACK_BETA = "server-side-fallback-2026-07-01"

_OutT = TypeVar("_OutT", bound=BaseModel)


class _ClassificationOut(BaseModel):
    """Wire schema: deliberately constraint-free; domain limits are applied after parsing."""

    category: Literal["billing", "access", "bug", "how_to", "other"]
    summary: str
    customer_requests: list[str]
    missing_information: list[str]


class _DraftOut(BaseModel):
    body: str


class AnthropicProvider:
    """Implements both ``Classifier`` and ``Drafter`` against the Claude Messages API."""

    name = "anthropic"

    def __init__(self, settings: Settings, client: anthropic.Anthropic | None = None) -> None:
        self._settings = settings
        try:
            # Zero-arg credential resolution: ANTHROPIC_API_KEY or an `ant auth login` profile.
            self._client = client or anthropic.Anthropic(
                timeout=settings.llm_timeout_seconds, max_retries=settings.llm_max_retries
            )
        except anthropic.AnthropicError as exc:
            raise ProviderConfigError(
                "Anthropic credentials not found. Set ANTHROPIC_API_KEY or run `ant auth login`."
            ) from exc

    # -- public protocol methods -------------------------------------------------
    def classify(self, ticket: TicketView) -> tuple[ClassificationResult, LLMUsage]:
        out, usage = self._call(
            operation="classify",
            system=CLASSIFY_SYSTEM,
            user=classify_user_message(ticket),
            schema=_ClassificationOut,
            effort=self._settings.llm_classify_effort,
        )
        # Bounded correction: clip lengths rather than fail on verbose but valid output.
        result = ClassificationResult(
            category=out.category,
            summary=out.summary.strip()[:300],
            customer_requests=[r[:200] for r in out.customer_requests[:6]],
            missing_information=[m[:200] for m in out.missing_information[:6]],
        )
        return result, usage

    def draft(self, request: DraftRequest) -> tuple[DraftContent, LLMUsage]:
        out, usage = self._call(
            operation="draft",
            system=DRAFT_SYSTEM,
            user=draft_user_message(request),
            schema=_DraftOut,
            effort=self._settings.llm_draft_effort,
        )
        try:
            return DraftContent(body=out.body.strip()), usage
        except ValidationError as exc:
            raise ProviderInvalidOutput(f"Draft failed schema validation: {exc.errors()[0]['msg']}") from exc

    # -- internals ---------------------------------------------------------------
    def _call(
        self, *, operation: str, system: str, user: str, schema: type[_OutT], effort: str
    ) -> tuple[_OutT, LLMUsage]:
        s = self._settings
        kwargs: dict[str, Any] = {
            "model": s.llm_model,
            "max_tokens": s.llm_max_output_tokens,
            "system": system,
            "messages": [{"role": "user", "content": user}],
            "output_config": {"effort": effort},
            "output_format": schema,
        }
        started = time.perf_counter()
        try:
            # Raw response first: the SDK's structured parse would fail on a refusal's empty
            # text before we could see stop_reason, misreporting it as invalid output.
            # The beta resource exposes raw structured parsing; it is a superset of the GA
            # Messages endpoint, and the fallback beta is only added when enabled.
            extra: dict[str, Any] = {"betas": [FALLBACK_BETA], "fallbacks": "default"} if s.llm_refusal_fallback else {}
            raw: Any = self._client.beta.messages.with_raw_response.parse(**kwargs, **extra)
            envelope = raw.http_response.json()
            stop_reason = envelope.get("stop_reason")
            if stop_reason == "refusal":
                category = (envelope.get("stop_details") or {}).get("category")
                raise ProviderRefusal(f"Model declined the {operation} request (category: {category or 'unspecified'})")
            if stop_reason == "max_tokens":
                raise ProviderInvalidOutput(f"{operation} output truncated at max_tokens={s.llm_max_output_tokens}")
            response: Any = raw.parse()
        except anthropic.CredentialsError as exc:
            raise ProviderConfigError(
                "Anthropic credentials not found. Set ANTHROPIC_API_KEY or run `ant auth login`."
            ) from exc
        except anthropic.APITimeoutError as exc:
            raise ProviderTimeout(f"Claude request timed out after {s.llm_timeout_seconds}s") from exc
        except anthropic.AuthenticationError as exc:
            raise ProviderConfigError("Anthropic authentication failed; check credentials") from exc
        except anthropic.PermissionDeniedError as exc:
            raise ProviderConfigError("Anthropic credential lacks permission for this model") from exc
        except anthropic.NotFoundError as exc:
            raise ProviderConfigError(f"Model '{s.llm_model}' not found") from exc
        except anthropic.BadRequestError as exc:
            raise ProviderError(f"Claude rejected the request: {exc.message}") from exc
        except anthropic.RateLimitError as exc:
            raise ProviderUnavailable("Rate limited after SDK retries") from exc
        except anthropic.APIStatusError as exc:
            raise ProviderUnavailable(f"Claude API error {exc.status_code}") from exc
        except anthropic.APIConnectionError as exc:
            raise ProviderUnavailable("Could not reach the Claude API") from exc
        except ValidationError as exc:
            # Structured output arrived but did not match our schema.
            raise ProviderInvalidOutput(f"{operation} output failed validation") from exc

        latency_ms = round((time.perf_counter() - started) * 1000, 1)
        parsed = response.parsed_output
        if parsed is None:
            raise ProviderInvalidOutput(f"{operation} returned no structured output")

        usage = response.usage
        in_tok = (
            int(getattr(usage, "input_tokens", 0) or 0)
            + int(getattr(usage, "cache_read_input_tokens", 0) or 0)
            + int(getattr(usage, "cache_creation_input_tokens", 0) or 0)
        )
        out_tok = int(getattr(usage, "output_tokens", 0) or 0)
        cost = (in_tok * s.llm_input_usd_per_mtok + out_tok * s.llm_output_usd_per_mtok) / 1_000_000
        return parsed, LLMUsage(
            provider="anthropic",
            model=str(getattr(response, "model", s.llm_model)),
            operation=operation,
            latency_ms=latency_ms,
            input_tokens=in_tok,
            output_tokens=out_tok,
            estimated_cost_usd=round(cost, 6),
            request_id=raw.http_response.headers.get("request-id"),
        )
