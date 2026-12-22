"""Loads the generated fixture files into validated domain objects.

Only fixed file names inside the configured fixtures directory are read, so no
request input can influence which path is opened.
"""

from __future__ import annotations

import json
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from supportops.domain.models import Customer, PolicyDoc, Ticket


class FixtureDataError(RuntimeError):
    """Fixture files are missing or malformed; run the seed command."""


@dataclass(frozen=True)
class FixtureData:
    customers: list[Customer]
    policies: list[PolicyDoc]
    tickets: list[Ticket]
    labels: dict[str, dict[str, Any]]
    manifest: dict[str, Any]


def _read_json(path: Path) -> Any:
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except FileNotFoundError as exc:
        raise FixtureDataError(f"Missing fixture file {path.name}; run `uv run supportops generate-data`") from exc
    except json.JSONDecodeError as exc:
        raise FixtureDataError(f"Malformed fixture file {path.name}: {exc}") from exc


def _read_jsonl(path: Path) -> list[dict[str, Any]]:
    try:
        lines = path.read_text(encoding="utf-8").splitlines()
    except FileNotFoundError as exc:
        raise FixtureDataError(f"Missing fixture file {path.name}; run `uv run supportops generate-data`") from exc
    return [json.loads(line) for line in lines if line.strip()]


def load_fixtures(fixtures_dir: Path) -> FixtureData:
    return FixtureData(
        customers=[Customer.model_validate(c) for c in _read_json(fixtures_dir / "customers.json")],
        policies=[PolicyDoc.model_validate(p) for p in _read_json(fixtures_dir / "policies.json")],
        tickets=[Ticket.model_validate(t) for t in _read_jsonl(fixtures_dir / "tickets.jsonl")],
        labels={row["ticket_id"]: row for row in _read_jsonl(fixtures_dir / "labels.jsonl")},
        manifest=_read_json(fixtures_dir / "manifest.json"),
    )
