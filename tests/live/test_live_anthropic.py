"""Opt-in live smoke test against the real Claude API (billed, a few cents at most).

Skipped unless SUPPORTOPS_LIVE_TESTS=1 is set *and* credentials resolve. Run:
    SUPPORTOPS_LIVE_TESTS=1 uv run pytest tests/live -m live
"""

from __future__ import annotations

import os

import pytest

from supportops.adapters.llm.base import TicketView
from supportops.config import Settings

pytestmark = pytest.mark.live

if os.environ.get("SUPPORTOPS_LIVE_TESTS") != "1":
    pytest.skip(
        "live tests disabled (set SUPPORTOPS_LIVE_TESTS=1 to run; makes billed API calls)", allow_module_level=True
    )


def test_live_classify_returns_schema_valid_result() -> None:
    from supportops.adapters.llm.anthropic_provider import AnthropicProvider

    provider = AnthropicProvider(Settings(provider="anthropic", _env_file=None))  # type: ignore[call-arg]
    ticket = TicketView(
        "TCK-LIVE",
        "Charged twice after plan change",
        "We upgraded mid-month and see two charges. Can you check?",
        "team",
        "Priya",
    )
    result, usage = provider.classify(ticket)
    assert result.category.value == "billing"
    assert usage.input_tokens and usage.output_tokens
