"""Typed LangGraph state.

Every value is JSON-compatible (dicts, lists, str, numbers) so checkpoints are
portable and never require unpickling custom classes. Domain models are validated
when nodes read/write these fields.
"""

from __future__ import annotations

from typing import Any, TypedDict


class DraftState(TypedDict):
    version: int
    mode: str
    author: str
    body: str
    validation: dict[str, Any]


class ApprovalState(TypedDict):
    approval_id: str
    draft_version: int
    required_role: str


class RunState(TypedDict, total=False):
    # identity
    run_id: str
    ticket_id: str
    trace_id: str
    provider: str
    step_count: int
    # inputs
    ticket: dict[str, Any]
    customer: dict[str, Any] | None
    input_notes: list[str]
    # triage
    signals: list[str]
    prior_scores: dict[str, float]
    classification: dict[str, Any]
    classification_source: str  # "model" | "keyword_prior_fallback"
    priority: dict[str, Any]
    risk: dict[str, Any]
    possible_duplicate: dict[str, Any] | None
    retrieval: dict[str, Any]
    uncertainty: dict[str, Any]
    degraded: list[dict[str, str]]  # provider failures that forced manual handling
    route: str
    route_reasons: list[str]
    required_role: str
    action_plan: list[dict[str, Any]]
    # drafting
    draft: DraftState
    draft_attempts: int
    llm_calls: int
    est_cost_usd: float
    llm_usage: list[dict[str, Any]]
    # review
    approval: ApprovalState | None
    decision: dict[str, Any] | None
    outcome: dict[str, Any] | None
