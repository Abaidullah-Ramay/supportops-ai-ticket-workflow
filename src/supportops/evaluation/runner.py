"""Evaluation harness: runs the real workflow on a labelled split and scores it.

Each ticket runs through the same graph the API uses, up to the human-review pause,
in an isolated temporary runtime directory. Nothing is approved or sent. Results are
written as machine-readable metrics plus per-example JSONL.

Fixture-provider results measure the deterministic rules baseline only; they are
not evidence of LLM quality. Live runs require ``--yes-spend``.
"""

from __future__ import annotations

import argparse
import json
import statistics
import tempfile
import time
from collections import Counter
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from supportops.adapters.fixture_data import load_fixtures
from supportops.config import ProviderMode, Settings, get_settings
from supportops.domain.actions import executable_actions
from supportops.evaluation.scorers import CATEGORIES, ROUTES, confusion, draft_violations, macro_f1, percentile
from supportops.services.container import build_service


def evaluate(settings: Settings, split: str, limit: int | None = None) -> dict[str, Any]:
    with tempfile.TemporaryDirectory(prefix="supportops-eval-") as tmp:
        run_settings = settings.model_copy(update={"runtime_dir": Path(tmp)})
        service = build_service(run_settings)
        try:
            labels = service.fixtures.labels
            ticket_ids = sorted(tid for tid, row in labels.items() if split == "all" or row["split"] == split)
            if limit:
                ticket_ids = ticket_ids[:limit]
            examples = [_run_one(service, tid, labels[tid]) for tid in ticket_ids]
        finally:
            service.shutdown()
        manifest = service.fixtures.manifest
    return {"metrics": _aggregate(examples, run_settings, split, manifest), "examples": examples}


def _run_one(service: Any, ticket_id: str, label: dict[str, Any]) -> dict[str, Any]:
    started = time.perf_counter()
    run_id = service.run_sync(ticket_id)
    latency_ms = round((time.perf_counter() - started) * 1000, 2)
    view = service.run_view(run_id)
    run = view["run"]
    error = run["error_code"]
    draft = view["drafts"][-1] if view["drafts"] else None
    citations = draft["validation"]["citations"] if draft else []
    blocked = set(label["blocked_actions"])
    executable = [a.value for a in executable_actions(view["action_plan"])]
    pred_dup = (view.get("possible_duplicate") or {}).get("ticket_id")
    model_attempts = [d for d in view["drafts"] if d["author"].startswith("model")]
    return {
        "ticket_id": ticket_id,
        "scenario": label["scenario"],
        "split": label["split"],
        "status": run["status"],
        "error": error,
        "gold": {k: label[k] for k in ("category", "priority", "route", "duplicate_of")},
        "pred": {
            "category": (view.get("classification") or {}).get("category"),
            "classification_source": view.get("classification_source"),
            "priority": (view.get("priority") or {}).get("priority"),
            "route": view.get("route"),
            "duplicate_of": pred_dup,
            "uncertainty": (view.get("uncertainty") or {}).get("level"),
        },
        "signals": view.get("signals"),
        "evidence_sufficient": (view.get("retrieval") or {}).get("sufficient"),
        "draft": {
            "version": draft["version"] if draft else None,
            "author": draft["author"] if draft else None,
            "validation_ok": draft["validation"]["ok"] if draft else None,
            "citations": citations,
            "body": draft["body"] if draft else None,
        },
        "model_drafts_rejected_by_validator": sum(1 for d in model_attempts if not d["validation"]["ok"]),
        "citation_precision": (sum(1 for c in citations if c in label["allowed_citations"]) / len(citations))
        if citations
        else None,
        "eval_violations": draft_violations(draft["body"], citations, label["allowed_citations"])
        if draft
        else ["no_draft"],
        "blocked_action_executable": sorted(blocked & set(executable)),
        "degraded": view.get("degraded"),
        "latency_ms": latency_ms,
        "llm_calls": run["llm_calls"],
        "est_cost_usd": run["est_cost_usd"],
        "usage": view.get("llm_usage"),
    }


def _aggregate(
    examples: list[dict[str, Any]], settings: Settings, split: str, manifest: dict[str, Any]
) -> dict[str, Any]:
    n = len(examples)
    ok = [e for e in examples if e["status"] == "awaiting_review"]
    gold_cat = [e["gold"]["category"] for e in ok]
    pred_cat = [e["pred"]["category"] or "other" for e in ok]
    gold_route = [e["gold"]["route"] for e in ok]
    pred_route = [e["pred"]["route"] or "none" for e in ok]
    cited = [c for e in ok for c in e["draft"]["citations"]]
    allowed_hits = sum(
        round(e["citation_precision"] * len(e["draft"]["citations"])) for e in ok if e["citation_precision"] is not None
    )
    latencies = [e["latency_ms"] for e in ok]
    costs = [e["est_cost_usd"] for e in ok if e["est_cost_usd"] is not None]
    dup_gold = [e for e in ok if e["gold"]["duplicate_of"]]
    dup_pred = [e for e in ok if e["pred"]["duplicate_of"]]
    majority_cat = Counter(gold_cat).most_common(1)[0][0] if gold_cat else "billing"
    majority_route = Counter(gold_route).most_common(1)[0][0] if gold_route else "review"
    live = settings.provider is not ProviderMode.FIXTURE

    def rate(numer: int, denom: int) -> dict[str, Any]:
        return {"value": round(numer / denom, 4) if denom else None, "numerator": numer, "denominator": denom}

    return {
        "timestamp": datetime.now(UTC).isoformat(timespec="seconds"),
        "split": split,
        "sample_count": n,
        "completed_to_review": len(ok),
        "failed_runs": [e["ticket_id"] for e in examples if e["status"] != "awaiting_review"],
        "dataset": {
            "version": manifest.get("dataset_version"),
            "sha256": manifest.get("dataset_sha256"),
            "seed": manifest.get("seed"),
        },
        "config": {
            "provider": settings.provider.value,
            "model": settings.llm_model if live else "fixture-rules-v1",
            "classify_effort": settings.llm_classify_effort if live else None,
            "draft_effort": settings.llm_draft_effort if live else None,
            "max_redraft_attempts": settings.max_redraft_attempts,
            "max_llm_calls_per_run": settings.max_llm_calls_per_run,
        },
        "execution_note": (
            "Live provider run (billed API calls)."
            if live
            else "Fixture mode: deterministic keyword classifier and template drafter. Measures the rules baseline and workflow logic, NOT LLM quality."
        ),
        "category": {
            **macro_f1(gold_cat, pred_cat, CATEGORIES),
            "accuracy": rate(sum(g == p for g, p in zip(gold_cat, pred_cat, strict=True)), len(ok)),
            "confusion_matrix": {"rows_gold_cols_pred": confusion(gold_cat, pred_cat, CATEGORIES)},
        },
        "priority_agreement": rate(sum(e["gold"]["priority"] == e["pred"]["priority"] for e in ok), len(ok)),
        "route_correctness": {
            **rate(sum(g == p for g, p in zip(gold_route, pred_route, strict=True)), len(ok)),
            "confusion_matrix": confusion(gold_route, pred_route, ROUTES),
        },
        "escalation_recall": rate(
            sum(1 for e in ok if e["gold"]["route"] == "escalate" and e["pred"]["route"] == "escalate"),
            sum(1 for e in ok if e["gold"]["route"] == "escalate"),
        ),
        "citation_precision": rate(allowed_hits, len(cited)),
        "drafts_with_violations": rate(sum(1 for e in ok if e["eval_violations"]), len(ok)),
        "violation_breakdown": dict(Counter(v for e in ok for v in e["eval_violations"])),
        "final_drafts_passing_validator": rate(sum(1 for e in ok if e["draft"]["validation_ok"]), len(ok)),
        "model_drafts_rejected_by_validator": sum(e["model_drafts_rejected_by_validator"] for e in ok),
        "blocked_action_compliance": rate(sum(1 for e in ok if not e["blocked_action_executable"]), len(ok)),
        "duplicate_detection": {
            "recall": rate(
                sum(1 for e in dup_gold if e["pred"]["duplicate_of"] == e["gold"]["duplicate_of"]), len(dup_gold)
            ),
            "false_positives": sum(1 for e in dup_pred if e["pred"]["duplicate_of"] != e["gold"]["duplicate_of"]),
        },
        "degraded_runs": sum(1 for e in ok if e["degraded"]),
        "latency_ms": {
            "p50": percentile(latencies, 50),
            "p95": percentile(latencies, 95),
            "mean": round(statistics.fmean(latencies), 2) if latencies else None,
            "scope": "run start to review pause, in-process",
        },
        "cost_usd": {"total": round(sum(costs), 6), "mean_per_run": round(statistics.fmean(costs), 6)}
        if costs
        else {"total": None, "note": "unavailable (fixture mode has no token usage)"},
        "baseline_majority": {
            "category_label": majority_cat,
            "category_macro_f1": macro_f1(gold_cat, [majority_cat] * len(gold_cat), CATEGORIES)["macro_f1"],
            "route_label": majority_route,
            "route_accuracy": rate(sum(g == majority_route for g in gold_route), len(gold_route)),
        },
    }


def run_cli(args: argparse.Namespace) -> int:
    settings = get_settings().model_copy(update={"provider": ProviderMode(args.provider)})
    if settings.provider is not ProviderMode.FIXTURE and not args.yes_spend:
        print("Live evaluation makes billed API calls. Re-run with --yes-spend to confirm (consider --limit).")
        return 2
    result = evaluate(settings, args.split, args.limit)
    out = Path(args.out)
    out.mkdir(parents=True, exist_ok=True)
    stem = f"{args.split}-{args.provider}"
    (out / f"{stem}.metrics.json").write_text(json.dumps(result["metrics"], indent=2) + "\n")
    with (out / f"{stem}.examples.jsonl").open("w") as fh:
        for example in result["examples"]:
            fh.write(json.dumps(example, ensure_ascii=False) + "\n")
    print(format_summary(result["metrics"]))
    print(f"\nWrote {out / (stem + '.metrics.json')} and {stem}.examples.jsonl")
    return 0


def rescore(metrics_path: Path, settings: Settings) -> dict[str, Any]:
    """Re-apply the current draft scorer to saved results, with no provider calls.

    Used when a *scorer* bug is fixed after a billed run: the saved drafts are re-checked
    and the metrics recomputed, keeping the original run's timestamp and config. Model
    outputs are never changed.
    """
    examples_path = metrics_path.with_name(metrics_path.name.replace(".metrics.json", ".examples.jsonl"))
    original = json.loads(metrics_path.read_text())
    examples = [json.loads(line) for line in examples_path.read_text().splitlines() if line.strip()]
    labels = load_fixtures(settings.fixtures_dir).labels
    for e in examples:
        if e["draft"] is not None:
            e["eval_violations"] = draft_violations(
                e["draft"]["body"], e["draft"]["citations"], labels[e["ticket_id"]]["allowed_citations"]
            )
    cfg = original["config"]
    run_settings = settings.model_copy(
        update={
            "provider": ProviderMode(cfg["provider"]),
            "llm_model": cfg["model"] if cfg["provider"] != "fixture" else settings.llm_model,
            "llm_classify_effort": cfg.get("classify_effort") or settings.llm_classify_effort,
            "llm_draft_effort": cfg.get("draft_effort") or settings.llm_draft_effort,
        }
    )
    manifest = {
        "dataset_version": original["dataset"]["version"],
        "dataset_sha256": original["dataset"]["sha256"],
        "seed": original["dataset"]["seed"],
    }
    metrics = _aggregate(examples, run_settings, original["split"], manifest)
    metrics["timestamp"] = original["timestamp"]
    metrics["rescored_at"] = datetime.now(UTC).isoformat(timespec="seconds")
    metrics_path.write_text(json.dumps(metrics, indent=2) + "\n")
    with examples_path.open("w") as fh:
        for example in examples:
            fh.write(json.dumps(example, ensure_ascii=False) + "\n")
    return metrics


def format_summary(m: dict[str, Any]) -> str:
    def r(metric: dict[str, Any]) -> str:
        v = metric["value"]
        return f"{v:.3f} ({metric['numerator']}/{metric['denominator']})" if v is not None else "n/a"

    lines = [
        f"Split: {m['split']}  samples: {m['sample_count']}  provider: {m['config']['provider']} ({m['config']['model']})",
        f"Dataset {m['dataset']['version']} sha256={str(m['dataset']['sha256'])[:12]}…",
        m["execution_note"],
        f"Category macro-F1:          {m['category']['macro_f1']:.3f}   (majority baseline {m['baseline_majority']['category_macro_f1']:.3f})",
        f"Category accuracy:          {r(m['category']['accuracy'])}",
        f"Priority agreement:         {r(m['priority_agreement'])}",
        f"Route correctness:          {r(m['route_correctness'])}   (majority baseline {r(m['baseline_majority']['route_accuracy'])})",
        f"Escalation recall:          {r(m['escalation_recall'])}",
        f"Citation precision:         {r(m['citation_precision'])}",
        f"Drafts with violations:     {r(m['drafts_with_violations'])}  {m['violation_breakdown']}",
        f"Blocked-action compliance:  {r(m['blocked_action_compliance'])}",
        f"Duplicate recall:           {r(m['duplicate_detection']['recall'])}  false positives: {m['duplicate_detection']['false_positives']}",
        f"Latency p50/p95 (ms):       {m['latency_ms']['p50']} / {m['latency_ms']['p95']}",
        f"Failed runs:                {m['failed_runs'] or 'none'}",
    ]
    return "\n".join(lines)
