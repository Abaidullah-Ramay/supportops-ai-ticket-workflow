# Build status — SupportOps

Living implementation log. Dates are local build dates.

## Milestones

- [x] M1 Scope & design: guides read, packages verified against installed sources/docs, ADRs, threat list, contracts
- [x] M2 Foundations: uv project + `uv.lock`, config, domain models, deterministic seed generator + data tests
- [x] M3 Vertical slice: fixture providers → LangGraph workflow with SQLite checkpoints → FastAPI → Next.js UI
- [x] M4 Core features: Claude adapter (structured outputs, refusal fallback, budgets), signed approvals + idempotency, restart recovery, edit/reject/replay, timeline & cost
- [x] M5 Evaluation & negative tests: dev/holdout metrics, confusion matrices, failure analysis, adversarial tests
- [x] M6 Delivery: checks from a clean copy, smoke, eval, Docker/Compose files, CI, README, CASE_STUDY, DEPLOYMENT, final review
- [x] Docker build/run verified locally (2026-12-22, after user authorization)
- [x] Live Claude smoke test and evaluation (dev, then holdout once), user-approved, about $1.45 estimated
- [x] Pushed to GitHub (user-approved), and the first CI run was checked (see the progress log)

## Environment observed (2026-12-22)

- macOS arm64, uv 0.13.5, Python 3.12.13 (uv-managed), Node 26.0.0 / npm 11.12.1.
- Docker CLI installed. Its daemon (OrbStack) was not running at first and was started
  only after the user authorized the Docker check. Docker Hub was unreachable from this
  machine, so the base images came from the AWS public mirror (see docs/DEPLOYMENT.md).
- Ports 8101/3101 were free and used only by processes started for this build.

## Architecture decisions (ADR summary; detail in docs/ARCHITECTURE.md)

| # | Decision | Why / trade-off |
|---|---|---|
| 1 | LangGraph 1.3 `StateGraph` with fixed edges; the model fills only two typed slots | Requirement: the LLM cannot pick tools. `interrupt()` / `Command(resume=…)` and thread-safe `SqliteSaver` verified against installed source |
| 2 | Two SQLite files: app DB and checkpoint DB; stdlib `sqlite3` repository | Ticket/run repositories separate from graph internals; small dependency set |
| 3 | Graph state holds JSON primitives only; Pydantic validates at node boundaries | Portable checkpoints, no custom-class deserialization |
| 4 | Review via `interrupt()`; decisions carry HMAC tokens bound to approval, run, version and role | Stale versions / wrong roles rejected in code |
| 5 | `Idempotency-Key` on run start and decisions, CAS status updates, one outcome per run | Retries never create a second outcome |
| 6 | `Classifier`/`Drafter` protocols: `fixture` (rules over real evidence) and `anthropic` (`beta.messages.with_raw_response.parse`, envelope checked before parse) | Fixture is default and offline; refusal/`max_tokens` mapped to typed errors |
| 7 | BM25 over 42 citable sections, category boost, *usable* threshold | Deterministic and inspectable; limits documented |
| 8 | Bounded thread pool (2) for the pre-review half; decisions resume synchronously | UI shows progress for slow live calls |
| 9 | Startup recovery of `queued`/`running` runs | Crash mid-run resumes from the checkpoint |
| 10 | Next.js rewrites proxy `/api/*` | Same-origin, no API URL in client bundle |
| 11 | Explicit edit limit (10) + startup-validated step budget (60 ≥ 13 + 2·redrafts + 4·edits) | Found in browser testing: the 8th edit failed the run under the old 40-step budget |

## Progress log

**2026-12-22**

- Backend, dataset, evaluation harness and tests implemented (M1–M5). Fixes made during
  dev evaluation: the *usable* evidence flag, generator spacing of same-customer variants,
  subject-normalised duplicate matching, an improved stemmer, a relative score floor for
  secondary statements, and an internal-basis citation fallback.
- Anthropic adapter: the SDK's `parse()` raised on refusal before `stop_reason` could be
  read, so I switched to `with_raw_response.parse` and check the envelope first. The
  non-beta raw-response resource lacks `.parse`, so the beta resource is always used.
- Frontend built (Next.js 16.5.3). Fixed `react-hooks/set-state-in-effect` lint errors by
  fetching inside effects with cancellation flags, and added an app icon (favicon 404).
- Browser verification (Playwright + Chrome, headless) at 1440 px and 390 px: demo 1
  run → blocked bad edit → valid edit → approve → outbox; demo 2 escalation with blocked
  refund, agent approval disabled, lead approval enabled; 404 ticket error state; no
  horizontal overflow on mobile; no console errors apart from the intentional 404.
- Fixture summary no longer quotes injected instructions (found on the demo 2 screen).
- Edit-limit bug found and fixed (ADR 11), with regression tests at the exact boundary.
- Holdout evaluated once, after tuning stopped; not tuned against.
- Docker check (user-authorized): first API build failed because the Dockerfile did not
  copy `README.md`, which `pyproject.toml` declares as the readme. After the fix both images
  built, both containers were healthy, and the smoke test passed against them.
- Live evaluation (user-approved): the live test passed, then a 5-ticket cost probe
  ($0.10), then dev 42 ($0.93) and holdout 18 ($0.41), all with `claude-opus-5-5` and no
  failed runs. The run exposed an eval-scorer bug: negated "don't send card numbers" was
  counted as asking for a secret. I fixed the scorer, added 7 tests, and added
  `supportops rescore` (offline, no API calls) plus 2 integration tests. Prompts unchanged.
- Pushed to `github.com/Abaidullah-Ramay/supportops-ai-ticket-workflow` (public, user-approved).
  First CI run: every check step passed (lint, format, mypy, tests, dataset reproducibility,
  fixture eval, API smoke, and the frontend lint/typecheck/build). The backend job was still
  marked failed because setup-uv's post-job cache prune timed out: the smoke step left a
  `uv run` server holding the uv cache lock. The workflow now runs the venv binary directly
  and stops the server when the step exits.

## Verified commands and results (2026-12-22)

| Check | Result |
|---|---|
| `uv run ruff check src tests scripts` / `ruff format --check` | pass / 51 files formatted |
| `uv run mypy` (strict) | no issues in 37 source files |
| `uv run pytest` | **104 passed, 1 skipped** (live; needs `SUPPORTOPS_LIVE_TESTS=1`) |
| Live: `pytest tests/live`; `evaluate --provider anthropic` dev and holdout | passed; holdout macro-F1 1.000, route 16/18; see docs/EVALUATION_REPORT.md |
| `uv run supportops evaluate --split dev` / `--split holdout` | see docs/EVALUATION_REPORT.md (holdout macro-F1 0.911, route 16/18) |
| `uv run python scripts/smoke.py` against a running API | all checks pass |
| Restart test: pause run → kill API → restart → approve | resumed with the same approval ID, outcome `reply_sent` |
| `npm run lint` / `typecheck` / `build` | pass |
| Standalone UI server (`node .next/standalone/server.js`) | all routes 200, static assets and API proxy OK |
| Clean copy (no `.venv`, `node_modules`, runtime) → `uv sync --locked`, seed, lint, types, tests, eval, `npm ci`, lint, typecheck, build | exit 0 |
| Live-mode guards (no network): eval without `--yes-spend`; live mode with dev secret | exit 2 with a message; API startup refused with a clear error |
| `docker compose -p supportops-01 build` then `up -d` | API 671 MB / UI 287 MB; both healthy; smoke passed; UI routes 200; proxy OK; non-root; volume survives API restart |

## Not verified / pending

- Live evaluation has been run once. Run-to-run variance is unmeasured.
- Nothing is deployed. The Docker images run locally only.
