"""Per-call state.

This object is the compliance record for a single call. The gates in
`compliance.py` read it, and nothing else is allowed to hand out account
data until the flags here say it is permitted.

It is deliberately a plain dataclass with no LLM involvement. The model
cannot set these flags by talking about them.
"""

from __future__ import annotations

from dataclasses import dataclass, field

MAX_VERIFICATION_ATTEMPTS = 2


@dataclass
class CallState:
    """Mutable state for one inbound call."""

    # Compliance gates. Both must be True before any account fact is disclosed.
    disclosure_read: bool = False
    identity_verified: bool = False

    # Verification tracking.
    verification_attempts: int = 0
    verification_locked: bool = False

    # Account context, only populated after successful verification.
    account_id: str | None = None
    legal_hold: bool = False
    legal_hold_reason: str | None = None

    # Cease-contact is an immediate interrupt, honoured regardless of
    # verification state. Once set, no further collection activity happens.
    cease_contact: bool = False

    # Audit trail of every gate decision, for post-call review.
    gate_log: list[str] = field(default_factory=list)

    # Final disposition code, chosen from a fixed set rather than free text.
    disposition: str | None = None

    @property
    def attempts_remaining(self) -> int:
        return max(0, MAX_VERIFICATION_ATTEMPTS - self.verification_attempts)

    @property
    def may_disclose_account_data(self) -> bool:
        """The single source of truth for whether account facts can be spoken."""
        return (
            self.disclosure_read
            and self.identity_verified
            and not self.legal_hold
            and not self.cease_contact
        )

    def record(self, event: str) -> None:
        self.gate_log.append(event)
