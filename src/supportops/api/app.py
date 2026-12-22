"""FastAPI application factory.

Error format for every non-2xx response::

    {"error": {"code": "stale_approval", "message": "...", "details": {...}}}

``/healthz`` is liveness (process up). ``/readyz`` checks real dependencies: database,
fixtures, policy index and provider configuration.
"""

from __future__ import annotations

import logging
from collections.abc import AsyncIterator, Callable
from contextlib import asynccontextmanager
from typing import Annotated, Any

from fastapi import FastAPI, Header, Path, Query, Request
from fastapi.exceptions import RequestValidationError
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse

from supportops.api.schemas import TICKET_ID_PATTERN, DecisionRequest, StartRunRequest
from supportops.config import Settings, get_settings
from supportops.services.workflow_service import DecisionInput, ServiceError, WorkflowService

log = logging.getLogger("supportops.api")

IdempotencyKey = Annotated[str | None, Header(alias="Idempotency-Key", max_length=200)]
TicketId = Annotated[str, Path(pattern=TICKET_ID_PATTERN)]


def _error(status: int, code: str, message: str, details: Any = None) -> JSONResponse:
    return JSONResponse(
        status_code=status, content={"error": {"code": code, "message": message, "details": details or {}}}
    )


def create_app(
    settings: Settings | None = None,
    service_factory: Callable[[Settings], WorkflowService] | None = None,
) -> FastAPI:
    settings = settings or get_settings()

    @asynccontextmanager
    async def lifespan(app: FastAPI) -> AsyncIterator[None]:
        from supportops.services.container import build_service

        service = (service_factory or build_service)(settings)
        recovered = service.recover_incomplete_runs()
        if recovered:
            log.info("recovered %d interrupted run(s)", len(recovered))
        app.state.service = service
        try:
            yield
        finally:
            service.shutdown()

    app = FastAPI(title="SupportOps API", version="0.1.0", lifespan=lifespan)
    app.add_middleware(
        CORSMiddleware,
        allow_origins=settings.cors_origins,
        allow_methods=["GET", "POST"],
        allow_headers=["Content-Type", "Idempotency-Key"],
    )

    @app.exception_handler(ServiceError)
    async def service_error(_: Request, exc: ServiceError) -> JSONResponse:
        return _error(exc.status, exc.code, exc.message, exc.details)

    @app.exception_handler(RequestValidationError)
    async def validation_error(_: Request, exc: RequestValidationError) -> JSONResponse:
        details = [{"loc": list(e["loc"]), "msg": e["msg"]} for e in exc.errors()]
        return _error(422, "invalid_request", "Request failed validation", {"errors": details})

    def svc(request: Request) -> WorkflowService:
        service: WorkflowService = request.app.state.service
        return service

    # ---------------------------------------------------------------- probes
    @app.get("/healthz", tags=["ops"])
    def healthz() -> dict[str, str]:
        return {"status": "ok"}

    @app.get("/readyz", tags=["ops"])
    def readyz(request: Request) -> JSONResponse:
        service = svc(request)
        checks: dict[str, bool] = {}
        try:
            checks["database"] = service.repo.ping()
        except Exception:  # readiness must report, not raise
            checks["database"] = False
        checks["fixtures"] = bool(service.fixtures.tickets) and bool(service.fixtures.policies)
        checks["policy_index"] = len(service.index.section_ids) > 0
        checks["provider"] = service.workflow.deps.classifier is not None
        ready = all(checks.values())
        body = {"status": "ready" if ready else "not_ready", "checks": checks, "provider": settings.provider.value}
        return JSONResponse(status_code=200 if ready else 503, content=body)

    # ---------------------------------------------------------------- config
    @app.get("/api/config", tags=["meta"])
    def config(request: Request) -> dict[str, Any]:
        service = svc(request)
        live = settings.provider.value != "fixture"
        return {
            "provider": settings.provider.value,
            "mode_label": "LIVE model (Claude)" if live else "FIXTURE mode — simulated model outputs, no network calls",
            "model": settings.llm_model if live else "fixture-rules-v1",
            "limits": {
                "max_llm_calls_per_run": settings.max_llm_calls_per_run,
                "max_run_cost_usd": settings.max_run_cost_usd,
                "max_redraft_attempts": settings.max_redraft_attempts,
                "llm_timeout_seconds": settings.llm_timeout_seconds,
                "max_ticket_chars": settings.max_ticket_chars,
            },
            "dataset": {
                "version": service.fixtures.manifest.get("dataset_version"),
                "sha256": service.fixtures.manifest.get("dataset_sha256"),
                "notice": service.fixtures.manifest.get("notice"),
            },
            "simulated_roles": True,
            "dev_approval_secret": settings.uses_dev_secret,
        }

    # ---------------------------------------------------------------- tickets
    @app.get("/api/tickets", tags=["tickets"])
    def list_tickets(
        request: Request,
        status: Annotated[str | None, Query(max_length=30)] = None,
        priority: Annotated[str | None, Query(pattern=r"^P[1-4]$")] = None,
        category: Annotated[str | None, Query(max_length=20)] = None,
        q: Annotated[str | None, Query(max_length=100)] = None,
    ) -> dict[str, Any]:
        service = svc(request)
        latest = service.repo.latest_runs_by_ticket()
        customers = {c.email.lower(): c for c in service.fixtures.customers}
        items = []
        for ticket in service.repo.list_tickets():
            run = latest.get(ticket.id)
            customer = customers.get(ticket.from_email.lower())
            item = {
                "id": ticket.id,
                "subject": ticket.subject,
                "preview": ticket.body[:140],
                "from_email": ticket.from_email,
                "company": customer.company if customer else None,
                "plan": customer.plan if customer else None,
                "channel": ticket.channel,
                "created_at": ticket.created_at.isoformat(),
                "status": run["status"] if run else "new",
                "run_id": run["id"] if run else None,
                "category": run["category"] if run else None,
                "priority": run["priority"] if run else None,
                "risk_level": run["risk_level"] if run else None,
                "route": run["route"] if run else None,
                "uncertainty": run["uncertainty"] if run else None,
            }
            items.append(item)
        if status:
            items = [i for i in items if i["status"] == status]
        if priority:
            items = [i for i in items if i["priority"] == priority]
        if category:
            items = [i for i in items if i["category"] == category]
        if q:
            needle = q.lower()
            items = [
                i for i in items if needle in f"{i['id']} {i['subject']} {i['preview']} {i['company'] or ''}".lower()
            ]
        return {"items": items, "total": len(items)}

    @app.get("/api/tickets/{ticket_id}", tags=["tickets"])
    def get_ticket(request: Request, ticket_id: TicketId) -> dict[str, Any]:
        service = svc(request)
        ticket = service.repo.get_ticket(ticket_id)
        if ticket is None:
            raise ServiceError(404, "ticket_not_found", f"Ticket {ticket_id} does not exist")
        customer = service.repo.customer_by_email(ticket.from_email)
        return {
            "ticket": ticket.model_dump(mode="json"),
            "customer": customer.model_dump() if customer else None,
            "runs": service.repo.runs_for_ticket(ticket_id),
        }

    # ---------------------------------------------------------------- runs
    @app.post("/api/runs", tags=["runs"], status_code=202)
    def start_run(request: Request, body: StartRunRequest, idempotency_key: IdempotencyKey = None) -> JSONResponse:
        run, created = svc(request).start_run(body.ticket_id, idempotency_key)
        return JSONResponse(status_code=202 if created else 200, content={"run": run, "created": created})

    @app.get("/api/runs/{run_id}", tags=["runs"])
    def get_run(request: Request, run_id: str) -> dict[str, Any]:
        return svc(request).run_view(run_id)

    @app.get("/api/runs/{run_id}/events", tags=["runs"])
    def get_events(request: Request, run_id: str, after: Annotated[int, Query(ge=0)] = 0) -> dict[str, Any]:
        return {"events": svc(request).events(run_id, after)}

    @app.post("/api/runs/{run_id}/decisions", tags=["runs"])
    def decide(
        request: Request, run_id: str, body: DecisionRequest, idempotency_key: IdempotencyKey = None
    ) -> JSONResponse:
        view, applied = svc(request).decide(
            run_id,
            DecisionInput(**body.model_dump()),
            idempotency_key or "",
        )
        return JSONResponse(status_code=200, content={"applied": applied, **view})

    # ---------------------------------------------------------------- reference data
    @app.get("/api/policies", tags=["reference"])
    def policies(request: Request) -> dict[str, Any]:
        return {"policies": [p.model_dump() for p in svc(request).fixtures.policies]}

    @app.get("/api/outbox", tags=["reference"])
    def outbox(request: Request) -> dict[str, Any]:
        return {"items": svc(request).repo.outbox(), "simulated": True}

    return app
