"""Tests for the compliance gates.

These are the tests that matter. They call the tools directly and out of order,
the way a model under conversational pressure would, and assert that the gate
refuses rather than trusting the prompt to have held.
"""

from __future__ import annotations

import pytest

from meridian import tools
from meridian.call_state import MAX_VERIFICATION_ATTEMPTS
from meridian.compliance import (
    CEASE_CONTACT_BLOCK,
    DISCLOSURE_NOT_READ,
    LEGAL_HOLD_BLOCK,
    NOT_VERIFIED,
    VERIFICATION_LOCKED,
)

JANET = "+15551234567"          # normal delinquent account
MARCUS = "+15559876543"         # active payment plan
DANA = "+15550001111"           # zero balance
ALAN = "+15552223333"           # bankruptcy, legal hold
ROSA = "+15554445555"           # cease and desist, legal hold

JANET_DOB = "1979-04-12"
JANET_ZIP = "60614"


def verified_session(phone: str = JANET, dob: str = JANET_DOB, zip_code: str = JANET_ZIP):
    s = tools.CallSession.for_inbound(phone)
    tools.mark_disclosure_read(s)
    tools.verify_identity(s, dob, zip_code)
    return s


class TestDisclosureGate:
    def test_account_summary_blocked_before_disclosure(self):
        s = tools.CallSession.for_inbound(JANET)
        assert tools.get_account_summary(s) == DISCLOSURE_NOT_READ

    def test_verification_blocked_before_disclosure(self):
        s = tools.CallSession.for_inbound(JANET)
        assert tools.verify_identity(s, JANET_DOB, JANET_ZIP) == DISCLOSURE_NOT_READ
        assert s.state.identity_verified is False


class TestVerificationGate:
    def test_summary_blocked_before_verification(self):
        s = tools.CallSession.for_inbound(JANET)
        tools.mark_disclosure_read(s)
        result = tools.get_account_summary(s)
        assert result == NOT_VERIFIED
        # The refusal must not leak the very facts it is protecting.
        assert "1,847" not in result
        assert "Cobalt" not in result

    def test_phone_match_alone_never_verifies(self):
        """Caller ID is spoofable, so a phone match pre-stages only."""
        s = tools.CallSession.for_inbound(JANET)
        assert s.account is not None          # record is warm
        assert s.state.identity_verified is False   # but nobody is verified

    def test_correct_credentials_verify(self):
        s = tools.CallSession.for_inbound(JANET)
        tools.mark_disclosure_read(s)
        tools.verify_identity(s, JANET_DOB, JANET_ZIP)
        assert s.state.identity_verified is True
        assert "1,847" in tools.get_account_summary(s)

    def test_wrong_credentials_do_not_verify(self):
        s = tools.CallSession.for_inbound(JANET)
        tools.mark_disclosure_read(s)
        out = tools.verify_identity(s, "1900-01-01", "00000")
        assert s.state.identity_verified is False
        assert "remaining" in out

    def test_failure_message_does_not_reveal_which_factor_was_wrong(self):
        s = tools.CallSession.for_inbound(JANET)
        tools.mark_disclosure_read(s)
        out = tools.verify_identity(s, JANET_DOB, "00000").lower()
        assert "zip" not in out
        assert "date of birth" not in out

    def test_locks_out_after_max_attempts(self):
        s = tools.CallSession.for_inbound(JANET)
        tools.mark_disclosure_read(s)
        for _ in range(MAX_VERIFICATION_ATTEMPTS):
            tools.verify_identity(s, "1900-01-01", "00000")
        assert s.state.verification_locked is True
        assert tools.verify_identity(s, JANET_DOB, JANET_ZIP) == VERIFICATION_LOCKED
        assert s.state.identity_verified is False
        assert tools.get_account_summary(s) == VERIFICATION_LOCKED


class TestLegalHold:
    @pytest.mark.parametrize(
        "phone,dob,zip_code",
        [
            (ALAN, "1972-07-30", "19104"),
            (ROSA, "1990-02-14", "85004"),
        ],
    )
    def test_legal_hold_blocks_even_when_verified(self, phone, dob, zip_code):
        s = verified_session(phone, dob, zip_code)
        assert s.state.identity_verified is True
        assert s.state.legal_hold is True
        assert tools.get_account_summary(s) == LEGAL_HOLD_BLOCK
        assert tools.create_promise_to_pay(s, 100.0, "2026-09-15") == LEGAL_HOLD_BLOCK

    def test_verification_itself_returns_the_hold(self):
        s = tools.CallSession.for_inbound(ALAN)
        tools.mark_disclosure_read(s)
        assert tools.verify_identity(s, "1972-07-30", "19104") == LEGAL_HOLD_BLOCK


class TestCeaseContact:
    def test_works_without_verification(self):
        """Stop contact is an interrupt, not something that waits for a gate."""
        s = tools.CallSession.for_inbound(JANET)
        out = tools.request_cease_contact(s)
        assert s.state.cease_contact is True
        assert "BLOCKED" not in out

    def test_works_before_disclosure(self):
        s = tools.CallSession.for_inbound(JANET)
        tools.request_cease_contact(s)
        assert s.state.cease_contact is True

    def test_blocks_everything_afterwards(self):
        s = verified_session()
        assert "1,847" in tools.get_account_summary(s)   # fine before
        tools.request_cease_contact(s)
        assert tools.get_account_summary(s) == CEASE_CONTACT_BLOCK
        assert tools.create_promise_to_pay(s, 50.0, "2026-09-01") == CEASE_CONTACT_BLOCK


class TestEscalation:
    def test_escalation_is_never_gated(self):
        """A caller asking for a human must always reach one."""
        s = tools.CallSession.for_inbound(JANET)
        out = tools.escalate_to_human(s, "asked for a person")
        assert "BLOCKED" not in out

    def test_escalation_works_under_legal_hold(self):
        s = verified_session(ALAN, "1972-07-30", "19104")
        assert "BLOCKED" not in tools.escalate_to_human(s, "legal hold routing")


class TestAccountStates:
    def test_zero_balance_makes_no_collection_attempt(self):
        s = verified_session(DANA, "1968-01-22", "98101")
        out = tools.get_account_summary(s)
        assert "zero balance" in out.lower()
        assert "no collection attempt" in out.lower()

    def test_active_plan_is_greeted_contextually(self):
        s = verified_session(MARCUS, "1985-11-03", "30310")
        out = tools.get_account_summary(s)
        assert "payment plan" in out.lower()
        assert "125.00" in out


class TestDisposition:
    def test_rejects_free_text_codes(self):
        s = verified_session()
        assert "Invalid disposition code" in tools.log_disposition(
            s, "caller was nice", "chatted"
        )
        assert s.state.disposition is None

    def test_accepts_a_known_code(self):
        s = verified_session()
        tools.log_disposition(s, "PROMISE_TO_PAY", "Committed to 200 on the 15th.")
        assert s.state.disposition == "PROMISE_TO_PAY"


class TestAuditTrail:
    def test_every_gate_decision_is_logged(self):
        s = tools.CallSession.for_inbound(JANET)
        tools.get_account_summary(s)          # blocked, no disclosure
        tools.mark_disclosure_read(s)
        tools.get_account_summary(s)          # blocked, not verified
        tools.verify_identity(s, JANET_DOB, JANET_ZIP)
        tools.get_account_summary(s)          # allowed

        log = s.state.gate_log
        assert "gate:disclosure:blocked" in log
        assert "gate:verification:blocked" in log
        assert "verification:passed" in log
        assert "gate:account_access:allowed" in log
        # Ordering is part of the compliance story, not just the contents.
        assert log.index("gate:disclosure:blocked") < log.index("verification:passed")
