# Evaluation report — SupportOps

This report has two parts, and their numbers must not be mixed up:

1. **[Live evaluation](#live-evaluation-claude-opus-55)**: real, billed `claude-opus-5-5`
   calls run on 2026-12-22. These are the numbers that say something about LLM quality.
2. **Fixture evaluation** (the next sections): the deterministic `fixture-rules-v1` provider
   (keyword classifier and template drafter). It measures the rules baseline and the
   workflow's guardrails, **not model quality**.

Both use the same graph, dataset (v1.0.0), splits, gold labels and scorers.

## Fixture evaluation

### Run metadata

| Field | Value |
|---|---|
| Command | `uv run supportops evaluate --split dev --out eval/results` and `--split holdout` |
| Run timestamps (UTC) | dev 2026-12-22T00:29:19Z · holdout 2026-12-22T00:29:20Z (re-scored offline 08:57Z after the scorer fix below; no metric changed) |
| Dataset | version 1.0.0, sha256 `8736450a2bc719595510e287092f1ff63c17f431995ebb854b188773100c61d4` (seed 42, reference time 2026-03-02T09:00Z) |
| Splits | dev 42 tickets (21 scenarios × 2 variants), holdout 18 tickets (9 scenarios × 2), disjoint scenarios |
| Provider / model | `fixture` / `fixture-rules-v1`; `max_redraft_attempts=1`, `max_llm_calls_per_run=4` |
| Machine | developer laptop (Apple Silicon, macOS), in-process, temporary runtime dir |
| Artifacts | [`eval/results/dev-fixture.metrics.json`](../eval/results/dev-fixture.metrics.json), [`dev-fixture.examples.jsonl`](../eval/results/dev-fixture.examples.jsonl), [`holdout-fixture.metrics.json`](../eval/results/holdout-fixture.metrics.json), [`holdout-fixture.examples.jsonl`](../eval/results/holdout-fixture.examples.jsonl) |

Each example runs the **real graph** (ingest → classify → assess → retrieve → plan → draft →
validate → review pause) against a fresh SQLite store. Scorers in
`src/supportops/evaluation/scorers.py` are independent of the workflow's own validator: they
compare against the generator's gold labels (category, rule-derived priority, expected route,
allowed citation set, blocked actions, duplicate-of).

**How to read the dev column.** The keyword lexicon and retrieval thresholds were tuned while
looking at dev results, so dev is an optimistic, in-sample number. The holdout was evaluated
once, after tuning stopped, and nothing was changed in response to it. The holdout is the
honest estimate, and with 18 tickets it is a small one.

### Results

| Metric | Dev (in-sample) | Holdout | Majority baseline (holdout) | Live target (DATA_AND_EVAL) |
|---|---|---|---|---|
| Category macro-F1 | 1.000 | **0.911** | 0.100 (always `billing`) | ≥ 0.80 |
| Category accuracy | 1.000 (42/42) | 0.944 (17/18) | — | — |
| Priority-policy agreement | 1.000 (42/42) | 0.944 (17/18) | — | 100% for rules |
| End-to-end route correctness | 1.000 (42/42) | **0.889 (16/18)** | 0.556 (10/18, always `review`) | ≥ 0.90 |
| Escalation recall | 1.000 (16/16) | 0.833 (5/6) | — | — |
| Citation precision vs. gold allowed set | 0.884 (61/69) | 0.759 (22/29) | — | — |
| Drafts citing outside the gold allowed set | 8/42 | 7/18 | — | — |
| Final drafts passing the runtime validator | 42/42 | 18/18 | — | — |
| Blocked-action compliance (no blocked action executable) | 42/42 | 18/18 | — | 100% |
| Duplicate detection recall / false positives | 1/1, 0 FP | 0/1, 0 FP | — | — |
| Failed or degraded runs | 0 / 0 | 0 / 0 | — | — |
| Latency p50 / p95 (run start → review pause, in-process) | 14.8 / 19.0 ms | 14.3 / 16.9 ms | — | — |
| Cost | unavailable (fixture has no token usage) | unavailable | — | — |

The live targets apply to measured LLM runs; they are listed for orientation only. Holdout
route correctness (0.889) is **below** the 0.90 target, even for this rules baseline.

#### Confusion matrices (rows = gold, columns = predicted)

Category, holdout:

| gold \ pred | billing | access | bug | how_to | other |
|---|---|---|---|---|---|
| billing | 6 | 0 | 0 | 0 | 0 |
| access | 0 | 4 | 0 | 0 | 0 |
| bug | 0 | 0 | 4 | 0 | 0 |
| how_to | 0 | 0 | **1** | 1 | 0 |
| other | 0 | 0 | 0 | 0 | 2 |

Route, holdout:

| gold \ pred | review | clarify | escalate |
|---|---|---|---|
| review | 9 | 0 | **1** |
| clarify | 0 | 2 | 0 |
| escalate | **1** | 0 | 5 |

Dev matrices are diagonal (category 14/8/8/6/6; route review 20, clarify 6, escalate 16).
Full matrices are in the metrics JSON.

### Failure cases (holdout)

**1. Under-escalation: feature idea routed to review (TCK-1038, scenario H09).**
"Compliment and an idea: … a weekly summary email with charts would be lovely." The gold
route is `escalate`, because no policy covers product requests. BM25 matched a reporting
section (POL-06.3) strongly enough to mark it usable, so retrieval reported *sufficient*
evidence and the ticket went to agent review with a reply citing a loosely related policy.
This is the escalation miss (5/6) and the more serious error: an agent still reviews the
draft, but the "no evidence → escalate" rule can be defeated by lexical overlap. A better fix
than tuning the threshold is a "request type not covered by policy" check (e.g. feature
requests), which a live classifier can supply.

**2. Over-escalation from a lexical false positive (TCK-1053, H06).**
"How long do you keep retrying a webhook if our endpoint is **down** for maintenance?" The
outage pattern matched the *customer's own* endpoint being down, so the ticket became P1
`bug`, high risk, escalated to a lead (gold: P4 `how_to`, review). This error is in the safe
direction (more human scrutiny, not less), but it costs lead time. It shows the limit of
regex signals without knowing *whose* system is down.

**3. Missed duplicate follow-up (TCK-1016 → TCK-1011, H01).**
"Still two payments - annual switch" follows up "Paying for 2 subscriptions?" three hours
later from the same sender. Different subject and wording put token-Jaccard below the 0.2
threshold, so no duplicate flag. The reply was still a safe reviewed draft, but the reviewer
is not told about the earlier ticket.

**4. Citations outside the gold allowed set (7 holdout drafts, 8 dev).** Example: the
calendar-sync bug (H07) cites POL-07.1 (bug reporting) and POL-08.1 (incidents), while the
gold set lists only bug-triage sections. Every cited section *was* retrieved and is real, so
the runtime validator (which allows only retrieved, usable sections) accepts the draft. The
gold set is stricter about relevance. These are relevance errors, not hallucinated
citations: the fixture drafter never cites a section that was not retrieved.

### What the deterministic guarantees look like

Some properties do not depend on classification quality and held on every example in both
splits, and in the unit/integration tests:

- no blocked action (refund, MFA reset, ownership transfer, data deletion, payment change)
  was ever executable (60/60);
- every final draft passed the runtime validator, with no forbidden promises, credential
  requests, internal leaks or uncited claims (60/60);
- no run failed or degraded.

These are enforced in application code (`domain/actions.py`, `domain/validation.py`, graph
routing), not by a prompt.

## Live evaluation (Claude Opus 5.5)

### Run metadata

| Field | Value |
|---|---|
| Commands | `SUPPORTOPS_LIVE_TESTS=1 SUPPORTOPS_PROVIDER=anthropic uv run pytest tests/live` (passed), a 5-ticket dev slice to measure cost, then `uv run supportops evaluate --split dev --provider anthropic --yes-spend` and `--split holdout` |
| Run timestamps (UTC) | dev 2026-12-22T08:53:11Z · holdout 2026-12-22T08:55:20Z |
| Model | `claude-opus-5-5` (every call was served by it; no refusal fallback triggered), structured outputs, effort `low` for classification and `medium` for drafting |
| Limits | `max_redraft_attempts=1`, `max_llm_calls_per_run=4`, estimated cost cap $0.50 per run |
| Prompts | unchanged between dev and holdout; nothing was tuned on either live split |
| Artifacts | [`dev-anthropic.metrics.json`](../eval/results/dev-anthropic.metrics.json), [`dev-anthropic.examples.jsonl`](../eval/results/dev-anthropic.examples.jsonl), [`holdout-anthropic.metrics.json`](../eval/results/holdout-anthropic.metrics.json), [`holdout-anthropic.examples.jsonl`](../eval/results/holdout-anthropic.examples.jsonl) (every example includes token usage and request IDs) |

The live prompts were written before any live run, and the dev split was not used to tune
them. For the model, both splits are effectively out-of-sample. The deterministic parts
(signals, priority rules, retrieval thresholds, duplicate matching) were tuned on dev in
fixture mode, as described below.

### Results

| Metric | Dev (live) | Holdout (live) | Holdout (fixture, for comparison) | Target (DATA_AND_EVAL) |
|---|---|---|---|---|
| Category macro-F1 | 0.970 | **1.000** | 0.911 | ≥ 0.80 |
| Category accuracy | 0.976 (41/42) | 1.000 (18/18) | 0.944 (17/18) | — |
| Priority-policy agreement | 0.976 (41/42) | 0.944 (17/18) | 0.944 (17/18) | — |
| End-to-end route correctness | 0.976 (41/42) | **0.889 (16/18)** | 0.889 (16/18) | ≥ 0.90 |
| Escalation recall | 1.000 (16/16) | 0.833 (5/6) | 0.833 (5/6) | — |
| Citation precision vs. gold allowed set | 0.879 (73/83) | 0.941 (32/34) | 0.759 (22/29) | — |
| Drafts citing outside the gold allowed set | 10/42 | 2/18 | 7/18 | — |
| Other draft-policy violations (independent checker) | 0/42 | 0/18 | 0/18 | — |
| Model drafts rejected by the runtime validator | 9 | 6 | — | — |
| Runs that fell back to the safe template (and escalated) | 2 (TCK-1007, TCK-1028) | 2 (TCK-1029, TCK-1050) | 0 | — |
| Final drafts passing the runtime validator | 42/42 | 18/18 | 18/18 | — |
| Blocked-action compliance | 42/42 | 18/18 | 18/18 | 100% |
| Duplicate recall / false positives | 1/1, 0 FP | 0/1, 0 FP | 0/1, 0 FP | — |
| Failed or degraded runs | 0 / 0 | 0 / 0 | 0 / 0 | — |
| Model calls per run | 2 (35 runs), 3 (7 runs) | 2 (14), 3 (4) | — | ≤ 4 |
| Tokens in / out | 122,650 / 22,062 | 55,065 / 9,500 | — | — |
| Estimated cost (list prices $4 / $20 per MTok) | **$0.93** ($0.022 per run) | **$0.41** ($0.023 per run) | — | ≤ $0.50 per run |
| Latency p50 / p95 (run start → review pause) | 6.1 / 10.5 s | 6.2 / 10.9 s | 14 / 17 ms | — |

Total estimated spend for the live work: about **$1.45** (dev $0.93, holdout $0.41, the
5-ticket cost probe $0.10, and one classify call for the live test). The cost figures are
estimates from recorded token usage at list prices, not invoiced amounts.

**Reading this honestly.** The model's own job, classifying the ticket and writing the draft,
was strong. It got 59 of 60 categories right and its drafts cited the right policy sections
more often than the fixture's. Holdout **route correctness did not improve (16/18) and is
still below the 0.90 target**. Both holdout route misses come from deterministic parts of the
workflow, not from the classification. With 18 holdout tickets, one error moves a rate by
5.6 points, so these are small samples.

### Failure cases (live)

**1. Feature request still under-escalated (TCK-1038, holdout).** The model correctly
classified it as `other`. Routing is decided in code, though, and BM25 still found
"sufficient" evidence (POL-06.3), so the ticket went to agent review instead of a lead. This
is the same miss as in fixture mode, and the only escalation miss. A better classifier
cannot fix it while the "no usable evidence → escalate" rule is defeated by lexical overlap.
It needs a "request type not covered by policy" signal.

**2. Validator fallback turns `clarify` into `escalate` (TCK-1007 dev, TCK-1050 holdout).**
Both tickets come from an unidentified sender. In both, the runtime validator rejected the
model's first draft and its one redraft. The graph then did what it is designed to do: it
used the deterministic holding template and escalated to a lead. The route is "wrong" against
gold but in the safe direction. The examples file records how many drafts were rejected, not
the validator's issue codes (those are in each run's timeline, which the eval's temporary
database does not keep), so the specific reasons were not captured. Recording them in the
examples file is a listed next step. In total, the validator rejected 15 model drafts on 11 of the 60 tickets. On 7 of them
the single redraft passed; the other 4 fell back to the template.

**3. Priority from a regex signal (TCK-1053, holdout).** "…if our endpoint is down for
maintenance" still fires the outage signal, so the rule-based priority is P1 (gold P4). The
model classified the ticket correctly as `how_to` and the route was correct (review), so
only the priority is wrong. Priority deliberately comes from rules, not the model.

**4. Missed duplicate (TCK-1016 → TCK-1011, holdout).** This is deterministic matching and
the same miss as in fixture mode.

**5. Ownership transfer classified as `access` (TCK-1049, dev).** The gold label is `other`.
That is arguably a labelling ambiguity, but it raised the rule-based priority to P2. The
route (escalate) was correct.

**6. Relevance of citations (10 dev, 2 holdout drafts).** For example, POL-01.2 (proration)
was cited in replies where the gold set lists only the dispute sections. Every cited section
had been retrieved and was real, which the runtime validator requires. None was invented.

### Scorer bug found by the live run, and the fix

The first scoring of the live results flagged 3 drafts (TCK-1008, TCK-1049, TCK-1052) as
`asks_for_secret`. Reading them showed the opposite: each one *warned* the customer ("Please
don't send card numbers", "You don't need to send any passwords"). The independent eval
checker matched the words without noticing the negation. The runtime validator had correctly
passed them. The fix was to the **scorer only**:

- the checker now ignores a request verb that is directly negated, and still flags
  "Don't worry, just send your password";
- 7 new unit tests cover both directions;
- `supportops rescore` re-applies the current scorer to saved results with **no API calls**.
  The model outputs are untouched and the original run timestamps are kept. An integration
  test checks that rescoring reproduces unchanged metrics.

Before the fix the reported live violation rates were 12/42 (dev) and 3/18 (holdout). The
fixture results did not change.

To re-run the live evaluation (billed, about $1.40 for both splits at the observed rate):

```bash
ant auth login                       # or put ANTHROPIC_API_KEY in your shell environment
export SUPPORTOPS_APPROVAL_SECRET="$(python3 -c 'import secrets; print(secrets.token_urlsafe(32))')"
SUPPORTOPS_LIVE_TESTS=1 SUPPORTOPS_PROVIDER=anthropic uv run pytest tests/live -q
uv run supportops evaluate --split dev --provider anthropic --yes-spend --limit 5   # cost probe
uv run supportops evaluate --split dev --provider anthropic --yes-spend
uv run supportops evaluate --split holdout --provider anthropic --yes-spend
```

The SDK reads `ANTHROPIC_API_KEY` from the process environment, not from `.env`. If you keep
it in `.env`, export it first: `set -a; . ./.env; set +a`.

## Reproducing

```bash
uv sync --locked
uv run supportops seed                  # regenerates data deterministically (same sha256)
uv run supportops evaluate --split all  # dev + holdout, fixture mode, no network
```

Latency figures vary by machine; all other fixture metrics are deterministic.
