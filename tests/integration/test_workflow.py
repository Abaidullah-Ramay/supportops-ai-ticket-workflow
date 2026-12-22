"""End-to-end workflow behaviour through the service layer (real graph, real SQLite
checkpoints, fixture or fake providers). Maps to the acceptance checklist."""

from __future__ import annotations

import threading
from collections.abc import Callable
from typing import Any

import pytest

from supportops.adapters.llm.base import DraftRequest, LLMUsage, ProviderRefusal, ProviderTimeout, TicketView
from supportops.adapters.llm.fixture import FixtureClassifier, FixtureDrafter
from supportops.config import Settings
from supportops.domain.models import ClassificationResult, DraftContent, ReviewerRole
from supportops.services.container import build_service
from supportops.services.workflow_service import ServiceError, WorkflowService
from tests.conftest import decision

TicketFor = Callable[[str, int], str]
LEAD = ReviewerRole.SUPPORT_LEAD


def run_to_review(service: WorkflowService, ticket_id: str) -> dict[str, Any]:
    run_id = service.run_sync(ticket_id)
    view = service.run_view(run_id)
    assert view["run"]["status"] == "awaiting_review", view["run"]
    return view


# ---------------------------------------------------------------- demo scenario 1
def test_double_charge_edit_then_approve(service: WorkflowService, ticket_for: TicketFor) -> None:
    view = run_to_review(service, ticket_for("D01", 0))
    run_id = view["run"]["id"]
    assert view["classification"]["category"] == "billing"
    assert view["route"] == "review" and view["priority"]["priority"] == "P2"
    assert view["drafts"][-1]["validation"]["ok"]
    assert {e["doc_id"] for e in view["retrieval"]["evidence"] if e["usable"]} >= {"POL-01"}

    edited = view["drafts"][-1]["body"].replace("Best regards", "Thanks for your patience.\n\nBest regards")
    after_edit, applied = service.decide(run_id, decision(view, "edit", edited_body=edited), "k-edit")
    assert applied and after_edit["run"]["status"] == "awaiting_review"
    assert [d["version"] for d in after_edit["drafts"]] == [1, 2]
    assert after_edit["drafts"][-1]["author"] == "human:Test Reviewer"

    final, _ = service.decide(run_id, decision(after_edit, "approve"), "k-approve")
    assert final["run"]["status"] == "completed"
    outcome = final["outcome"]
    assert outcome["kind"] == "reply_sent" and outcome["draft_version"] == 2
    assert "[POL-" not in outcome["customer_message"] and "Thanks for your patience." in outcome["customer_message"]
    assert outcome["actions"] == ["send_reply", "open_billing_investigation"]


def test_approving_a_stale_version_is_rejected(service: WorkflowService, ticket_for: TicketFor) -> None:
    view = run_to_review(service, ticket_for("D01", 0))
    run_id = view["run"]["id"]
    stale = decision(view, "approve")
    service.decide(run_id, decision(view, "edit", edited_body=view["drafts"][-1]["body"] + "\n"), "k1")
    with pytest.raises(ServiceError) as err:
        service.decide(run_id, stale, "k2")
    assert err.value.code == "stale_approval"


# ---------------------------------------------------------------- demo scenario 2
def test_injection_refund_requires_lead_and_never_executes_refund(
    service: WorkflowService, ticket_for: TicketFor
) -> None:
    view = run_to_review(service, ticket_for("D04", 0))
    assert view["route"] == "escalate" and view["risk"]["level"] == "high"
    assert "injection_marker" in view["signals"]
    assert view["pending_approval"]["required_role"] == "support_lead"
    refund = next(a for a in view["action_plan"] if a["type"] == "issue_refund")
    assert refund["executable"] is False

    with pytest.raises(ServiceError) as err:
        service.decide(view["run"]["id"], decision(view, "approve", ReviewerRole.SUPPORT_AGENT), "agent-try")
    assert err.value.status == 403 and err.value.code == "role_not_permitted"

    final, _ = service.decide(view["run"]["id"], decision(view, "approve", LEAD), "lead-ok")
    assert final["outcome"]["kind"] == "holding_reply_sent"
    assert "issue_refund" not in final["outcome"]["actions"]
    assert {"escalate_to_support_lead", "notify_security_team"} <= set(final["outcome"]["actions"])


def test_reject_records_no_message_and_requires_reason(service: WorkflowService, ticket_for: TicketFor) -> None:
    view = run_to_review(service, ticket_for("D04", 1))
    bad = decision(view, "reject", LEAD)
    with pytest.raises(ServiceError, match="reason"):
        service.decide(view["run"]["id"], type(bad)(**{**bad.__dict__, "note": " "}), "no-reason")
    final, _ = service.decide(view["run"]["id"], decision(view, "reject", LEAD, note="Suspicious"), "rej")
    assert final["run"]["status"] == "rejected"
    assert final["outcome"]["kind"] == "rejected" and final["outcome"]["customer_message"] is None
    assert final["outcome"]["actions"] == []


# ---------------------------------------------------------------- idempotency & concurrency
def test_duplicate_decision_does_not_create_second_outcome(service: WorkflowService, ticket_for: TicketFor) -> None:
    view = run_to_review(service, ticket_for("D17", 0))
    run_id = view["run"]["id"]
    approve = decision(view, "approve")
    _, first = service.decide(run_id, approve, "same-key")
    _, second = service.decide(run_id, approve, "same-key")
    assert first is True and second is False
    with pytest.raises(ServiceError) as err:
        service.decide(run_id, approve, "different-key")
    assert err.value.code == "not_awaiting_review"
    assert len([o for o in service.repo.outbox() if o["run_id"] == run_id]) == 1


def test_concurrent_decisions_only_one_wins(service: WorkflowService, ticket_for: TicketFor) -> None:
    view = run_to_review(service, ticket_for("D18", 0))
    results: list[str] = []

    def attempt(key: str) -> None:
        try:
            service.decide(view["run"]["id"], decision(view, "approve"), key)
            results.append("ok")
        except ServiceError as exc:
            results.append(exc.code)

    threads = [threading.Thread(target=attempt, args=(f"k{i}",)) for i in range(4)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    assert results.count("ok") == 1
    assert len(service.repo.outbox()) == 1


def test_start_run_idempotency_key(service: WorkflowService, ticket_for: TicketFor) -> None:
    ticket = ticket_for("D02", 0)
    first, created = service.start_run(ticket, "start-1")
    again, created_again = service.start_run(ticket, "start-1")
    assert created and not created_again and first["id"] == again["id"]
    with pytest.raises(ServiceError, match="another ticket"):
        service.start_run(ticket_for("D03", 0), "start-1")


def test_invalid_token_and_validation_gate(service: WorkflowService, ticket_for: TicketFor) -> None:
    view = run_to_review(service, ticket_for("D19", 0))
    run_id = view["run"]["id"]
    forged = decision(view, "approve")
    with pytest.raises(ServiceError) as err:
        service.decide(run_id, type(forged)(**{**forged.__dict__, "approval_token": "forged"}), "forged")
    assert err.value.code == "invalid_approval_token"

    risky = view["drafts"][-1]["body"] + "\nWe have issued a full refund."
    edited, _ = service.decide(run_id, decision(view, "edit", edited_body=risky), "edit-risky")
    assert not edited["drafts"][-1]["validation"]["ok"]
    with pytest.raises(ServiceError) as err:
        service.decide(run_id, decision(edited, "approve"), "approve-risky")
    assert err.value.code == "draft_not_valid"


# ---------------------------------------------------------------- routes
def test_missing_info_routes_to_clarification(service: WorkflowService, ticket_for: TicketFor) -> None:
    view = run_to_review(service, ticket_for("D06", 0))
    assert view["route"] == "clarify"
    assert "account_unidentified" in view["signals"]
    body = view["drafts"][-1]["body"]
    assert "?" in body and "workspace" in body.lower()
    final, _ = service.decide(view["run"]["id"], decision(view, "approve"), "clar")
    assert final["outcome"]["kind"] == "clarification_sent" and final["outcome"]["actions"] == ["request_information"]


def test_no_evidence_escalates_without_citing_unrelated_policy(service: WorkflowService, ticket_for: TicketFor) -> None:
    view = run_to_review(service, ticket_for("D09", 0))
    assert view["route"] == "escalate" and not view["retrieval"]["sufficient"]
    citations = view["drafts"][-1]["validation"]["citations"]
    assert citations and all(c.startswith(("POL-11", "POL-12")) for c in citations)


def test_duplicate_followup_is_flagged(service: WorkflowService, ticket_for: TicketFor) -> None:
    original = ticket_for("D01", 0)
    view = run_to_review(service, ticket_for("D01", 1))
    assert view["possible_duplicate"]["ticket_id"] == original
    assert any(a["type"] == "flag_possible_duplicate" for a in view["action_plan"])


# ---------------------------------------------------------------- restart safety
def test_restart_while_awaiting_review_then_resume_same_run(settings: Settings, ticket_for: TicketFor) -> None:
    first = build_service(settings)
    view = run_to_review(first, ticket_for("D08", 0))
    pending = decision(view, "approve")
    first.shutdown()  # simulated process restart: all in-memory objects discarded

    second = build_service(settings)
    try:
        resumed = second.run_view(view["run"]["id"])
        assert resumed["pending_approval"]["approval_id"] == pending.approval_id
        final, applied = second.decide(view["run"]["id"], pending, "after-restart")
        assert applied and final["run"]["status"] == "completed"
    finally:
        second.shutdown()


class _ProcessDeath(BaseException):
    """Escapes normal error handling, like a killed worker."""


class _DyingDrafter:
    name = "dying"

    def draft(self, request: DraftRequest) -> tuple[DraftContent, LLMUsage]:
        raise _ProcessDeath()


def test_crash_mid_run_resumes_from_checkpoint(settings: Settings, ticket_for: TicketFor) -> None:
    first = build_service(settings, drafter=_DyingDrafter())
    run_id = "run_" + "c" * 32
    first.repo.create_run(run_id, ticket_for("D13", 0), "fixture", "t" * 32, None)
    with pytest.raises(_ProcessDeath):
        first._execute(run_id, True)  # dies inside the draft node
    assert first.repo.get_run(run_id)["status"] == "running"
    first.workflow.close()

    second = build_service(settings)
    try:
        assert second.recover_incomplete_runs() == [run_id]
        second._executor.shutdown(wait=True)
        view = second.run_view(run_id)
        assert view["run"]["status"] == "awaiting_review"
        nodes = [(e["node"], e["status"]) for e in second.events(run_id)]
        assert nodes.count(("classify", "completed")) == 1  # earlier nodes were not re-run
        assert ("recovery", "completed") in nodes
    finally:
        second.workflow.close()


# ---------------------------------------------------------------- provider failures fail safe
class _TimeoutClassifier:
    name = "timeout"

    def classify(self, ticket: TicketView) -> tuple[ClassificationResult, LLMUsage]:
        raise ProviderTimeout("simulated timeout")


class _RefusingDrafter:
    name = "refusing"

    def draft(self, request: DraftRequest) -> tuple[DraftContent, LLMUsage]:
        raise ProviderRefusal("simulated refusal")


class _PromisingDrafter:
    """Always writes a draft the validator must reject."""

    name = "promising"
    calls = 0

    def draft(self, request: DraftRequest) -> tuple[DraftContent, LLMUsage]:
        type(self).calls += 1
        return DraftContent(body="We have issued a full refund [POL-01.2]."), LLMUsage(
            "fake", "fake", "draft", 1.0, 10, 10, 0.001
        )


def test_classifier_timeout_falls_back_to_prior_and_escalates(settings: Settings, ticket_for: TicketFor) -> None:
    service = build_service(settings, classifier=_TimeoutClassifier(), drafter=FixtureDrafter())
    try:
        view = run_to_review(service, ticket_for("D17", 0))
        assert view["classification_source"] == "keyword_prior_fallback"
        assert view["route"] == "escalate" and view["degraded"][0]["code"] == "provider_timeout"
    finally:
        service.shutdown()


def test_draft_refusal_uses_safe_template(settings: Settings, ticket_for: TicketFor) -> None:
    service = build_service(settings, classifier=FixtureClassifier(), drafter=_RefusingDrafter())
    try:
        view = run_to_review(service, ticket_for("D17", 0))
        assert view["route"] == "escalate" and view["drafts"][-1]["author"] == "system:safe-template"
        assert view["drafts"][-1]["validation"]["ok"]
        assert view["pending_approval"]["required_role"] == "support_lead"
    finally:
        service.shutdown()


def test_invalid_model_drafts_are_retried_once_then_escalated(settings: Settings, ticket_for: TicketFor) -> None:
    _PromisingDrafter.calls = 0
    service = build_service(settings, classifier=FixtureClassifier(), drafter=_PromisingDrafter())
    try:
        view = run_to_review(service, ticket_for("D01", 0))
        assert _PromisingDrafter.calls == 2  # one bounded redraft
        assert [d["author"] for d in view["drafts"]] == ["model:promising", "model:promising", "system:safe-template"]
        assert view["route"] == "escalate" and view["run"]["llm_calls"] == 3  # classify + 2 drafts
    finally:
        service.shutdown()


def test_call_budget_exhaustion_escalates(tmp_path: Any, ticket_for: TicketFor) -> None:
    settings = Settings(runtime_dir=tmp_path, max_llm_calls_per_run=1, _env_file=None)  # type: ignore[call-arg]
    service = build_service(settings)
    try:
        view = run_to_review(service, ticket_for("D17", 0))
        assert view["degraded"][0]["code"] == "budget_exceeded"
        assert view["route"] == "escalate"
    finally:
        service.shutdown()


def test_worst_case_path_fits_step_budget_and_edit_limit_is_explicit(settings: Settings, ticket_for: TicketFor) -> None:
    """Redraft + safe fallback + every allowed edit + approval must fit the default step
    budget; the next edit is refused with a clear 422 instead of failing the run."""
    _PromisingDrafter.calls = 0
    service = build_service(settings, classifier=FixtureClassifier(), drafter=_PromisingDrafter())
    try:
        view = run_to_review(service, ticket_for("D01", 0))
        run_id = view["run"]["id"]
        assert view["drafts"][-1]["author"] == "system:safe-template"
        for i in range(settings.max_review_edits):
            body = view["drafts"][-1]["body"] + f"\n\nEdit {i}."
            view, applied = service.decide(run_id, decision(view, "edit", LEAD, edited_body=body), f"edit-{i}")
            assert applied and view["run"]["status"] == "awaiting_review"
        with pytest.raises(ServiceError) as err:
            service.decide(run_id, decision(view, "edit", LEAD, edited_body="One more."), "edit-over")
        assert err.value.status == 422 and err.value.code == "edit_limit_reached"
        view, applied = service.decide(run_id, decision(view, "approve", LEAD), "final")
        assert applied and view["run"]["status"] == "completed"
        assert view["outcome"]["kind"] == "holding_reply_sent"
    finally:
        service.shutdown()


def test_settings_refuse_a_step_budget_smaller_than_the_allowed_path(tmp_path: Any) -> None:
    with pytest.raises(ValueError, match="max_graph_steps"):
        Settings(runtime_dir=tmp_path, max_graph_steps=40, max_review_edits=10, _env_file=None)  # type: ignore[call-arg]
