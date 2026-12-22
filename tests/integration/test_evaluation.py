"""Evaluation harness: a fixture run and the offline rescore path (no provider calls)."""

from __future__ import annotations

import json
from pathlib import Path

from supportops.config import Settings
from supportops.evaluation.runner import evaluate, rescore


def _write(result: dict, out: Path) -> Path:
    metrics_path = out / "dev-fixture.metrics.json"
    metrics_path.write_text(json.dumps(result["metrics"]))
    (out / "dev-fixture.examples.jsonl").write_text("\n".join(json.dumps(e) for e in result["examples"]) + "\n")
    return metrics_path


def test_rescore_reproduces_metrics_and_keeps_run_metadata(settings: Settings, tmp_path: Path) -> None:
    result = evaluate(settings, "dev", limit=4)
    metrics_path = _write(result, tmp_path)

    rescored = rescore(metrics_path, settings)

    original = result["metrics"]
    assert rescored["timestamp"] == original["timestamp"]
    assert "rescored_at" in rescored
    for key in ("category", "route_correctness", "citation_precision", "drafts_with_violations", "config"):
        assert rescored[key] == original[key]


def test_rescore_applies_the_current_scorer_to_saved_drafts(settings: Settings, tmp_path: Path) -> None:
    result = evaluate(settings, "dev", limit=2)
    first = result["examples"][0]
    # Simulate a draft that was mis-scored by an older checker.
    first["draft"]["body"] += " Please don't send card numbers."
    first["eval_violations"] = ["asks_for_secret"]
    metrics_path = _write(result, tmp_path)

    rescore(metrics_path, settings)

    saved = [json.loads(line) for line in (tmp_path / "dev-fixture.examples.jsonl").read_text().splitlines()]
    assert "asks_for_secret" not in saved[0]["eval_violations"]
