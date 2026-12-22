"""Shared fixtures. Every test gets an isolated runtime directory; the committed
fixture dataset under data/fixtures is read-only input."""

from __future__ import annotations

import json
from collections.abc import Callable, Iterator
from pathlib import Path
from typing import Any

import pytest

from supportops.adapters.fixture_data import FixtureData, load_fixtures
from supportops.config import PROJECT_ROOT, Settings
from supportops.domain.models import ReviewerRole
from supportops.services.container import build_service
from supportops.services.workflow_service import DecisionInput, WorkflowService

FIXTURES_DIR = PROJECT_ROOT / "data" / "fixtures"


@pytest.fixture(scope="session")
def fixtures() -> FixtureData:
    return load_fixtures(FIXTURES_DIR)


@pytest.fixture
def settings(tmp_path: Path) -> Settings:
    return Settings(runtime_dir=tmp_path / "runtime", fixtures_dir=FIXTURES_DIR, _env_file=None)  # type: ignore[call-arg]


@pytest.fixture
def service(settings: Settings) -> Iterator[WorkflowService]:
    svc = build_service(settings)
    yield svc
    svc.shutdown()


@pytest.fixture(scope="session")
def ticket_for(fixtures: FixtureData) -> Callable[[str, int], str]:
    """Look up a ticket id by scenario key prefix (e.g. "D01") and variant index."""

    def find(scenario_prefix: str, variant: int = 0) -> str:
        for tid, label in fixtures.labels.items():
            if label["scenario"].startswith(scenario_prefix) and label["variant"] == variant:
                return tid
        raise KeyError(scenario_prefix)

    return find


def decision(
    view: dict[str, Any],
    action: str,
    role: ReviewerRole = ReviewerRole.SUPPORT_AGENT,
    *,
    edited_body: str | None = None,
    note: str | None = None,
    name: str = "Test Reviewer",
) -> DecisionInput:
    pending = view["pending_approval"]
    assert pending is not None, "run is not awaiting review"
    return DecisionInput(
        approval_id=pending["approval_id"],
        approval_token=pending["approval_token"],
        action=action,
        expected_draft_version=pending["draft_version"],
        reviewer_name=name,
        reviewer_role=role,
        edited_body=edited_body,
        note=note or ("Not appropriate" if action == "reject" else None),
    )


def read_labels() -> dict[str, dict[str, Any]]:
    return {
        row["ticket_id"]: row
        for row in (json.loads(line) for line in (FIXTURES_DIR / "labels.jsonl").read_text().splitlines() if line)
    }
