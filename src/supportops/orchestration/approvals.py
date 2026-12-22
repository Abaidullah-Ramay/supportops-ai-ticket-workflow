"""Signed approval identities.

When a run pauses for review it gets an approval id bound to one draft version and
one required role. The server issues an HMAC token over those values; a decision
must present it. A token for an older draft version, another run, or a different
role fails verification, which is how stale or replayed approvals are rejected.

Demo limitation: reviewer roles are simulated (no authentication), and the token is
returned by the API to whoever views the run. In production it would be delivered
only to an authenticated reviewer session.
"""

from __future__ import annotations

import base64
import hashlib
import hmac


def approval_id_for(run_id: str, draft_version: int) -> str:
    """Deterministic so re-executing the review node after a resume is idempotent."""
    return f"apr_{run_id.removeprefix('run_')}_v{draft_version}"


class ApprovalSigner:
    def __init__(self, secret: str) -> None:
        if not secret:
            raise ValueError("Approval secret must not be empty")
        self._key = secret.encode()

    def _message(self, approval_id: str, run_id: str, draft_version: int, required_role: str) -> bytes:
        return f"{approval_id}|{run_id}|{draft_version}|{required_role}".encode()

    def sign(self, approval_id: str, run_id: str, draft_version: int, required_role: str) -> str:
        digest = hmac.new(self._key, self._message(approval_id, run_id, draft_version, required_role), hashlib.sha256)
        return base64.urlsafe_b64encode(digest.digest()).decode().rstrip("=")

    def verify(self, token: str, approval_id: str, run_id: str, draft_version: int, required_role: str) -> bool:
        expected = self.sign(approval_id, run_id, draft_version, required_role)
        return hmac.compare_digest(expected, token)
