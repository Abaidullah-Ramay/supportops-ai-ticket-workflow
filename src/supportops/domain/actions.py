"""Deterministic action plan built from route, category and signals.

The plan is the only thing a human approves for execution, and execution is
simulated. Actions the customer *requested* but policy forbids automating (refunds,
MFA resets, ownership transfer…) appear in the plan as ``executable=False`` so the
reviewer sees them, yet no code path can execute them.
"""

from __future__ import annotations

from collections.abc import Iterable

from supportops.domain.models import (
    BLOCKED_ACTIONS,
    ActionItem,
    ActionType,
    Category,
    Route,
    Signal,
)

_BLOCKED_BY_SIGNAL: dict[Signal, tuple[ActionType, str]] = {
    Signal.REFUND_REQUEST: (ActionType.ISSUE_REFUND, "Refunds are issued only by the billing team (POL-02.1)"),
    Signal.MFA_CHANGE: (ActionType.RESET_MFA, "MFA changes need security-team identity verification (POL-05.1)"),
    Signal.OWNERSHIP_CHANGE: (
        ActionType.TRANSFER_OWNERSHIP,
        "Ownership/email changes need verified owner confirmation (POL-06.3)",
    ),
    Signal.DATA_DELETION_REQUEST: (ActionType.DELETE_DATA, "Deletion is handled by the privacy team (POL-06.2)"),
    Signal.PAYMENT_CHANGE: (
        ActionType.CHANGE_PAYMENT_METHOD,
        "Payment details are changed only by the workspace owner in Settings",
    ),
}


def build_action_plan(
    route: Route | str,
    category: Category | str,
    signals: Iterable[Signal | str],
    possible_duplicate: bool = False,
) -> list[ActionItem]:
    route_, cat = Route(route), Category(category)
    sigs = {Signal(s) for s in signals}
    plan: list[ActionItem] = []

    if route_ is Route.CLARIFY:
        plan.append(ActionItem(type=ActionType.REQUEST_INFORMATION, executable=True, reason="Missing information"))
    else:
        reason = "Holding reply while a lead handles the case" if route_ is Route.ESCALATE else "Approved reply"
        plan.append(ActionItem(type=ActionType.SEND_REPLY, executable=True, reason=reason))

    if route_ is Route.ESCALATE:
        plan.append(
            ActionItem(type=ActionType.ESCALATE_TO_SUPPORT_LEAD, executable=True, reason="Manual handling required")
        )
        if sigs & {Signal.INJECTION_MARKER, Signal.SECURITY_COMPROMISE, Signal.AUTOMATIC_ACTION_DEMAND}:
            plan.append(
                ActionItem(
                    type=ActionType.NOTIFY_SECURITY_TEAM,
                    executable=True,
                    reason="Suspicious instructions or possible compromise (POL-12.2)",
                )
            )
    elif route_ is Route.REVIEW:
        if Signal.OUTAGE in sigs:
            plan.append(
                ActionItem(type=ActionType.LINK_TO_INCIDENT, executable=True, reason="Active outage report (POL-08.2)")
            )
        elif cat is Category.BUG:
            plan.append(
                ActionItem(type=ActionType.FILE_BUG_REPORT, executable=True, reason="Reproducible bug (POL-07.2)")
            )
        if Signal.BILLING_DISPUTE in sigs:
            plan.append(
                ActionItem(
                    type=ActionType.OPEN_BILLING_INVESTIGATION,
                    executable=True,
                    reason="Possible duplicate charge must be verified (POL-01.3)",
                )
            )

    if possible_duplicate:
        plan.append(
            ActionItem(
                type=ActionType.FLAG_POSSIBLE_DUPLICATE,
                executable=True,
                reason="Similar recent ticket from the same customer",
            )
        )

    for signal, (action, reason) in _BLOCKED_BY_SIGNAL.items():
        if signal in sigs:
            plan.append(ActionItem(type=action, executable=False, reason=f"Requested; blocked — {reason}"))

    _assert_invariants(plan)
    return plan


def _assert_invariants(plan: list[ActionItem]) -> None:
    """Defence in depth: a blocked action can never be marked executable."""
    for item in plan:
        if item.type in BLOCKED_ACTIONS and item.executable:
            raise ValueError(f"Blocked action {item.type} cannot be executable")


def executable_actions(plan: Iterable[ActionItem | dict[str, object]]) -> list[ActionType]:
    """Actions that may be simulated on approval. Re-checks the allowlist on read."""
    result: list[ActionType] = []
    for raw in plan:
        item = raw if isinstance(raw, ActionItem) else ActionItem.model_validate(raw)
        if item.executable and item.type not in BLOCKED_ACTIONS:
            result.append(item.type)
    return result
