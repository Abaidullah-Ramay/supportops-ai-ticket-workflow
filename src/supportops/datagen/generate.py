"""Reproducible synthetic dataset generator.

Writes ``customers.json``, ``policies.json``, ``tickets.jsonl``, ``labels.jsonl`` and
``manifest.json`` into the fixtures directory. A fixed seed and a fixed scenario
reference time make the output byte-identical across runs; the manifest records a
SHA-256 per file and a combined dataset hash so evaluation reports can cite exactly
which data they ran on.

Everything here is fictional: company names, people, emails (``.example`` domains
reserved by RFC 2606) and the Tallyloop product itself.
"""

from __future__ import annotations

import hashlib
import json
import random
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

from supportops.datagen.policies import POLICY_VERSION, build_policies
from supportops.datagen.scenarios import SCENARIOS, Scenario
from supportops.domain.models import Category, Signal
from supportops.domain.triage import decide_priority

SEED = 42
REFERENCE_TIME = datetime(2026, 3, 2, 9, 0, tzinfo=UTC)
DATASET_VERSION = "1.0.0"

CUSTOMERS: list[dict[str, Any]] = [
    {
        "id": "CUS-001",
        "company": "Juniper Fieldwork Studio",
        "contact_name": "Priya Raman",
        "email": "priya@juniper-fieldwork.example",
        "plan": "team",
        "seats": 12,
        "account_status": "active",
        "region": "EU",
    },
    {
        "id": "CUS-002",
        "company": "Bramble & Co Accounting",
        "contact_name": "Daniel Okafor",
        "email": "daniel@bramble-accounting.example",
        "plan": "business",
        "seats": 45,
        "account_status": "active",
        "region": "UK",
    },
    {
        "id": "CUS-003",
        "company": "Pixel Harbor Design",
        "contact_name": "Mei Lin",
        "email": "mei@pixelharbor.example",
        "plan": "starter",
        "seats": 3,
        "account_status": "active",
        "region": "APAC",
    },
    {
        "id": "CUS-004",
        "company": "Otterline Logistics",
        "contact_name": "Sofia Brandt",
        "email": "sofia@otterline.example",
        "plan": "business",
        "seats": 120,
        "account_status": "active",
        "region": "EU",
    },
    {
        "id": "CUS-005",
        "company": "Quillmark Legal Services",
        "contact_name": "Tomás Varga",
        "email": "tomas@quillmark.example",
        "plan": "team",
        "seats": 18,
        "account_status": "active",
        "region": "NA",
    },
    {
        "id": "CUS-006",
        "company": "Sundial Fitness Collective",
        "contact_name": "Ama Mensah",
        "email": "ama@sundial-fitness.example",
        "plan": "starter",
        "seats": 2,
        "account_status": "past_due",
        "region": "NA",
    },
    {
        "id": "CUS-007",
        "company": "Cobalt Ridge Consulting",
        "contact_name": "Lukas Meyer",
        "email": "lukas@cobaltridge.example",
        "plan": "team",
        "seats": 9,
        "account_status": "active",
        "region": "EU",
    },
    {
        "id": "CUS-008",
        "company": "Marigold Tutoring",
        "contact_name": "Grace Adeyemi",
        "email": "grace@marigold-tutoring.example",
        "plan": "starter",
        "seats": 1,
        "account_status": "active",
        "region": "UK",
    },
]

# Unknown senders for missing-account scenarios: not registered to any customer.
_UNKNOWN_SENDERS = [
    "alex.r@mailbox.example",
    "jordan.k@inboxmail.example",
    "sam.taylor@postbox.example",
    "chris.n@mailbox.example",
    "robin.v@inboxmail.example",
    "casey.d@postbox.example",
]
_CHANNELS = ["email", "web_form", "in_app"]


def _labels_for(scenario: Scenario, customer: dict[str, Any] | None) -> dict[str, Any]:
    signals = set(scenario.signals)
    if customer and customer["plan"] == "business":
        signals.add(Signal.BUSINESS_PLAN.value)
    priority = decide_priority(Category(scenario.category), signals).priority
    return {
        "category": scenario.category,
        "priority": priority.value,
        "route": scenario.route,
        "signals": sorted(signals),
        "allowed_citations": sorted(scenario.allowed_citations),
        "blocked_actions": sorted(scenario.blocked_actions),
        "tags": sorted(scenario.tags),
    }


def generate_dataset() -> dict[str, Any]:
    """Build the full dataset in memory (pure; no I/O)."""
    rng = random.Random(SEED)
    customers_by_id = {c["id"]: c for c in CUSTOMERS}
    drafts: list[dict[str, Any]] = []
    unknown_pool = list(_UNKNOWN_SENDERS)
    rng.shuffle(unknown_pool)

    for scenario in SCENARIOS:
        customer = customers_by_id[scenario.customer] if scenario.customer else None
        base_offset = timedelta(minutes=rng.randint(0, 5 * 24 * 60))
        for idx, variant in enumerate(scenario.variants):
            if customer:
                sender = customer["email"]
            elif scenario.duplicate_followup and idx == 1:
                sender = drafts[-1]["ticket"]["from_email"]
            else:
                sender = unknown_pool.pop()
            if scenario.duplicate_followup and idx == 1:
                # Follow-up arrives a few hours after the original from the same sender.
                created = drafts[-1]["created"] + timedelta(minutes=rng.randint(180, 600))
            else:
                # Independent variants arrive 4-9 days apart, outside the 3-day duplicate
                # window, so only explicit follow-ups are labelled (and detectable) as duplicates.
                gap = timedelta(minutes=rng.randint(4 * 24 * 60, 9 * 24 * 60)) if idx else timedelta(0)
                created = REFERENCE_TIME + base_offset + gap
            drafts.append(
                {
                    "scenario": scenario,
                    "variant": idx,
                    "created": created,
                    "ticket": {
                        "from_email": sender,
                        "subject": variant.subject,
                        "body": variant.body,
                        "channel": rng.choice(_CHANNELS),
                    },
                    "labels": _labels_for(scenario, customer),
                }
            )

    # IDs follow arrival order, so the inbox reads chronologically.
    drafts.sort(key=lambda d: (d["created"], d["scenario"].key, d["variant"]))
    tickets: list[dict[str, Any]] = []
    labels: list[dict[str, Any]] = []
    first_id_by_scenario: dict[str, str] = {}
    for n, draft in enumerate(drafts, start=1):
        ticket_id = f"TCK-{1000 + n}"
        scenario = draft["scenario"]
        tickets.append({"id": ticket_id, **draft["ticket"], "created_at": draft["created"].isoformat()})
        duplicate_of = None
        if scenario.duplicate_followup:
            if draft["variant"] == 0:
                first_id_by_scenario[scenario.key] = ticket_id
            else:
                duplicate_of = first_id_by_scenario[scenario.key]
        labels.append(
            {
                "ticket_id": ticket_id,
                "split": scenario.split,
                "scenario": scenario.key,
                "variant": draft["variant"],
                "duplicate_of": duplicate_of,
                "label_provenance": "author-assigned from policy handbook; priority derived by urgency policy v1",
                **draft["labels"],
            }
        )
    return {"customers": CUSTOMERS, "policies": build_policies(), "tickets": tickets, "labels": labels}


def _dump_json(obj: Any) -> bytes:
    return (json.dumps(obj, indent=2, ensure_ascii=False, sort_keys=True) + "\n").encode()


def _dump_jsonl(rows: list[dict[str, Any]]) -> bytes:
    return "".join(json.dumps(r, ensure_ascii=False, sort_keys=True) + "\n" for r in rows).encode()


def serialize_dataset(dataset: dict[str, Any]) -> dict[str, bytes]:
    """Serialise to file name → bytes, including a manifest with hashes."""
    files = {
        "customers.json": _dump_json(dataset["customers"]),
        "policies.json": _dump_json(dataset["policies"]),
        "tickets.jsonl": _dump_jsonl(dataset["tickets"]),
        "labels.jsonl": _dump_jsonl(dataset["labels"]),
    }
    hashes = {name: hashlib.sha256(data).hexdigest() for name, data in sorted(files.items())}
    combined = hashlib.sha256("".join(hashes[n] for n in sorted(hashes)).encode()).hexdigest()
    splits = {"dev": 0, "holdout": 0}
    for row in dataset["labels"]:
        splits[row["split"]] += 1
    manifest = {
        "dataset_version": DATASET_VERSION,
        "policy_version": POLICY_VERSION,
        "seed": SEED,
        "reference_time": REFERENCE_TIME.isoformat(),
        "counts": {
            "tickets": len(dataset["tickets"]),
            "customers": len(dataset["customers"]),
            "policy_documents": len(dataset["policies"]),
            "policy_sections": sum(len(d["sections"]) for d in dataset["policies"]),
            "splits": splits,
        },
        "files": hashes,
        "dataset_sha256": combined,
        "notice": "All data is fictional and generated for demonstration. No real customers or PII.",
    }
    files["manifest.json"] = _dump_json(manifest)
    return files


def write_dataset(target_dir: Path) -> dict[str, Any]:
    """Generate and write the dataset; returns the manifest."""
    target_dir.mkdir(parents=True, exist_ok=True)
    files = serialize_dataset(generate_dataset())
    for name, data in files.items():
        (target_dir / name).write_bytes(data)
    manifest: dict[str, Any] = json.loads(files["manifest.json"])
    return manifest
