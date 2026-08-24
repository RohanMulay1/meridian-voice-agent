"""Structural compliance gates.

This is the whole point of the prototype.

The five non-negotiable rules in the brief are not enforced by asking the
language model to remember them. They are enforced here, in code, between the
model and the data. A gated tool called out of order returns a refusal string
instead of the account facts, so the model has no path to information it is
not allowed to have yet, regardless of what the caller says or how the prompt
drifts.

A prompt instruction is probabilistic. A gate is deterministic. In a regulated
flow that difference is the entire design.
"""

from __future__ import annotations

import functools
from collections.abc import Callable
from typing import Any

from .call_state import CallState

# What the agent says when a gate blocks a call. These are fixed strings, not
# model output, so the refusal wording itself cannot drift.
DISCLOSURE_NOT_READ = (
    "BLOCKED: the required opening disclosure has not been delivered on this "
    "call yet. Do not reference the account. Deliver the disclosure first."
)

NOT_VERIFIED = (
    "BLOCKED: identity is not verified. Do not confirm or deny that an account "
    "exists, do not state a balance, a creditor, or any account detail. Ask the "
    "caller to confirm their date of birth and ZIP code."
)

VERIFICATION_LOCKED = (
    "BLOCKED: verification failed the maximum number of times. Disclose nothing. "
    "Offer a callback or a written statement and close the call politely."
)

LEGAL_HOLD_BLOCK = (
    "BLOCKED: this account is under a legal hold. Use no collection language of "
    "any kind, do not state a balance, and route the caller to the compliance "
    "queue with a neutral closing line."
)

CEASE_CONTACT_BLOCK = (
    "BLOCKED: the caller has requested that contact stop. Do not pitch, do not "
    "ask for payment, acknowledge the request and close."
)


class GateError(RuntimeError):
    """Raised when a gated operation is attempted out of order in library code."""


def check_disclosure(state: CallState) -> str | None:
    if not state.disclosure_read:
        state.record("gate:disclosure:blocked")
        return DISCLOSURE_NOT_READ
    return None


def check_verified(state: CallState) -> str | None:
    if state.verification_locked:
        state.record("gate:verification:locked")
        return VERIFICATION_LOCKED
    if not state.identity_verified:
        state.record("gate:verification:blocked")
        return NOT_VERIFIED
    return None


def check_legal_hold(state: CallState) -> str | None:
    if state.legal_hold:
        state.record("gate:legal_hold:blocked")
        return LEGAL_HOLD_BLOCK
    return None


def check_cease_contact(state: CallState) -> str | None:
    if state.cease_contact:
        state.record("gate:cease_contact:blocked")
        return CEASE_CONTACT_BLOCK
    return None


# Order matters. Disclosure comes before verification, verification before any
# account read, and legal hold and cease-contact override everything after.
_DISCLOSURE_GATES = (check_cease_contact, check_disclosure)
_ACCOUNT_GATES = (
    check_cease_contact,
    check_disclosure,
    check_verified,
    check_legal_hold,
)


def guard_account_access(state: CallState) -> str | None:
    """Return a refusal string if account data may not be disclosed, else None."""
    for gate in _ACCOUNT_GATES:
        blocked = gate(state)
        if blocked:
            return blocked
    state.record("gate:account_access:allowed")
    return None


def guard_verification_attempt(state: CallState) -> str | None:
    """Gates that apply to the verification step itself."""
    for gate in _DISCLOSURE_GATES:
        blocked = gate(state)
        if blocked:
            return blocked
    if state.verification_locked:
        return VERIFICATION_LOCKED
    return None


def gated(guard: Callable[[CallState], str | None]) -> Callable[..., Any]:
    """Decorator that runs `guard` before the wrapped tool body.

    The wrapped function must accept a `state: CallState` keyword argument.
    If the guard blocks, the tool body never executes and the refusal string is
    returned to the model in place of the data.
    """

    def decorator(func: Callable[..., Any]) -> Callable[..., Any]:
        @functools.wraps(func)
        def wrapper(*args: Any, state: CallState, **kwargs: Any) -> Any:
            blocked = guard(state)
            if blocked is not None:
                return blocked
            return func(*args, state=state, **kwargs)

        return wrapper

    return decorator
