# Deployment and operations

**Status: not deployed anywhere.** This guide covers running the stack locally and what
would need to change before any shared deployment. The Docker files below were written for
this build and were **built and run locally on 2026-12-22** (Docker 29.4 via OrbStack, arm64);
see "Docker Compose" below for exactly what was checked.

## Requirements

| Component | Requirement |
|---|---|
| API | Python 3.12 (uv-managed; `requires-python >=3.12,<3.15`), uv ≥ 0.13, ~100 MB disk |
| UI | Node.js ≥ 20.9 (built and tested on 26.0), npm |
| Storage | Local disk for `runtime/` (two SQLite files, WAL mode) |
| Network | None in fixture mode. Live mode needs HTTPS egress to the Anthropic API only |

## Local processes (verified)

```bash
uv sync --locked && uv run supportops seed && uv run supportops serve      # :8101
cd frontend && npm ci && npm run build && npm run start                      # :3101
```

Both bind to `127.0.0.1` by default. The UI proxies `/api/*` to `API_BASE_URL`, and that
value is **fixed at build time** (Next.js rewrites), so rebuild the UI when the API address
changes.

The UI build also produces a standalone server (`output: "standalone"`), which is what the
container runs. This was verified locally:

```bash
cd frontend && npm run build
cp -R .next/static .next/standalone/.next/
PORT=3101 HOSTNAME=127.0.0.1 node .next/standalone/server.js
```

## Docker Compose (verified locally)

```bash
docker compose up --build            # project name: supportops-01
open http://127.0.0.1:3101
docker compose down                  # keep data
docker compose down -v               # also delete the runtime volume
```

- `api`: `python:3.12-slim` + uv 0.13.5, `uv sync --locked --no-dev`, non-root user
  (uid 10001), runtime data in the named volume `supportops-runtime`. Its health check calls
  **`/readyz`**, which checks the database, fixtures, policy index and provider
  configuration, not just that the process is alive.
- `ui`: multi-stage `node:24-alpine` build, standalone output, runs as `node`; starts only
  after the API is healthy.
- Ports are published on **127.0.0.1 only**. Inside the network the UI reaches the API at
  `http://api:8101` (build argument `API_BASE_URL`).
- An optional `.env` beside `compose.yaml` is passed to the API (for example to enable live
  mode). Never bake secrets into images; `.dockerignore` excludes `.env*`.

What was verified on 2026-12-22 (fixture mode): `docker compose build` produced
`supportops-01-api` (671 MB) and `supportops-01-ui` (287 MB). After `up -d`, both containers
reported **healthy**. `scripts/smoke.py` passed against the containerised API. The UI served
`/`, `/tickets/TCK-1001`, `/outbox` and `/policies` with 200, and proxied `/api/*` to the API
container. The processes run as uid 10001 (API) and `node` (UI). Outbox entries survived
`docker compose restart api` (named volume). The first build failed because the Dockerfile
did not copy `README.md`, which the package metadata requires; that is fixed.

Docker Hub was unreachable from the build machine at the time, so the official
`python:3.12-slim` and `node:24-alpine` images were pulled from the AWS public mirror
(`public.ecr.aws/docker/library/...`) and tagged locally under their usual names. If you hit the
same problem: `docker pull public.ecr.aws/docker/library/python:3.12-slim && docker tag
public.ecr.aws/docker/library/python:3.12-slim python:3.12-slim` (likewise for
`node:24-alpine`).

## Health and readiness

| Endpoint | Meaning |
|---|---|
| `GET /healthz` | Process is up (liveness) |
| `GET /readyz` | 200 only when the database, fixtures, policy index and provider config are usable; otherwise 503 with per-check booleans |
| `GET /api/config` | Mode (fixture/live), model, limits, dataset hash, whether the public dev approval secret is in use |

Post-start check: `uv run python scripts/smoke.py --base-url http://127.0.0.1:8101`
exercises both demos over HTTP. Each run starts new runs, so it is safe to repeat.

## State, backup and rollback

- All state lives in `runtime/` (or the compose volume): `supportops.db` (tickets, runs,
  events, drafts, approvals, decisions, outcomes) and `checkpoints.db` (LangGraph). Back up
  both together, while the API is stopped, or with `sqlite3 .backup`.
- `uv run supportops seed` **deletes** both databases and reseeds. Use it only for a reset.
- On startup the API resumes runs left `queued`/`running`. Runs paused for review simply
  wait. A rollback to an older build is safe as long as the graph's node names are
  unchanged; otherwise finish or reject in-flight runs first, because checkpoints refer to
  nodes by name.
- Roll back by redeploying the previous image tag (or Git revision) against the same volume.

## Enabling live mode

1. Credentials: `ant auth login`, or set `ANTHROPIC_API_KEY` in the environment or the
   secret manager, never in the image or the repo.
2. Set `SUPPORTOPS_PROVIDER=anthropic` and a random `SUPPORTOPS_APPROVAL_SECRET`. The API
   refuses to start live mode with the public dev secret.
3. Review the budgets (`SUPPORTOPS_MAX_LLM_CALLS_PER_RUN`, `SUPPORTOPS_MAX_RUN_COST_USD`,
   timeouts) and the configured prices used for cost estimates.
4. Run `SUPPORTOPS_LIVE_TESTS=1 uv run pytest tests/live -q` (one short call), then
   restart. The UI badge switches to `LIVE · <model>`.

## Before any shared or public deployment

These are **required**, not optional hardening:

- Replace simulated reviewer roles with real authentication and authorization (the API
  currently trusts the role in the request body).
- Put the API behind TLS and an authenticating proxy; add rate limiting.
- Move from in-process threads + SQLite to a job queue and a server database if more than
  one API instance will run.
- Keep LLM tracing off unless a data-handling review approves it (none is configured).
