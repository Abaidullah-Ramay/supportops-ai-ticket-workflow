"""HTTP API contract tests via FastAPI's TestClient (lifespan runs the real container)."""

from __future__ import annotations

import time
from collections.abc import Callable, Iterator
from typing import Any

import pytest
from fastapi.testclient import TestClient

from supportops.api.app import create_app
from supportops.config import Settings


@pytest.fixture
def client(settings: Settings) -> Iterator[TestClient]:
    with TestClient(create_app(settings)) as c:
        yield c


def wait_for_review(client: TestClient, run_id: str, timeout: float = 10.0) -> dict[str, Any]:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        view: dict[str, Any] = client.get(f"/api/runs/{run_id}").json()
        if view["run"]["status"] not in ("queued", "running"):
            return view
        time.sleep(0.05)
    raise AssertionError("run did not reach review")


def test_probes_and_config(client: TestClient) -> None:
    assert client.get("/healthz").json() == {"status": "ok"}
    ready = client.get("/readyz")
    assert ready.status_code == 200 and ready.json()["checks"]["database"] is True
    config = client.get("/api/config").json()
    assert config["provider"] == "fixture" and "FIXTURE" in config["mode_label"]
    assert config["simulated_roles"] is True


def test_ticket_listing_and_filters(client: TestClient) -> None:
    listing = client.get("/api/tickets").json()
    assert listing["total"] == 60 and all(i["status"] == "new" for i in listing["items"])
    assert client.get("/api/tickets", params={"q": "charged twice"}).json()["total"] >= 1
    assert client.get("/api/tickets", params={"priority": "P9"}).status_code == 422


def test_full_run_lifecycle_over_http(client: TestClient, ticket_for: Callable[[str, int], str]) -> None:
    ticket_id = ticket_for("D01", 0)
    started = client.post("/api/runs", json={"ticket_id": ticket_id}, headers={"Idempotency-Key": "http-start"})
    assert started.status_code == 202
    run_id = started.json()["run"]["id"]
    repeat = client.post("/api/runs", json={"ticket_id": ticket_id}, headers={"Idempotency-Key": "http-start"})
    assert repeat.status_code == 200 and repeat.json()["run"]["id"] == run_id

    view = wait_for_review(client, run_id)
    assert view["run"]["status"] == "awaiting_review"
    events = client.get(f"/api/runs/{run_id}/events").json()["events"]
    assert events[0]["node"] == "ingest" and events[-1]["status"] == "paused"
    assert client.get(f"/api/runs/{run_id}/events", params={"after": events[-2]["id"]}).json()["events"] == events[-1:]

    pending = view["pending_approval"]
    body = {
        "approval_id": pending["approval_id"],
        "approval_token": pending["approval_token"],
        "action": "approve",
        "expected_draft_version": pending["draft_version"],
        "reviewer_name": "Ana",
        "reviewer_role": "support_agent",
    }
    missing_key = client.post(f"/api/runs/{run_id}/decisions", json=body)
    assert missing_key.status_code == 400 and missing_key.json()["error"]["code"] == "idempotency_key_required"
    approved = client.post(f"/api/runs/{run_id}/decisions", json=body, headers={"Idempotency-Key": "d1"})
    assert approved.status_code == 200 and approved.json()["applied"] is True
    assert approved.json()["outcome"]["kind"] == "reply_sent"
    retry = client.post(f"/api/runs/{run_id}/decisions", json=body, headers={"Idempotency-Key": "d1"})
    assert retry.status_code == 200 and retry.json()["applied"] is False
    conflict = client.post(f"/api/runs/{run_id}/decisions", json=body, headers={"Idempotency-Key": "d2"})
    assert conflict.status_code == 409 and conflict.json()["error"]["code"] == "not_awaiting_review"

    outbox = client.get("/api/outbox").json()
    assert outbox["simulated"] is True and len(outbox["items"]) == 1
    listing = client.get("/api/tickets", params={"status": "completed"}).json()
    assert [i["id"] for i in listing["items"]] == [ticket_id]


def test_error_format_for_bad_inputs(client: TestClient) -> None:
    unknown_run = client.get("/api/runs/not-a-run")
    assert unknown_run.status_code == 404 and unknown_run.json()["error"]["code"] == "run_not_found"
    assert client.get("/api/runs/run_" + "0" * 32).status_code == 404
    bad_ticket = client.post("/api/runs", json={"ticket_id": "../etc/passwd"})
    assert bad_ticket.status_code == 422 and bad_ticket.json()["error"]["code"] == "invalid_request"
    missing = client.post("/api/runs", json={"ticket_id": "TCK-9999"})
    assert missing.status_code == 404 and missing.json()["error"]["code"] == "ticket_not_found"
    extra = client.post("/api/runs", json={"ticket_id": "TCK-1001", "auto_approve": True})
    assert extra.status_code == 422
    assert client.get("/api/tickets/TCK-9999").status_code == 404
