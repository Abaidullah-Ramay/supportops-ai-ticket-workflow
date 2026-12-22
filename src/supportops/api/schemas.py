"""Request schemas for the HTTP API. Responses are plain JSON views built by the service."""

from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, ConfigDict, Field

from supportops.domain.models import ReviewerRole

TICKET_ID_PATTERN = r"^TCK-\d{4}$"


class StartRunRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    ticket_id: str = Field(pattern=TICKET_ID_PATTERN)


class DecisionRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    approval_id: str = Field(min_length=1, max_length=100)
    approval_token: str = Field(min_length=1, max_length=200)
    action: Literal["approve", "edit", "reject"]
    expected_draft_version: int = Field(ge=1)
    reviewer_name: str = Field(min_length=1, max_length=80)
    reviewer_role: ReviewerRole
    edited_body: str | None = Field(default=None, max_length=4000)
    note: str | None = Field(default=None, max_length=500)
