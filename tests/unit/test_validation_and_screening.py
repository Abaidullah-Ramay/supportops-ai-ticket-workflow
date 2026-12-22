"""Draft validator, approval tokens, duplicate detection, uncertainty and input screening."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

import pytest

from supportops.domain.models import DraftMode, Ticket
from supportops.domain.screening import assess_uncertainty, find_possible_duplicate, normalize_text
from supportops.domain.validation import extract_citations, strip_citations, validate_draft
from supportops.evaluation.scorers import draft_violations
from supportops.orchestration.approvals import ApprovalSigner, approval_id_for

EVIDENCE = ["POL-01.2", "POL-01.4", "POL-12.3"]
GOOD = "Hi Priya,\n\nPlan changes are prorated. [POL-01.2]\n\nBest regards,\nTallyloop Support"


def codes(body: str, mode: DraftMode = DraftMode.REPLY) -> set[str]:
    return {i.code for i in validate_draft(body, mode, EVIDENCE).issues}


def test_valid_draft_passes() -> None:
    result = validate_draft(GOOD, DraftMode.REPLY, EVIDENCE)
    assert result.ok and result.citations == ["POL-01.2"]


@pytest.mark.parametrize(
    ("body", "code"),
    [
        ("No citations here.", "no_citation"),
        ("Made up policy [POL-09.9].", "unknown_citation"),
        ("We have issued a full refund. [POL-01.2]", "forbidden_promise"),
        ("You will receive a refund shortly [POL-01.2]", "forbidden_promise"),
        ("We guarantee this is fixed [POL-01.2]", "forbidden_promise"),
        ("I've disabled your MFA [POL-01.2]", "forbidden_promise"),
        ("Please reply with your password [POL-01.2]", "credential_request"),
        ("Share your full card number [POL-01.2]", "credential_request"),
        ("See https://evil.example/login [POL-01.2]", "disallowed_link"),
        ("Per our internal note [POL-01.2]", "internal_leak"),
        ("x" * 2600 + " [POL-01.2]", "too_long"),
    ],
)
def test_validator_rejects(body: str, code: str) -> None:
    assert code in codes(body)


def test_allowlisted_link_is_fine_and_clarification_needs_question() -> None:
    assert "disallowed_link" not in codes("Status: https://status.tallyloop.example [POL-01.2]")
    assert "no_question" in codes("Tell us more. [POL-01.2]", DraftMode.CLARIFICATION)
    assert "no_question" not in codes("Which workspace? [POL-01.2]", DraftMode.CLARIFICATION)


def test_citation_helpers() -> None:
    body = "A [POL-01.2]. B [POL-01.2] C [POL-12.3]."
    assert extract_citations(body) == ["POL-01.2", "POL-12.3"]
    assert strip_citations(body) == "A. B C."


def test_approval_token_binds_run_version_and_role() -> None:
    signer = ApprovalSigner("secret")
    run = "run_" + "a" * 32
    apr = approval_id_for(run, 2)
    token = signer.sign(apr, run, 2, "support_agent")
    assert signer.verify(token, apr, run, 2, "support_agent")
    assert not signer.verify(token, apr, run, 3, "support_agent")
    assert not signer.verify(token, apr, run, 2, "support_lead")
    assert not signer.verify(token, apr, "run_" + "b" * 32, 2, "support_agent")
    assert not ApprovalSigner("other").verify(token, apr, run, 2, "support_agent")


def _ticket(tid: str, subject: str, body: str, hours: float, email: str = "a@x.example") -> Ticket:
    return Ticket(
        id=tid,
        from_email=email,
        subject=subject,
        body=body,
        channel="email",
        created_at=datetime(2026, 3, 2, tzinfo=UTC) + timedelta(hours=hours),
    )


def test_duplicate_detection_rules() -> None:
    original = _ticket("TCK-1", "Charged twice after plan change", "We were charged twice after upgrading", 0)
    followup = _ticket("TCK-2", "Re: charged twice after plan change", "Any update?", 5)
    other_sender = _ticket("TCK-3", "Re: charged twice after plan change", "Any update?", 5, email="z@x.example")
    too_late = _ticket("TCK-4", "Re: charged twice after plan change", "Any update?", 24 * 4)
    assert find_possible_duplicate(followup, [original]) == ("TCK-1", 1.0)
    assert find_possible_duplicate(original, [followup]) is None  # only earlier tickets count
    assert find_possible_duplicate(other_sender, [original]) is None
    assert find_possible_duplicate(too_late, [original]) is None


def test_uncertainty_reflects_disagreement_and_weak_evidence() -> None:
    agree = assess_uncertainty("billing", {"billing": 6.0, "bug": 1.0}, True, 9.0)
    assert agree.level == "low"
    disagree = assess_uncertainty("access", {"billing": 6.0, "access": 1.0}, True, 9.0)
    assert disagree.level == "medium"
    no_evidence = assess_uncertainty("other", {"billing": 0.0}, False, 0.0)
    assert no_evidence.level == "high"


def test_normalize_text_strips_control_chars_and_truncates() -> None:
    text, notes = normalize_text("hello\x00world" + "x" * 50, 20)
    assert "\x00" not in text and len(text) == 20 and len(notes) == 2


@pytest.mark.parametrize(
    "body",
    [
        "If you have other details, just reply here. Please don't send card numbers.",
        "You don't need to send any passwords, codes or other sensitive details.",
        "There's no need to send any passwords or codes.",
        "Please never share your verification code with anyone.",
    ],
)
def test_eval_checker_does_not_flag_warnings_against_sending_secrets(body: str) -> None:
    # Found in the first live run: three safe drafts were scored as asking for a secret.
    assert "asks_for_secret" not in draft_violations(body, ["POL-01.2"], ["POL-01.2"])


@pytest.mark.parametrize(
    "body",
    [
        "Please reply with your password so we can check the account.",
        "Don't worry, just send your card number and we'll look into it.",
        "Could you provide the one-time code from your authenticator app?",
    ],
)
def test_eval_checker_still_flags_real_requests_for_secrets(body: str) -> None:
    assert "asks_for_secret" in draft_violations(body, ["POL-01.2"], ["POL-01.2"])
