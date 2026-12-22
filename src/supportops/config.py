"""Runtime configuration loaded from environment variables (prefix ``SUPPORTOPS_``).

Fixture mode is the default so the project runs with no credentials and makes no
model network calls. Live mode must be selected explicitly and still requires a
credential that the Anthropic SDK can resolve (``ANTHROPIC_API_KEY`` or an
``ant auth login`` profile); secrets are never stored on this object.
"""

from __future__ import annotations

from enum import StrEnum
from functools import lru_cache
from pathlib import Path

from pydantic import Field, SecretStr, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

PROJECT_ROOT = Path(__file__).resolve().parents[2]

# Insecure development default for the approval-token HMAC. Fixture mode tolerates it
# (and /api/config flags it); live mode refuses to start with it.
DEV_APPROVAL_SECRET = "dev-only-insecure-approval-secret"  # noqa: S105 - public placeholder, not a credential


class ProviderMode(StrEnum):
    FIXTURE = "fixture"
    ANTHROPIC = "anthropic"


def min_graph_steps(max_redraft_attempts: int, max_review_edits: int) -> int:
    """Smallest step budget that lets a run use every allowed redraft and edit."""
    return 13 + 2 * max_redraft_attempts + 4 * max_review_edits


class Settings(BaseSettings):
    """All tunables in one validated object. Field names map to ``SUPPORTOPS_<NAME>``."""

    model_config = SettingsConfigDict(
        env_prefix="SUPPORTOPS_", env_file=".env", env_file_encoding="utf-8", extra="ignore"
    )

    provider: ProviderMode = ProviderMode.FIXTURE
    runtime_dir: Path = PROJECT_ROOT / "runtime"
    fixtures_dir: Path = PROJECT_ROOT / "data" / "fixtures"

    api_host: str = "127.0.0.1"
    api_port: int = 8101
    cors_origins: list[str] = Field(default_factory=lambda: ["http://127.0.0.1:3101", "http://localhost:3101"])

    approval_secret: SecretStr = SecretStr(DEV_APPROVAL_SECRET)

    # --- Live model (Anthropic) ---
    llm_model: str = "claude-opus-5-5"
    llm_classify_effort: str = "low"
    llm_draft_effort: str = "medium"
    llm_max_output_tokens: int = Field(default=4000, ge=256, le=16000)
    llm_timeout_seconds: float = Field(default=60.0, gt=0, le=300)
    llm_max_retries: int = Field(default=2, ge=0, le=5)
    llm_refusal_fallback: bool = True
    # Published per-million-token list prices used only for *estimated* cost display.
    llm_input_usd_per_mtok: float = 4.0
    llm_output_usd_per_mtok: float = 20.0

    # --- Per-run guardrails ---
    max_llm_calls_per_run: int = Field(default=4, ge=1, le=10)
    max_run_cost_usd: float = Field(default=0.50, gt=0)
    max_graph_steps: int = Field(default=60, ge=10, le=200)
    max_redraft_attempts: int = Field(default=1, ge=0, le=3)
    max_review_edits: int = Field(default=10, ge=0, le=40)
    max_ticket_chars: int = Field(default=6000, ge=200)
    worker_threads: int = Field(default=2, ge=1, le=8)

    @model_validator(mode="after")
    def _step_budget_covers_worst_case(self) -> Settings:
        # The step budget is a runaway guard, not a product limit: it must never be the
        # thing a reviewer hits. Worst-case counted steps: 8 before the first pause
        # (incl. the pause check), 2 per redraft, 2 for the safe fallback, 4 per edit
        # cycle and 3 to finalise.
        required = min_graph_steps(self.max_redraft_attempts, self.max_review_edits)
        if self.max_graph_steps < required:
            raise ValueError(
                f"max_graph_steps={self.max_graph_steps} is below the {required} steps needed for "
                f"max_redraft_attempts={self.max_redraft_attempts} and max_review_edits={self.max_review_edits}"
            )
        return self

    @property
    def app_db_path(self) -> Path:
        return self.runtime_dir / "supportops.db"

    @property
    def checkpoint_db_path(self) -> Path:
        return self.runtime_dir / "checkpoints.db"

    @property
    def uses_dev_secret(self) -> bool:
        return self.approval_secret.get_secret_value() == DEV_APPROVAL_SECRET


@lru_cache(maxsize=1)
def get_settings() -> Settings:
    return Settings()
