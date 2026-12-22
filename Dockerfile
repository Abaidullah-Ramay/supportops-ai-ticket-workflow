# SupportOps API (FastAPI + LangGraph). Fixture mode by default; see docs/DEPLOYMENT.md.
FROM python:3.12-slim AS app

COPY --from=ghcr.io/astral-sh/uv:0.13.5 /uv /usr/local/bin/uv

ENV UV_COMPILE_BYTECODE=1 \
    UV_LINK_MODE=copy \
    UV_PROJECT_ENVIRONMENT=/app/.venv \
    PYTHONUNBUFFERED=1

WORKDIR /app

# Dependencies first so source edits do not invalidate the dependency layer.
COPY pyproject.toml uv.lock .python-version ./
RUN uv sync --locked --no-dev --no-install-project

# README.md is required by the package metadata (pyproject `readme`).
COPY README.md ./
COPY src ./src
COPY data/fixtures ./data/fixtures
RUN uv sync --locked --no-dev

RUN useradd --create-home --uid 10001 supportops \
    && mkdir -p /app/runtime \
    && chown supportops /app/runtime
USER supportops

# Inside the container the API must listen on all interfaces; compose publishes it
# on the host's loopback only.
ENV PATH=/app/.venv/bin:$PATH \
    SUPPORTOPS_API_HOST=0.0.0.0 \
    SUPPORTOPS_API_PORT=8101 \
    SUPPORTOPS_RUNTIME_DIR=/app/runtime

EXPOSE 8101
# Readiness, not liveness: /readyz checks the database, fixtures, policy index and provider.
HEALTHCHECK --interval=10s --timeout=4s --start-period=10s --retries=5 \
    CMD ["python", "-c", "import urllib.request; urllib.request.urlopen('http://127.0.0.1:8101/readyz', timeout=3)"]

CMD ["supportops", "serve"]
