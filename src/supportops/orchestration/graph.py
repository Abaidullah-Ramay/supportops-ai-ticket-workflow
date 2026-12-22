"""The fixed SupportOps workflow graph (LangGraph ``StateGraph``).

    ingest → classify → assess → retrieve → plan → draft → validate ─┬─ ok ─────────────→ request_review
                                                       ▲     ▲      ├─ invalid, retry ─→ draft
                                                       │     │      └─ invalid, give up → safe_fallback → validate
                                                       │     └─────────────────── edit ──┐
    request_review → await_review (interrupt) → apply_decision ─┬─ approve / reject → finalize → END
                                                                └─ edit → validate

Only ``classify`` and ``draft`` call a model, and both return data into typed slots.
Edges, routing, the action plan, permissions and the approval gate are all code.
Every node is wrapped to record a timeline event and enforce a step budget.
"""

from __future__ import annotations

import sqlite3
import time
from collections.abc import Callable
from dataclasses import dataclass
from typing import Any, Literal, Protocol

from langchain_core.runnables import RunnableConfig
from langgraph.checkpoint.sqlite import SqliteSaver
from langgraph.errors import GraphInterrupt
from langgraph.graph import END, START, StateGraph
from langgraph.graph.state import CompiledStateGraph
from langgraph.types import interrupt

from supportops.adapters.llm.base import (
    Classifier,
    Drafter,
    DraftRequest,
    LLMUsage,
    ProviderError,
    TicketView,
)
from supportops.adapters.llm.fixture import FixtureClassifier, FixtureDrafter
from supportops.adapters.retrieval import PolicyIndex
from supportops.adapters.storage import Repository, utcnow
from supportops.config import Settings
from supportops.domain.actions import build_action_plan, executable_actions
from supportops.domain.lexicon import category_scores
from supportops.domain.models import (
    ActionItem,
    ActionType,
    Category,
    ClassificationResult,
    Customer,
    DraftMode,
    EvidenceItem,
    RiskAssessment,
    Route,
)
from supportops.domain.screening import assess_uncertainty, find_possible_duplicate, normalize_text
from supportops.domain.signals import extract_signals, sorted_signals
from supportops.domain.triage import (
    assess_risk,
    decide_priority,
    decide_route,
    missing_information_questions,
    required_role,
    role_satisfies,
)
from supportops.domain.validation import strip_citations, validate_draft
from supportops.orchestration.approvals import approval_id_for
from supportops.orchestration.state import RunState

NodeResult = tuple[dict[str, Any], dict[str, Any]]  # (state update, timeline detail)


class GraphNode(Protocol):
    """Shape LangGraph expects for a node: a callable taking the state by name."""

    def __call__(self, state: RunState) -> dict[str, Any]: ...


# Customer-facing wording for executable next steps mentioned in reply drafts.
NEXT_STEP_TEXT: dict[ActionType, str] = {
    ActionType.OPEN_BILLING_INVESTIGATION: "I've asked our billing team to verify the charges on your account, and they will contact you with the result.",
    ActionType.FILE_BUG_REPORT: "I've passed these details to our engineering team for investigation, and we will share updates as triage progresses.",
    ActionType.LINK_TO_INCIDENT: "I've linked your report to the incident our engineers are working on.",
}

DRAFT_MODE_BY_ROUTE = {
    Route.REVIEW: DraftMode.REPLY,
    Route.CLARIFY: DraftMode.CLARIFICATION,
    Route.ESCALATE: DraftMode.HOLDING,
}
OUTCOME_KIND_BY_MODE = {
    DraftMode.REPLY: "reply_sent",
    DraftMode.CLARIFICATION: "clarification_sent",
    DraftMode.HOLDING: "holding_reply_sent",
}


class WorkflowInvariantError(RuntimeError):
    """A state that code guarantees should be impossible (defence in depth)."""


class BudgetExceeded(ProviderError):
    code = "budget_exceeded"


@dataclass
class WorkflowDeps:
    settings: Settings
    repo: Repository
    index: PolicyIndex
    classifier: Classifier
    drafter: Drafter


class SupportWorkflow:
    """Builds and owns the compiled graph and its checkpointer connection."""

    def __init__(self, deps: WorkflowDeps) -> None:
        self.deps = deps
        self._fallback_classifier = FixtureClassifier()
        self._template_drafter = FixtureDrafter()
        deps.settings.checkpoint_db_path.parent.mkdir(parents=True, exist_ok=True)
        # SqliteSaver serialises access with its own lock, so one shared connection is safe.
        self._conn = sqlite3.connect(deps.settings.checkpoint_db_path, check_same_thread=False)
        self.checkpointer = SqliteSaver(self._conn)
        self.graph: CompiledStateGraph[Any, Any, Any, Any] = self._build().compile(checkpointer=self.checkpointer)

    def close(self) -> None:
        self._conn.close()

    @staticmethod
    def config(run_id: str) -> RunnableConfig:
        # thread_id == run_id: one checkpoint thread per run. Recursion limit bounds one invoke.
        return {"configurable": {"thread_id": run_id}, "recursion_limit": 60}

    # ------------------------------------------------------------------ graph wiring
    def _build(self) -> StateGraph[RunState]:
        g = StateGraph(RunState)
        nodes: dict[str, Callable[[RunState], NodeResult]] = {
            "ingest": self._ingest,
            "classify": self._classify,
            "assess": self._assess,
            "retrieve": self._retrieve,
            "plan": self._plan,
            "draft": self._draft,
            "validate": self._validate,
            "safe_fallback": self._safe_fallback,
            "request_review": self._request_review,
            "await_review": self._await_review,
            "apply_decision": self._apply_decision,
            "finalize": self._finalize,
        }
        for name, fn in nodes.items():
            g.add_node(name, self._instrument(name, fn))
        g.add_edge(START, "ingest")
        for a, b in [
            ("ingest", "classify"),
            ("classify", "assess"),
            ("assess", "retrieve"),
            ("retrieve", "plan"),
            ("plan", "draft"),
            ("draft", "validate"),
            ("safe_fallback", "validate"),
            ("request_review", "await_review"),
            ("await_review", "apply_decision"),
            ("finalize", END),
        ]:
            g.add_edge(a, b)
        g.add_conditional_edges("validate", self._after_validate, ["request_review", "draft", "safe_fallback"])
        g.add_conditional_edges("apply_decision", self._after_decision, ["validate", "finalize"])
        return g

    def _instrument(self, name: str, fn: Callable[[RunState], NodeResult]) -> GraphNode:
        """Wrap a node: enforce the step budget and record a timeline event."""

        def run(state: RunState) -> dict[str, Any]:
            run_id = state["run_id"]
            step = state.get("step_count", 0) + 1
            if step > self.deps.settings.max_graph_steps:
                raise WorkflowInvariantError(f"Step budget of {self.deps.settings.max_graph_steps} exceeded")
            started_at, t0 = utcnow(), time.perf_counter()
            try:
                update, detail = fn(state)
            except GraphInterrupt:
                # Pausing is expected, not a failure. The node re-runs from the top on resume.
                self.deps.repo.add_event(
                    run_id,
                    name,
                    "paused",
                    started_at,
                    _ms(t0),
                    {"waiting_for": "human decision", **(state.get("approval") or {})},
                )
                raise
            except Exception as exc:
                self.deps.repo.add_event(
                    run_id,
                    name,
                    "failed",
                    started_at,
                    _ms(t0),
                    {"error": type(exc).__name__, "message": str(exc)[:300]},
                )
                raise
            self.deps.repo.add_event(run_id, name, "completed", started_at, _ms(t0), detail)
            return {**update, "step_count": step}

        return run

    # ------------------------------------------------------------------ nodes
    def _ingest(self, state: RunState) -> NodeResult:
        repo, s = self.deps.repo, self.deps.settings
        ticket = repo.get_ticket(state["ticket_id"])
        if ticket is None:
            raise WorkflowInvariantError(f"Ticket {state['ticket_id']} not found")
        subject, subject_notes = normalize_text(ticket.subject, 300)
        body, body_notes = normalize_text(ticket.body, s.max_ticket_chars)
        customer = repo.customer_by_email(ticket.from_email)
        duplicate = find_possible_duplicate(ticket, repo.tickets_from(ticket.from_email))
        repo.update_run(state["run_id"], status="running")
        update = {
            "ticket": {
                "id": ticket.id,
                "subject": subject,
                "body": body,
                "from_email": ticket.from_email,
                "created_at": ticket.created_at.isoformat(),
            },
            "customer": customer.model_dump() if customer else None,
            "input_notes": subject_notes + body_notes,
            "possible_duplicate": {"ticket_id": duplicate[0], "similarity": duplicate[1]} if duplicate else None,
            "degraded": [],
            "llm_calls": 0,
            "est_cost_usd": 0.0,
            "llm_usage": [],
            "draft_attempts": 0,
        }
        detail = {
            "customer": customer.id if customer else None,
            "plan": customer.plan if customer else None,
            "notes": update["input_notes"],
            "possible_duplicate_of": duplicate[0] if duplicate else None,
        }
        return update, detail

    def _classify(self, state: RunState) -> NodeResult:
        text = f"{state['ticket']['subject']}\n{state['ticket']['body']}"
        prior = category_scores(text)
        view = _ticket_view(state)
        degraded = list(state.get("degraded", []))
        usage_update: dict[str, Any] = {}
        try:
            self._check_budget(state)
            result, usage = self.deps.classifier.classify(view)
            source = "model"
            usage_update = self._usage_update(state, usage)
        except ProviderError as exc:
            # Fail safe: keep triage going with the keyword prior but force manual handling.
            result, _ = self._fallback_classifier.classify(view)
            source = "keyword_prior_fallback"
            degraded.append({"step": "classify", "code": exc.code, "message": str(exc)[:200]})
        update = {
            "classification": result.model_dump(mode="json"),
            "classification_source": source,
            "prior_scores": prior,
            "degraded": degraded,
            **usage_update,
        }
        detail: dict[str, Any] = {
            "category": result.category.value,
            "source": source,
            "prior_scores": prior,
            "provider": self.deps.classifier.name,
        }
        if source != "model":
            detail["degraded"] = degraded[-1]
        return update, detail

    def _assess(self, state: RunState) -> NodeResult:
        category = state["classification"]["category"]
        customer = Customer.model_validate(state["customer"]) if state.get("customer") else None
        signals = extract_signals(state["ticket"]["subject"], state["ticket"]["body"], customer, category)
        priority = decide_priority(category, signals)
        risk = assess_risk(signals)
        update = {
            "signals": sorted_signals(signals),
            "priority": priority.model_dump(mode="json"),
            "risk": risk.model_dump(mode="json"),
        }
        detail = {"signals": update["signals"], "priority": priority.priority.value, "risk": risk.level.value}
        return update, detail

    def _retrieve(self, state: RunState) -> NodeResult:
        category = state["classification"]["category"]
        query = f"{state['ticket']['subject']} {state['ticket']['body']} {state['classification']['summary']}"
        result = self.deps.index.search(query, category)
        uncertainty = assess_uncertainty(
            category, state["prior_scores"], result.sufficient, result.top_substantive_score
        )
        update = {
            "retrieval": {
                "evidence": [e.model_dump() for e in result.evidence],
                "sufficient": result.sufficient,
                "top_score": result.top_substantive_score,
            },
            "uncertainty": uncertainty.model_dump(),
        }
        detail = {
            "sufficient": result.sufficient,
            "top_score": result.top_substantive_score,
            "sections": [e.section_id for e in result.evidence if e.kind == "substantive"],
            "uncertainty": uncertainty.level,
        }
        return update, detail

    def _plan(self, state: RunState) -> NodeResult:
        category = state["classification"]["category"]
        risk = RiskAssessment.model_validate(state["risk"])
        route, reasons = decide_route(category, state["signals"], risk, state["retrieval"]["sufficient"])
        if state.get("degraded"):
            route = Route.ESCALATE
            reasons = [
                f"Model step '{d['step']}' failed ({d['code']}); manual handling required" for d in state["degraded"]
            ] + reasons
        update = self._route_update(state, route, reasons)
        self.deps.repo.update_run(
            state["run_id"],
            category=category,
            priority=state["priority"]["priority"],
            risk_level=state["risk"]["level"],
            route=route.value,
            uncertainty=state["uncertainty"]["level"],
            required_role=update["required_role"],
        )
        detail = {
            "route": route.value,
            "reasons": reasons,
            "required_role": update["required_role"],
            "actions": [a["type"] for a in update["action_plan"]],
        }
        return update, detail

    def _draft(self, state: RunState) -> NodeResult:
        route = Route(state["route"])
        mode = DRAFT_MODE_BY_ROUTE[route]
        attempts = state.get("draft_attempts", 0) + 1
        previous = state.get("draft")
        prior_issues = (
            [i["message"] for i in previous["validation"]["issues"]]
            if previous and previous["author"].startswith("model")
            else []
        )
        request = self._draft_request(state, mode, prior_issues)
        try:
            self._check_budget(state)
            content, usage = self.deps.drafter.draft(request)
        except ProviderError as exc:
            # Fail safe: deterministic holding template + escalation to a lead.
            degraded = [*state.get("degraded", []), {"step": "draft", "code": exc.code, "message": str(exc)[:200]}]
            esc = self._route_update(
                state, Route.ESCALATE, [f"Model step 'draft' failed ({exc.code}); manual handling required"]
            )
            template_req = self._draft_request({**state, **esc}, DraftMode.HOLDING, [])
            content, _ = self._template_drafter.draft(template_req)
            self._sync_route(state["run_id"], esc)
            draft = _new_draft(previous, DraftMode.HOLDING, "system:safe-template", content.body)
            return (
                {**esc, "degraded": degraded, "draft": draft, "draft_attempts": attempts},
                {
                    "version": draft["version"],
                    "mode": DraftMode.HOLDING.value,
                    "author": draft["author"],
                    "degraded": degraded[-1],
                },
            )
        draft = _new_draft(previous, mode, f"model:{self.deps.drafter.name}", content.body)
        update = {"draft": draft, "draft_attempts": attempts, **self._usage_update(state, usage)}
        return update, {
            "version": draft["version"],
            "mode": mode.value,
            "attempt": attempts,
            "author": draft["author"],
            "chars": len(content.body),
        }

    def _validate(self, state: RunState) -> NodeResult:
        draft: dict[str, Any] = dict(state["draft"])
        # Only usable evidence may be cited: below-threshold matches are shown to reviewers
        # but cannot ground a customer-facing statement.
        evidence_ids = [e["section_id"] for e in state["retrieval"]["evidence"] if e["usable"]]
        validation = validate_draft(draft["body"], draft["mode"], evidence_ids)
        draft["validation"] = validation.model_dump()
        self.deps.repo.add_draft(
            state["run_id"], draft["version"], draft["mode"], draft["author"], draft["body"], draft["validation"]
        )
        self.deps.repo.update_run(state["run_id"], draft_version=draft["version"])
        detail = {
            "version": draft["version"],
            "ok": validation.ok,
            "issues": [i.code for i in validation.issues],
            "citations": validation.citations,
        }
        return {"draft": draft}, detail

    def _safe_fallback(self, state: RunState) -> NodeResult:
        """Model drafts kept failing validation: use the deterministic holding template and escalate."""
        esc = self._route_update(
            state, Route.ESCALATE, ["Model drafts failed validation after bounded retries; manual handling required"]
        )
        content, _ = self._template_drafter.draft(self._draft_request({**state, **esc}, DraftMode.HOLDING, []))
        self._sync_route(state["run_id"], esc)
        draft = _new_draft(state["draft"], DraftMode.HOLDING, "system:safe-template", content.body)
        return {**esc, "draft": draft}, {"version": draft["version"], "reason": "validation_retries_exhausted"}

    def _request_review(self, state: RunState) -> NodeResult:
        draft = state["draft"]
        approval: dict[str, Any] = {
            "approval_id": approval_id_for(state["run_id"], draft["version"]),
            "draft_version": draft["version"],
            "required_role": state["required_role"],
        }
        self.deps.repo.ensure_approval(
            approval["approval_id"], state["run_id"], draft["version"], approval["required_role"]
        )
        self.deps.repo.update_run(state["run_id"], status="awaiting_review", required_role=state["required_role"])
        return {"approval": approval}, {**approval, "validation_ok": draft["validation"]["ok"]}

    def _await_review(self, state: RunState) -> NodeResult:
        # Only interrupt() here: this node re-executes from the top on resume, so it must
        # have no side effects. The resume value is a decision the service already verified.
        decision = interrupt({"type": "human_review", **(state.get("approval") or {})})
        return {"decision": decision}, {"action": decision["action"], "reviewer_role": decision["reviewer_role"]}

    def _apply_decision(self, state: RunState) -> NodeResult:
        decision, draft, approval = state["decision"], state["draft"], state["approval"]
        if decision is None or approval is None:
            raise WorkflowInvariantError("No decision to apply")
        # Defence in depth: the service verified these, but the graph refuses regardless.
        if decision["expected_draft_version"] != draft["version"]:
            raise WorkflowInvariantError("Decision targets a stale draft version")
        if not role_satisfies(decision["reviewer_role"], approval["required_role"]):
            raise WorkflowInvariantError("Reviewer role does not satisfy the approval requirement")
        if decision["action"] == "approve" and not draft["validation"]["ok"]:
            raise WorkflowInvariantError("Cannot approve a draft that failed validation")
        self.deps.repo.update_run(state["run_id"], status="running")
        update: dict[str, Any] = {"approval": None}
        if decision["action"] == "edit":
            update["draft"] = _new_draft(
                draft, DraftMode(draft["mode"]), f"human:{decision['reviewer_name']}", decision["edited_body"]
            )
        return update, {
            "action": decision["action"],
            "reviewer": decision["reviewer_name"],
            "role": decision["reviewer_role"],
            "draft_version": draft["version"],
        }

    def _finalize(self, state: RunState) -> NodeResult:
        decision, draft = state["decision"], state["draft"]
        if decision is None:
            raise WorkflowInvariantError("Finalize reached without a decision")
        decided_by = f"{decision['reviewer_name']} ({decision['reviewer_role']})"
        if decision["action"] == "approve":
            actions = [a.value for a in executable_actions(state["action_plan"])]
            kind = OUTCOME_KIND_BY_MODE[DraftMode(draft["mode"])]
            message = strip_citations(draft["body"])
            status = "completed"
        else:
            actions, kind, message, status = [], "rejected", None, "rejected"
        created = self.deps.repo.record_outcome(
            run_id=state["run_id"],
            ticket_id=state["ticket_id"],
            kind=kind,
            draft_version=draft["version"] if kind != "rejected" else None,
            customer_message=message,
            actions=actions,
            decided_by=decided_by,
        )
        self.deps.repo.update_run(state["run_id"], status=status)
        outcome = {"kind": kind, "actions": actions, "simulated": True, "newly_recorded": created}
        return {"outcome": outcome}, outcome

    # ------------------------------------------------------------------ edges
    def _after_validate(self, state: RunState) -> Literal["request_review", "draft", "safe_fallback"]:
        draft = state["draft"]
        if draft["validation"]["ok"] or not draft["author"].startswith("model"):
            return "request_review"  # human/template drafts go to review; approval stays blocked if invalid
        if state.get("draft_attempts", 0) <= self.deps.settings.max_redraft_attempts:
            return "draft"
        return "safe_fallback"

    @staticmethod
    def _after_decision(state: RunState) -> Literal["validate", "finalize"]:
        decision = state.get("decision") or {}
        return "validate" if decision.get("action") == "edit" else "finalize"

    # ------------------------------------------------------------------ helpers
    def _check_budget(self, state: RunState) -> None:
        s = self.deps.settings
        if state.get("llm_calls", 0) >= s.max_llm_calls_per_run:
            raise BudgetExceeded(f"Per-run model call budget ({s.max_llm_calls_per_run}) exhausted")
        if state.get("est_cost_usd", 0.0) >= s.max_run_cost_usd:
            raise BudgetExceeded(f"Per-run estimated cost budget (${s.max_run_cost_usd:.2f}) exhausted")

    def _usage_update(self, state: RunState, usage: LLMUsage) -> dict[str, Any]:
        cost = state.get("est_cost_usd", 0.0) + (usage.estimated_cost_usd or 0.0)
        calls = state.get("llm_calls", 0) + 1
        self.deps.repo.update_run(
            state["run_id"],
            llm_calls=calls,
            est_cost_usd=round(cost, 6) if usage.estimated_cost_usd is not None else None,
        )
        return {"llm_calls": calls, "est_cost_usd": cost, "llm_usage": [*state.get("llm_usage", []), usage.to_dict()]}

    def _route_update(self, state: RunState, route: Route, reasons: list[str]) -> dict[str, Any]:
        plan = build_action_plan(
            route, state["classification"]["category"], state["signals"], bool(state.get("possible_duplicate"))
        )
        return {
            "route": route.value,
            "route_reasons": reasons,
            "required_role": required_role(route).value,
            "action_plan": [a.model_dump(mode="json") for a in plan],
        }

    def _sync_route(self, run_id: str, esc: dict[str, Any]) -> None:
        self.deps.repo.update_run(run_id, route=esc["route"], required_role=esc["required_role"])

    def _draft_request(
        self, state: RunState | dict[str, Any], mode: DraftMode, prior_issues: list[str]
    ) -> DraftRequest:
        plan = [ActionItem.model_validate(a) for a in state["action_plan"]]
        next_steps = [NEXT_STEP_TEXT[t] for t in executable_actions(plan) if t in NEXT_STEP_TEXT]
        questions = missing_information_questions(state["signals"]) if mode is DraftMode.CLARIFICATION else []
        classification = ClassificationResult.model_validate(state["classification"])
        return DraftRequest(
            ticket=_ticket_view(state),
            mode=mode,
            category=Category(classification.category).value,
            summary=classification.summary,
            evidence=[EvidenceItem.model_validate(e) for e in state["retrieval"]["evidence"] if e["usable"]],
            next_steps=next_steps,
            questions=questions,
            previous_issues=prior_issues,
        )


def _ms(t0: float) -> float:
    return round((time.perf_counter() - t0) * 1000, 2)


def _ticket_view(state: RunState | dict[str, Any]) -> TicketView:
    customer = state.get("customer")
    return TicketView(
        ticket_id=state["ticket"]["id"],
        subject=state["ticket"]["subject"],
        body=state["ticket"]["body"],
        customer_plan=customer["plan"] if customer else None,
        customer_first_name=customer["contact_name"].split()[0] if customer else None,
    )


def _new_draft(previous: dict[str, Any] | Any, mode: DraftMode, author: str, body: str) -> dict[str, Any]:
    version = (previous["version"] if previous else 0) + 1
    return {
        "version": version,
        "mode": mode.value,
        "author": author,
        "body": body,
        "validation": {"ok": False, "issues": [], "citations": []},
    }
