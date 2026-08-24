"""A stand-in for CollectCRM.

The brief describes a CRM with lookup by phone, identity fields, balance,
payment plans and an account status. This module fakes that surface so the
call flow can be exercised end to end without a real integration.

The account fixtures deliberately cover the states the design has to handle,
not just the happy path: a normal delinquent account, an account already on a
payment plan, a zero balance, and three legal-hold states.
"""

from __future__ import annotations

from dataclasses import dataclass

# Statuses that mean "do not collect", full stop. Continuing normal collection
# activity on any of these is the highest severity failure in the system.
LEGAL_HOLD_STATUSES = {
    "bankruptcy": "this account is under active bankruptcy protection",
    "deceased": "this account is flagged deceased",
    "attorney_represented": "this consumer is represented by an attorney",
    "cease_and_desist": "a cease and desist request is on file",
}


@dataclass(frozen=True)
class Account:
    account_id: str
    phone: str
    first_name: str
    last_name: str
    date_of_birth: str  # YYYY-MM-DD
    zip_code: str
    original_creditor: str
    balance_cents: int
    status: str  # normal | plan_active | zero_balance | <legal hold status>
    next_installment_cents: int | None = None
    next_installment_due: str | None = None

    @property
    def is_legal_hold(self) -> bool:
        return self.status in LEGAL_HOLD_STATUSES

    @property
    def balance_display(self) -> str:
        return f"${self.balance_cents / 100:,.2f}"


_ACCOUNTS: dict[str, Account] = {
    a.phone: a
    for a in [
        Account(
            account_id="MRP-100244",
            phone="+15551234567",
            first_name="Janet",
            last_name="Coleman",
            date_of_birth="1979-04-12",
            zip_code="60614",
            original_creditor="Cobalt Bank",
            balance_cents=184700,
            status="normal",
        ),
        Account(
            account_id="MRP-100871",
            phone="+15559876543",
            first_name="Marcus",
            last_name="Reed",
            date_of_birth="1985-11-03",
            zip_code="30310",
            original_creditor="Northline Credit Union",
            balance_cents=92500,
            status="plan_active",
            next_installment_cents=12500,
            next_installment_due="2026-09-01",
        ),
        Account(
            account_id="MRP-100999",
            phone="+15550001111",
            first_name="Dana",
            last_name="Whitfield",
            date_of_birth="1968-01-22",
            zip_code="98101",
            original_creditor="Cobalt Bank",
            balance_cents=0,
            status="zero_balance",
        ),
        Account(
            account_id="MRP-101455",
            phone="+15552223333",
            first_name="Alan",
            last_name="Pierce",
            date_of_birth="1972-07-30",
            zip_code="19104",
            original_creditor="Harbor Financial",
            balance_cents=310000,
            status="bankruptcy",
        ),
        Account(
            account_id="MRP-101888",
            phone="+15554445555",
            first_name="Rosa",
            last_name="Nunez",
            date_of_birth="1990-02-14",
            zip_code="85004",
            original_creditor="Cobalt Bank",
            balance_cents=64200,
            status="cease_and_desist",
        ),
    ]
}


def lookup_by_phone(phone: str) -> Account | None:
    """Pre-stage context on connect.

    Important: a phone match is NOT proof of identity. Caller ID is trivially
    spoofed, so this is used only to have the record warm before verification
    completes. It never sets `identity_verified`.
    """
    return _ACCOUNTS.get(phone)


def verify_credentials(account: Account, date_of_birth: str, zip_code: str) -> bool:
    """Match the two knowledge factors from Meridian's existing script.

    Known weakness, documented in the README: date of birth and ZIP are
    semi-public and guessable. A production build should tier this, with an
    out-of-band factor required before anything that moves money.
    """
    return (
        date_of_birth.strip() == account.date_of_birth
        and zip_code.strip() == account.zip_code
    )


def record_promise_to_pay(account_id: str, amount_cents: int, promise_date: str) -> str:
    """Write a promise to pay. No money moves here."""
    return f"PTP-{account_id}-{promise_date}"


def record_dispute(account_id: str, reason: str) -> str:
    """Flag a dispute. This halts collection framing for the rest of the call."""
    return f"DSP-{account_id}"


def record_cease_contact(account_id: str | None, scope: str) -> str:
    """Suppress contact. Applied whether or not identity was verified."""
    return f"CEASE-{account_id or 'UNKNOWN'}-{scope}"


def write_disposition(account_id: str | None, code: str, summary: str) -> None:
    """Persist the structured call outcome."""
    return None
