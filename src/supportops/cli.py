"""Command-line entry point: ``uv run supportops <command>``.

Commands: generate-data, seed, serve, evaluate, rescore.
"""

from __future__ import annotations

import argparse
import json
import logging
import sys
from pathlib import Path

from supportops.config import get_settings


def _generate(args: argparse.Namespace) -> int:
    from supportops.datagen.generate import write_dataset

    settings = get_settings()
    manifest = write_dataset(settings.fixtures_dir)
    print(
        json.dumps(
            {
                "fixtures_dir": str(settings.fixtures_dir),
                **manifest["counts"],
                "dataset_sha256": manifest["dataset_sha256"],
            },
            indent=2,
        )
    )
    return 0


def _seed(args: argparse.Namespace) -> int:
    """Regenerate fixtures, then reset the runtime databases (app DB + checkpoints)."""
    from supportops.adapters.fixture_data import load_fixtures
    from supportops.adapters.storage import Repository
    from supportops.datagen.generate import write_dataset

    settings = get_settings()
    manifest = write_dataset(settings.fixtures_dir)
    for path in (settings.app_db_path, settings.checkpoint_db_path):
        for suffix in ("", "-wal", "-shm"):
            target = path.with_name(path.name + suffix)
            if target.exists():
                target.unlink()
    fixtures = load_fixtures(settings.fixtures_dir)
    repo = Repository(settings.app_db_path)
    repo.replace_seed_data(fixtures.customers, fixtures.tickets)
    print(
        json.dumps(
            {"runtime_dir": str(settings.runtime_dir), **repo.counts(), "dataset_sha256": manifest["dataset_sha256"]},
            indent=2,
        )
    )
    return 0


def _serve(args: argparse.Namespace) -> int:
    import uvicorn

    settings = get_settings()
    uvicorn.run(
        "supportops.api.app:create_app",
        factory=True,
        host=args.host or settings.api_host,
        port=args.port or settings.api_port,
        log_level="info",
    )
    return 0


def _evaluate(args: argparse.Namespace) -> int:
    from supportops.evaluation.runner import run_cli

    return run_cli(args)


def _rescore(args: argparse.Namespace) -> int:
    from supportops.evaluation.runner import format_summary, rescore

    for path in args.metrics:
        print(format_summary(rescore(Path(path), get_settings())), end="\n\n")
    return 0


def main(argv: list[str] | None = None) -> int:
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
    parser = argparse.ArgumentParser(prog="supportops")
    sub = parser.add_subparsers(dest="command", required=True)
    sub.add_parser("generate-data", help="Regenerate the synthetic dataset into the fixtures dir").set_defaults(
        fn=_generate
    )
    sub.add_parser("seed", help="Regenerate fixtures and reset local runtime state").set_defaults(fn=_seed)
    serve = sub.add_parser("serve", help="Run the API server")
    serve.add_argument("--host")
    serve.add_argument("--port", type=int)
    serve.set_defaults(fn=_serve)
    ev = sub.add_parser("evaluate", help="Run the evaluation harness")
    ev.add_argument("--split", choices=["dev", "holdout", "all"], default="dev")
    ev.add_argument("--provider", choices=["fixture", "anthropic"], default="fixture")
    ev.add_argument("--limit", type=int, default=None, help="Evaluate only the first N tickets of the split")
    ev.add_argument("--out", default="eval/results", help="Directory for metrics and per-example results")
    ev.add_argument("--yes-spend", action="store_true", help="Required to confirm a live (billed) evaluation")
    ev.set_defaults(fn=_evaluate)
    rs = sub.add_parser("rescore", help="Re-apply the current draft scorer to saved results (no API calls)")
    rs.add_argument("metrics", nargs="+", help="Path(s) to *.metrics.json; the matching .examples.jsonl is updated")
    rs.set_defaults(fn=_rescore)
    args = parser.parse_args(argv)
    result: int = args.fn(args)
    return result


if __name__ == "__main__":
    sys.exit(main())
