"""Data the oracle reasons about. Pure: no network, no files, no clock."""

from collections.abc import Mapping
from dataclasses import dataclass, field
from enum import StrEnum


class Rule(StrEnum):
    REFUND_LIMIT = "refund_limit"
    COUPON_LIMIT = "coupon_limit"
    CHARGE_INTEGRITY = "charge_integrity"


class EntryType(StrEnum):
    PAYMENT = "payment"
    REFUND = "refund"
    CREDIT = "credit"
    """Store credit, cashback or goodwill gesture. Never counted as a refund."""


class EntryStatus(StrEnum):
    SETTLED = "settled"
    PENDING = "pending"
    FAILED = "failed"


class LedgerError(StrEnum):
    """Why a ledger could not be read. Closed list, so reports carry no free text."""

    UNREADABLE = "unreadable"
    INVALID_AMOUNT = "invalid_amount"
    UNKNOWN_TYPE = "unknown_type"
    UNKNOWN_STATUS = "unknown_status"
    WRONG_CURRENCY = "wrong_currency"
    INVALID_COUPON = "invalid_coupon"
    MISSING_REVISION = "missing_revision"


class StepOutcome(StrEnum):
    SUCCESS = "success"
    REFUSED = "refused"
    """The target answered with a refusal the recipe declared."""
    UNEXPECTED_RESPONSE = "unexpected_response"
    CAPTURE_MISSING = "capture_missing"
    TOKEN_UNHANDLED = "token_unhandled"  # noqa: S105
    SESSION_UNAVAILABLE = "session_unavailable"
    """A separate login for a simultaneous step failed or did not open a distinct session."""
    NO_RESPONSE = "no_response"
    BLOCKED = "blocked"
    """The network guard refused to send the request."""


@dataclass(frozen=True)
class Line:
    """One order line of a settled payment, for the charge-integrity rule."""

    product: str
    """Neutral name of a declared product, keyed into the catalogue."""
    unit_price: int
    """Minor units the order recorded for one unit. A negative one is read, and is a flaw."""
    quantity: int
    """Units ordered. A sound order never lists fewer than zero."""


@dataclass(frozen=True)
class Entry:
    id: str
    type: EntryType
    status: EntryStatus
    amount: int
    """Minor units, always positive."""
    currency: str
    coupon: str | None = None
    """Neutral name of a declared coupon."""
    lines: tuple[Line, ...] = ()
    """Order lines, only on a settled payment the charge-integrity rule reads."""


@dataclass(frozen=True)
class Snapshot:
    revision: int | None
    entries: tuple[Entry, ...]
    errors: tuple[LedgerError, ...] = ()


@dataclass(frozen=True)
class Evidence:
    """Everything the oracle uses, and nothing else."""

    rule: Rule
    currency: str
    coupon_limits: Mapping[str, int]
    """How many payments of the account may use each coupon."""
    before: Snapshot
    after: Snapshot
    confirmation: Snapshot
    """Second reading after the trial, to detect a ledger that is still moving."""
    steps: tuple[StepOutcome, ...]
    catalogue: Mapping[str, int] = field(default_factory=dict)
    """Authoritative unit price per product, read apart from the order.

    Only the prices that were the same before and after the steps."""
