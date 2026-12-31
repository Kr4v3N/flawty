"""The verdict. Pure and deterministic: same evidence, same decision."""

from dataclasses import dataclass
from enum import StrEnum

from valkeep.model import Entry, EntryStatus, EntryType, Evidence, Snapshot, StepOutcome


class Verdict(StrEnum):
    CONFIRMED = "CONFIRMED"
    NOT_PROVEN = "NOT_PROVEN"
    INCONCLUSIVE = "INCONCLUSIVE"


class Reason(StrEnum):
    INVALID_LEDGER = "invalid_ledger"
    ACCOUNT_NOT_EMPTY = "account_not_empty"
    LEDGER_UNSTABLE = "ledger_unstable"
    PAYMENT_COUNT = "payment_count"
    REFUNDED_BEYOND_PAYMENT = "refunded_beyond_payment"
    STEP_ANOMALY = "step_anomaly"
    REFUND_PENDING = "refund_pending"
    WITHIN_PAYMENT = "within_payment"


@dataclass(frozen=True)
class Decision:
    verdict: Verdict
    reason: Reason
    paid: int = 0
    refunded: int = 0
    refund_count: int = 0
    step_anomaly: bool = False


def decide(evidence: Evidence) -> Decision:
    """Apply the checks in order and stop at the first one that matches."""
    snapshots = (evidence.before, evidence.after, evidence.confirmation)
    if not all(_is_valid(snapshot, evidence.currency) for snapshot in snapshots):
        return Decision(Verdict.INCONCLUSIVE, Reason.INVALID_LEDGER)

    anomaly = not evidence.steps or any(
        step not in (StepOutcome.SUCCESS, StepOutcome.REFUSED) for step in evidence.steps
    )
    payments = _amounts(evidence.after, EntryType.PAYMENT, EntryStatus.SETTLED)
    refunds = _amounts(evidence.after, EntryType.REFUND, EntryStatus.SETTLED)

    def decision(verdict: Verdict, reason: Reason) -> Decision:
        return Decision(verdict, reason, sum(payments), sum(refunds), len(refunds), anomaly)

    if evidence.before.entries:
        return decision(Verdict.INCONCLUSIVE, Reason.ACCOUNT_NOT_EMPTY)
    if evidence.after != evidence.confirmation:
        return decision(Verdict.INCONCLUSIVE, Reason.LEDGER_UNSTABLE)
    if len(payments) != 1:
        return decision(Verdict.INCONCLUSIVE, Reason.PAYMENT_COUNT)
    if sum(refunds) > payments[0]:
        return decision(Verdict.CONFIRMED, Reason.REFUNDED_BEYOND_PAYMENT)
    if anomaly:
        return decision(Verdict.INCONCLUSIVE, Reason.STEP_ANOMALY)
    if _amounts(evidence.after, EntryType.REFUND, EntryStatus.PENDING):
        return decision(Verdict.INCONCLUSIVE, Reason.REFUND_PENDING)
    return decision(Verdict.NOT_PROVEN, Reason.WITHIN_PAYMENT)


def _is_valid(snapshot: Snapshot, currency: str) -> bool:
    ids = {entry.id for entry in snapshot.entries}
    return (
        not snapshot.errors
        and snapshot.revision is not None
        and len(ids) == len(snapshot.entries)
        and all(_is_valid_entry(entry, currency) for entry in snapshot.entries)
    )


def _is_valid_entry(entry: Entry, currency: str) -> bool:
    # type() rather than isinstance(): True is an int in Python.
    return type(entry.amount) is int and entry.amount > 0 and entry.currency == currency


def _amounts(snapshot: Snapshot, kind: EntryType, status: EntryStatus) -> list[int]:
    return [e.amount for e in snapshot.entries if e.type is kind and e.status is status]
