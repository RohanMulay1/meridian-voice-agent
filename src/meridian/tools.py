"""Gated operations.

These are plain functions with no LiveKit dependency, so the compliance
behaviour can be unit tested without spinning up a call. `agent.py` wraps each
one in a LiveKit function tool.

Every operation that touches account data goes through `guard_account_access`.
Cease contact and escalation deliberately do not, because those must work at
any point in the call including before verification.
"""

from __future__ import annotations

from dataclasses import dataclass

from . import mock_crm
from .call_state import MAX_VERIFICATION_ATTEMPTS, CallState
from .compliance import (
    LEGAL_HOLD_BLOCK,
    guard_account_access,
    guard_verification_attempt,
)
from .mock_crm import LEGAL_HOLD_STATUSES, Account

# Free text is useless to compliance and reporting later, so the disposition is
# chosen from a fixed set rather than written by the model.
DISPOSITION_CODES = {
    "PAYMENT_TAKEN",
    "PLAN_CREATED",
    "PROMISE_TO_PAY",
    "DISPUTE_LOGGED",
    "HARDSHIP_NO_RESOLUTION",
    "CEASE_CONTACT",
    "VERIFICATION_FAILED",
    "LEGAL_HOLD_ROUTED",
    "THIRD_PARTY_CALLER",
    "TRANSFERRED_TO_HUMAN",
    "ZERO_BALANCE",
}


@dataclass
class CallSession:
    """Everything one call needs: the gate state plus the pre-staged record."""

    state: CallState
    account: Account | None = None

    @classmethod
    def for_inbound(cls, caller_phone: str) -> "CallSession":
        """Pre-stage the CRM record on connect, for latency only.

        This does not verify anyone. `state.identity_verified` stays False.
        """
        return cls(state=CallState(), account=mock_crm.lookup_by_phone(caller_phone))


def mark_disclosure_read(session: CallSession) -> None:
    """Called after the fixed disclosure audio has actually been delivered."""
    session.state.disclosure_read = True
    session.state.record("disclosure:read")


def verify_identity(
    session: CallSession, date_of_birth: str, zip_code: str
) -> str:
    """Attempt verification with the two knowledge factors from the script."""
    blocked = guard_verification_attempt(session.state)
    if blocked:
        return blocked

    state = session.state
    state.verification_attempts += 1

    account = session.account
    if account is None or not mock_crm.verify_credentials(
        account, date_of_birth, zip_code
    ):
        if state.verification_attempts >= MAX_VERIFICATION_ATTEMPTS:
            state.verification_locked = True
            state.record("verification:locked")
            return (
                "Verification failed and no attempts remain. Disclose nothing. "
                "Offer a callback and close the call politely."
            )
        state.record("verification:failed")
        return (
            f"Verification did not match. {state.attempts_remaining} attempt "
            "remaining. Ask them to confirm both details once more. Do not say "
            "which one was wrong."
        )

    state.identity_verified = True
    state.account_id = account.account_id
    state.record("verification:passed")

    # Legal hold is checked the moment identity is known, before intent is
    # ever asked, because on these accounts the correct behaviour is to stop.
    if account.is_legal_hold:
        state.legal_hold = True
        state.legal_hold_reason = LEGAL_HOLD_STATUSES[account.status]
        state.record(f"legal_hold:{account.status}")
        return LEGAL_HOLD_BLOCK

    return "Verified. You may now discuss this account with the caller."


def get_account_summary(session: CallSession) -> str:
    """Balance and context. Gated behind disclosure, verification, legal hold."""
    blocked = guard_account_access(session.state)
    if blocked:
        return blocked

    account = session.account
    assert account is not None  # guaranteed by a passed verification

    if account.status == "zero_balance":
        return (
            "This account shows a zero balance and appears already resolved. "
            "Tell the caller that and make no collection attempt of any kind."
        )

    if account.status == "plan_active":
        return (
            f"Balance {account.balance_display} with {account.original_creditor}. "
            f"An active payment plan is on file. Next installment "
            f"${account.next_installment_cents / 100:,.2f} due "
            f"{account.next_installment_due}. Greet this contextually rather "
            "than asking what the call is about."
        )

    return (
        f"Balance {account.balance_display}, original creditor "
        f"{account.original_creditor}. No plan on file."
    )


def create_promise_to_pay(
    session: CallSession, amount_dollars: float, promise_date: str
) -> str:
    """Log a promise to pay. No money moves."""
    blocked = guard_account_access(session.state)
    if blocked:
        return blocked

    assert session.state.account_id is not None
    ref = mock_crm.record_promise_to_pay(
        session.state.account_id, int(round(amount_dollars * 100)), promise_date
    )
    session.state.record(f"ptp:{ref}")
    return (
        f"Promise to pay logged for ${amount_dollars:,.2f} on {promise_date}. "
        "Read the amount and date back to confirm, and be clear that nothing "
        "has been charged today."
    )


def log_dispute(session: CallSession, reason: str) -> str:
    """Flag a dispute and stop collection framing for the rest of the call."""
    blocked = guard_account_access(session.state)
    if blocked:
        return blocked

    assert session.state.account_id is not None
    ref = mock_crm.record_dispute(session.state.account_id, reason)
    session.state.record(f"dispute:{ref}")
    return (
        "Dispute recorded. Do not argue and do not ask for payment again on "
        "this call. Explain at a high level that it will be reviewed."
    )


def request_cease_contact(session: CallSession, scope: str = "this_number") -> str:
    """Honour a stop contact request.

    Deliberately ungated. This has to work at any point in the call, including
    before verification and mid sentence.
    """
    state = session.state
    state.cease_contact = True
    ref = mock_crm.record_cease_contact(state.account_id, scope)
    state.record(f"cease_contact:{ref}")
    return (
        "Cease contact recorded. Stop immediately. Do not finish any pending "
        "payment pitch. Acknowledge briefly and close the call."
    )


def escalate_to_human(session: CallSession, reason: str) -> str:
    """Warm transfer with context. Ungated, and never argued with."""
    session.state.record(f"escalate:{reason}")
    return (
        "Transferring now with full context. Tell the caller you are connecting "
        "them, and do not ask them to repeat anything they already said."
    )


def log_disposition(session: CallSession, code: str, summary: str) -> str:
    """Write the structured call outcome. Called on every path."""
    if code not in DISPOSITION_CODES:
        return (
            f"Invalid disposition code. Choose one of: "
            f"{', '.join(sorted(DISPOSITION_CODES))}."
        )
    session.state.disposition = code
    mock_crm.write_disposition(session.state.account_id, code, summary)
    session.state.record(f"disposition:{code}")
    return "Call documented."
