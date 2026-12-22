# Data and evaluation — SupportOps — AI Support Ticket Workflow

## Data source and synthetic scenario
Generate 60 fictional SaaS tickets across categories and severity, 12 policy documents with stable citations, 8 simulated customer records with no real PII. Seed 42 development examples and 18 disjoint held-out examples including duplicate requests, cancellation, outage, suspicious instructions and missing account info. Label category, rule-derived urgency, expected routing, allowed citations, blocked actions. Generate IDs and timestamps reproducibly.

Add a seed script or small auditable generated assets to the repository. Use fixed random seed and fixed scenario reference date/time; preserve schema/format, stable IDs, label provenance and version/hash. Never depend on another project, private data, employer data, or downloaded customer data. Document the generating assumptions and known synthetic bias. Keep dev/holdout isolated; do not tune prompts against holdout. Make setup work with no API keys. If generated data are ignored, regenerate them on clean start.

## Evaluation protocol and proposed targets
Report macro-F1 of category prediction, priority-policy agreement, citation correctness, draft-policy violations and end-to-end route correctness, plus p50/p95 latency and costs where available. Targets for live evaluation: macro-F1 >=0.80 and route correctness >=0.90; deterministic rules and approval tests must pass 100%. Show denominator and confusion matrix.

Targets above are acceptance goals for measured runs, not achieved results. Report actual results (including underperformance). Use deterministic labels and scorers where possible, separate optional real-model execution from fixture CI; clearly label every mode. Preserve test failures for analysis and support reproducible evaluation via documented command. For each run include timestamp, dataset/version/split, sample count, implementation config, model/provider, latency, usage/cost if known, and error breakdown. Record unknown metrics as unavailable rather than zero. Do not publish or infer business-impact metrics from synthetic data.

## Required evaluation report artifacts (generate during build)
- Machine-readable metrics + per-example result artifacts (redacted; small representative outputs may be committed, large runtime output ignored).
- A readable table with denominators and actual results, comparison to the specified baseline where relevant, at least 2 failure/edge cases with discussion (or state none were observed).
- Evaluation command(s) and seed command(s) verified from project root; configuration and current dataset hash/version.
- A note explaining whether results come from live providers, local actual model inference or fixture execution and what remains unvalidated.
