"""Use cases behind the API: start runs, verify and apply review decisions, read
run views, and recover interrupted runs after a restart.

Concurrency model:
* The pre-review part of a run (which may call a model) executes on a small bounded
  thread pool, so POST /runs returns immediately and the UI polls events.
* Decisions are applied synchronously under a per-run lock; the nodes after review
  are deterministic and fast. The approval row is claimed with a compare-and-set
  before the graph is resumed, so two concurrent decisions cannot both win.
"""

from __future__ import annotations

import logging
import re
import sqlite3
import threading
import uuid
from concurrent.futures import Future, ThreadPoolExecutor
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any

from langgraph.types import Command

from supportops.adapters.fixture_data import FixtureData
from supportops.adapters.retrieval import PolicyIndex
from supportops.adapters.storage import Repository
from supportops.config import Settings
from supportops.domain.models import ReviewerRole
from supportops.domain.triage import role_satisfies
from supportops.orchestration.approvals import ApprovalSigner
from supportops.orchestration.graph import SupportWorkflow

log = logging.getLogger("supportops.service")

RUN_ID = re.compile(r"^run_[0-9a-f]{32}$")
MAX_EDIT_CHARS = 4000


class ServiceError(Exception):
    """Error with a stable machine code and an HTTP status for the API layer."""

    def __init__(self, status: int, code: str, message: str, details: dict[str, Any] | None = None) -> None:
        super().__init__(message)
        self.status, self.code, self.message, self.details = status, code, message, details or {}


@dataclass(frozen=True)
class DecisionInput:
    approval_id: str
    approval_token: str
    action: str  # approve | edit | reject
    expected_draft_version: int
    reviewer_name: str
    reviewer_role: ReviewerRole
    edited_body: str | None = None
    note: str | None = None


class WorkflowService:
    def __init__(
        self,
        settings: Settings,
        repo: Repository,
        workflow: SupportWorkflow,
        index: PolicyIndex,
        fixtures: FixtureData,
        signer: ApprovalSigner,
    ) -> None:
        self.settings, self.repo, self.workflow, self.index, self.fixtures, self.signer = (
            settings,
            repo,
            workflow,
            index,
            fixtures,
            signer,
        )
        self._executor = ThreadPoolExecutor(max_workers=settings.worker_threads, thread_name_prefix="run")
        self._locks: dict[str, threading.Lock] = {}
        self._locks_guard = threading.Lock()
        self._create_guard = threading.Lock()

    def shutdown(self) -> None:
        self._executor.shutdown(wait=True, cancel_futures=False)
        self.workflow.close()

    def _lock(self, run_id: str) -> threading.Lock:
        with self._locks_guard:
            return self._locks.setdefault(run_id, threading.Lock())

    # ------------------------------------------------------------------ runs
    def start_run(self, ticket_id: str, idempotency_key: str | None) -> tuple[dict[str, Any], bool]:
        """Create and schedule a run. Returns (run, created). A repeated idempotency key
        returns the original run instead of starting a second one."""
        if self.repo.get_ticket(ticket_id) is None:
            raise ServiceError(404, "ticket_not_found", f"Ticket {ticket_id} does not exist")
        with self._create_guard:
            if idempotency_key and (existing := self.repo.run_by_idempotency_key(idempotency_key)):
                if existing["ticket_id"] != ticket_id:
                    raise ServiceError(
                        409, "idempotency_key_reused", "Idempotency key was already used for another ticket"
                    )
                return existing, False
            run_id = f"run_{uuid.uuid4().hex}"
            self.repo.create_run(run_id, ticket_id, self.settings.provider.value, uuid.uuid4().hex, idempotency_key)
        self.submit(run_id, fresh=True)
        run = self.repo.get_run(run_id)
        assert run is not None
        return run, True

    def run_sync(self, ticket_id: str) -> str:
        """Create a run and execute it in the calling thread up to the review pause.

        Used by the evaluation harness and tests where background scheduling would only
        add polling. Same graph, same persistence as the API path.
        """
        if self.repo.get_ticket(ticket_id) is None:
            raise ServiceError(404, "ticket_not_found", f"Ticket {ticket_id} does not exist")
        run_id = f"run_{uuid.uuid4().hex}"
        self.repo.create_run(run_id, ticket_id, self.settings.provider.value, uuid.uuid4().hex, None)
        self._execute(run_id, True)
        return run_id

    def submit(self, run_id: str, *, fresh: bool) -> Future[None]:
        return self._executor.submit(self._execute, run_id, fresh)

    def _execute(self, run_id: str, fresh: bool) -> None:
        run = self.repo.get_run(run_id)
        if run is None:
            return
        config = self.workflow.config(run_id)
        try:
            with self._lock(run_id):
                if fresh:
                    initial = {
                        "run_id": run_id,
                        "ticket_id": run["ticket_id"],
                        "trace_id": run["trace_id"],
                        "provider": run["provider"],
                        "step_count": 0,
                    }
                    self.workflow.graph.invoke(initial, config)
                else:
                    # Resume from the last checkpoint (None input = continue pending nodes).
                    self.workflow.graph.invoke(None, config)
        except Exception as exc:  # the run must end in a visible state, never hang in "running"
            log.exception("run %s failed", run_id)
            self.repo.update_run(
                run_id, status="failed", error_code="internal_error", error_message=f"{type(exc).__name__}: {exc}"[:500]
            )

    def recover_incomplete_runs(self) -> list[str]:
        """After a restart, continue runs that were queued or mid-execution.

        Runs paused for review need nothing: their checkpoint waits for a decision.
        """
        recovered: list[str] = []
        for run in self.repo.runs_with_status("queued", "running"):
            state = self.workflow.graph.get_state(self.workflow.config(run["id"]))
            fresh = not state.values
            self.repo.add_event(
                run["id"],
                "recovery",
                "completed",
                datetime.now(UTC).isoformat(),
                0.0,
                {"resumed_from_checkpoint": not fresh},
            )
            self.submit(run["id"], fresh=fresh)
            recovered.append(run["id"])
        return recovered

    # ------------------------------------------------------------------ decisions
    def decide(self, run_id: str, decision: DecisionInput, idempotency_key: str) -> tuple[dict[str, Any], bool]:
        """Verify and apply a review decision. Returns (run view, applied_now)."""
        self._require_run_id(run_id)
        if not idempotency_key or len(idempotency_key) > 200:
            raise ServiceError(400, "idempotency_key_required", "Idempotency-Key header (1-200 chars) is required")
        if prior := self.repo.decision_by_key(idempotency_key):
            if prior["run_id"] != run_id:
                raise ServiceError(409, "idempotency_key_reused", "Idempotency key was already used for another run")
            return self.run_view(run_id), False  # retry of an already-applied decision

        with self._lock(run_id):
            run = self.repo.get_run(run_id)
            if run is None:
                raise ServiceError(404, "run_not_found", "Run not found")
            if run["status"] != "awaiting_review":
                raise ServiceError(409, "not_awaiting_review", f"Run is '{run['status']}', not awaiting review")
            approval = self.repo.get_approval(decision.approval_id)
            if approval is None or approval["run_id"] != run_id:
                raise ServiceError(404, "approval_not_found", "Approval not found for this run")
            if (
                approval["status"] != "pending"
                or approval["draft_version"] != run["draft_version"]
                or decision.expected_draft_version != approval["draft_version"]
            ):
                raise ServiceError(
                    409,
                    "stale_approval",
                    "This approval is no longer current; reload the run",
                    {"current_draft_version": run["draft_version"]},
                )
            if not self.signer.verify(
                decision.approval_token, approval["id"], run_id, approval["draft_version"], approval["required_role"]
            ):
                raise ServiceError(
                    403, "invalid_approval_token", "Approval token does not match this run, draft version and role"
                )
            if not role_satisfies(decision.reviewer_role, approval["required_role"]):
                raise ServiceError(
                    403, "role_not_permitted", f"This decision requires role '{approval['required_role']}'"
                )
            self._validate_action(run_id, decision, approval["draft_version"])

            try:
                claimed = self.repo.record_decision(
                    run_id=run_id,
                    approval_id=approval["id"],
                    idempotency_key=idempotency_key,
                    action=decision.action,
                    reviewer_name=decision.reviewer_name,
                    reviewer_role=decision.reviewer_role.value,
                    draft_version=approval["draft_version"],
                    note=decision.note,
                )
            except sqlite3.IntegrityError:  # same key raced in from a concurrent retry
                return self.run_view(run_id), False
            if not claimed:
                raise ServiceError(409, "stale_approval", "Approval was already decided")

            resume = {
                "action": decision.action,
                "reviewer_name": decision.reviewer_name,
                "reviewer_role": decision.reviewer_role.value,
                "expected_draft_version": decision.expected_draft_version,
                "edited_body": decision.edited_body,
                "note": decision.note,
                "decided_at": datetime.now(UTC).isoformat(),
            }
            try:
                self.workflow.graph.invoke(Command(resume=resume), self.workflow.config(run_id))
            except Exception as exc:
                log.exception("resume of %s failed", run_id)
                self.repo.update_run(
                    run_id,
                    status="failed",
                    error_code="internal_error",
                    error_message=f"{type(exc).__name__}: {exc}"[:500],
                )
                raise ServiceError(500, "resume_failed", "Applying the decision failed; see run events") from exc
        return self.run_view(run_id), True

    def _validate_action(self, run_id: str, decision: DecisionInput, version: int) -> None:
        if decision.action not in {"approve", "edit", "reject"}:
            raise ServiceError(422, "invalid_action", "Action must be approve, edit or reject")
        if not decision.reviewer_name.strip():
            raise ServiceError(422, "reviewer_required", "Reviewer name is required")
        if decision.action == "edit":
            body = (decision.edited_body or "").strip()
            if not body:
                raise ServiceError(422, "edit_body_required", "An edit needs the revised draft text")
            if len(body) > MAX_EDIT_CHARS:
                raise ServiceError(422, "edit_too_long", f"Edited draft exceeds {MAX_EDIT_CHARS} characters")
            limit = self.settings.max_review_edits
            if sum(d["action"] == "edit" for d in self.repo.decisions(run_id)) >= limit:
                raise ServiceError(
                    422,
                    "edit_limit_reached",
                    f"This run already has {limit} edits; approve or reject the latest version, or replay the ticket",
                )
        if decision.action == "approve":
            current = next((d for d in self.repo.drafts(run_id) if d["version"] == version), None)
            if current is None or not current["validation"]["ok"]:
                raise ServiceError(422, "draft_not_valid", "This draft failed validation; edit or reject it instead")
        if decision.action == "reject" and not (decision.note or "").strip():
            raise ServiceError(422, "reason_required", "A rejection needs a short reason")

    # ------------------------------------------------------------------ reads
    def _require_run_id(self, run_id: str) -> None:
        if not RUN_ID.match(run_id):
            raise ServiceError(404, "run_not_found", "Run not found")

    def run_view(self, run_id: str) -> dict[str, Any]:
        """Everything the UI needs about one run, assembled from the app DB plus the
        checkpointed state values (read-only; the UI never touches graph internals)."""
        self._require_run_id(run_id)
        run = self.repo.get_run(run_id)
        if run is None:
            raise ServiceError(404, "run_not_found", "Run not found")
        values: dict[str, Any] = self.workflow.graph.get_state(self.workflow.config(run_id)).values or {}
        approval = self.repo.pending_approval(run_id) if run["status"] == "awaiting_review" else None
        pending = None
        if approval:
            pending = {
                "approval_id": approval["id"],
                "draft_version": approval["draft_version"],
                "required_role": approval["required_role"],
                "approval_token": self.signer.sign(
                    approval["id"], run_id, approval["draft_version"], approval["required_role"]
                ),
            }
        return {
            "run": run,
            "ticket_id": run["ticket_id"],
            "classification": values.get("classification"),
            "classification_source": values.get("classification_source"),
            "prior_scores": values.get("prior_scores"),
            "signals": values.get("signals", []),
            "priority": values.get("priority"),
            "risk": values.get("risk"),
            "uncertainty": values.get("uncertainty"),
            "possible_duplicate": values.get("possible_duplicate"),
            "retrieval": values.get("retrieval"),
            "route": values.get("route"),
            "route_reasons": values.get("route_reasons", []),
            "action_plan": values.get("action_plan", []),
            "degraded": values.get("degraded", []),
            "input_notes": values.get("input_notes", []),
            "llm_usage": values.get("llm_usage", []),
            "drafts": self.repo.drafts(run_id),
            "decisions": self.repo.decisions(run_id),
            "pending_approval": pending,
            "outcome": self.repo.outcome(run_id),
        }

    def events(self, run_id: str, after_id: int = 0) -> list[dict[str, Any]]:
        self._require_run_id(run_id)
        if self.repo.get_run(run_id) is None:
            raise ServiceError(404, "run_not_found", "Run not found")
        return self.repo.events(run_id, after_id)
