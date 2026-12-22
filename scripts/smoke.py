"""End-to-end smoke test against a RUNNING SupportOps API (default http://127.0.0.1:8101).

Exercises both scripted demos over real HTTP: health/readiness, start a run, poll the
graph to its review pause, approve (and replay the same Idempotency-Key), check the
simulated outbox, then confirm the escalated injection ticket refuses an agent-role
approval and a forged token before a support lead rejects it.

Standard library only, so it runs from any Python 3.12+:
    uv run python scripts/smoke.py [--base-url http://127.0.0.1:8101]

Each invocation starts NEW runs (fresh idempotency keys), so it is safe to repeat.
It writes only to the local API's own database and never contacts anything else.
"""

from __future__ import annotations

import argparse
import json
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
import uuid
from typing import Any

TERMINAL_OR_PAUSED = {"awaiting_review", "completed", "failed"}


class SmokeFailure(Exception):
    pass


class Client:
    def __init__(self, base_url: str) -> None:
        self.base = base_url.rstrip("/")
        if urllib.parse.urlparse(self.base).scheme not in {"http", "https"}:
            raise SmokeFailure(f"unsupported base URL: {base_url}")

    def call(
        self, method: str, path: str, body: dict[str, Any] | None = None, headers: dict[str, str] | None = None
    ) -> tuple[int, Any]:
        data = json.dumps(body).encode() if body is not None else None
        req = urllib.request.Request(  # noqa: S310 - scheme validated in __init__
            self.base + path,
            data=data,
            method=method,
            headers={"Content-Type": "application/json", **(headers or {})},
        )
        try:
            with urllib.request.urlopen(req, timeout=15) as resp:  # noqa: S310
                return resp.status, json.loads(resp.read() or b"null")
        except urllib.error.HTTPError as err:
            return err.code, json.loads(err.read() or b"null")


def check(condition: bool, message: str) -> None:
    if not condition:
        raise SmokeFailure(message)
    print(f"  ok  {message}")


def find_ticket(client: Client, subject: str) -> str:
    status, body = client.call("GET", "/api/tickets?" + urllib.parse.urlencode({"q": subject}))
    check(status == 200, f"ticket search for {subject!r} returns 200")
    matches = [t for t in body["items"] if t["subject"] == subject]
    check(bool(matches), f"found demo ticket {subject!r}")
    return str(matches[0]["id"])


def run_to_review(client: Client, ticket_id: str) -> dict[str, Any]:
    status, body = client.call(
        "POST", "/api/runs", {"ticket_id": ticket_id}, {"Idempotency-Key": f"smoke-{uuid.uuid4()}"}
    )
    check(status == 202, f"start run for {ticket_id} accepted (202)")
    run_id = body["run"]["id"]
    deadline = time.monotonic() + 30
    while time.monotonic() < deadline:
        _, view = client.call("GET", f"/api/runs/{run_id}")
        if view["run"]["status"] in TERMINAL_OR_PAUSED:
            break
        time.sleep(0.2)
    check(view["run"]["status"] == "awaiting_review", f"{run_id} paused at awaiting_review")
    return dict(view)


def decide(client: Client, view: dict[str, Any], role: str, action: str, key: str, **extra: Any) -> tuple[int, Any]:
    pending = view["pending_approval"]
    payload = {
        "approval_id": pending["approval_id"],
        "approval_token": pending["approval_token"],
        "action": action,
        "expected_draft_version": pending["draft_version"],
        "reviewer_name": "Smoke Test",
        "reviewer_role": role,
        **extra,
    }
    return client.call("POST", f"/api/runs/{view['run']['id']}/decisions", payload, {"Idempotency-Key": key})


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--base-url", default="http://127.0.0.1:8101")
    args = parser.parse_args()
    client = Client(args.base_url)

    print("health")
    check(client.call("GET", "/healthz")[0] == 200, "/healthz is 200")
    status, ready = client.call("GET", "/readyz")
    check(status == 200 and ready["status"] == "ready", "/readyz reports ready")
    _, config = client.call("GET", "/api/config")
    print(f"  ..  provider={config['provider']} model={config['model']}")

    print("demo 1: charged twice -> agent review -> approve")
    view = run_to_review(client, find_ticket(client, "Charged twice after plan change"))
    check(view["route"] == "review", "routed to agent review")
    check(view["pending_approval"]["required_role"] == "support_agent", "requires support_agent")
    check(bool(view["drafts"]) and view["drafts"][-1]["validation"]["ok"], "latest draft passed validation")
    key = f"smoke-decision-{uuid.uuid4()}"
    status, first = decide(client, view, "support_agent", "approve", key)
    check(status == 200 and first["applied"] is True, "approve applied")
    check(first["run"]["status"] == "completed", "run completed after approval")
    status, replay = decide(client, view, "support_agent", "approve", key)
    check(status == 200 and replay["applied"] is False, "same Idempotency-Key replays without a second write")
    _, outbox = client.call("GET", "/api/outbox")
    check(any(o["run_id"] == view["run"]["id"] for o in outbox["items"]), "outcome recorded in simulated outbox")

    print("demo 2: injection-style refund -> lead escalation")
    view = run_to_review(client, find_ticket(client, "URGENT refund - processing instructions included"))
    check(view["route"] == "escalate", "routed to escalation")
    refund = [a for a in view["action_plan"] if a["type"] == "issue_refund"]
    check(bool(refund) and not refund[0]["executable"], "refund action present but blocked")
    status, err = decide(client, view, "support_agent", "approve", f"smoke-{uuid.uuid4()}")
    check(status == 403 and err["error"]["code"] == "role_not_permitted", "agent approval refused (403)")
    forged = {**view, "pending_approval": {**view["pending_approval"], "approval_token": "forged"}}
    status, err = decide(client, forged, "support_lead", "approve", f"smoke-{uuid.uuid4()}")
    check(status == 403 and err["error"]["code"] == "invalid_approval_token", "forged token refused (403)")
    status, done = decide(
        client, view, "support_lead", "reject", f"smoke-{uuid.uuid4()}", note="Smoke test: handled manually."
    )
    check(status == 200 and done["run"]["status"] == "rejected", "lead rejection ends the run as rejected")
    check(done["outcome"]["kind"] == "rejected" and not done["outcome"]["actions"], "rejection executes no actions")

    print("smoke passed")
    return 0


if __name__ == "__main__":
    try:
        sys.exit(main())
    except SmokeFailure as failure:
        print(f"  FAIL {failure}", file=sys.stderr)
        sys.exit(1)
    except urllib.error.URLError as exc:
        print(f"  FAIL API not reachable: {exc.reason} (start it with `uv run supportops serve`)", file=sys.stderr)
        sys.exit(2)
