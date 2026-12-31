"""The verdict. Pure and deterministic: same evidence, same decision."""

from collections import Counter
from dataclasses import dataclass
from enum import StrEnum

from flawty.model import Entry, EntryStatus, EntryType, Evidence, Rule, Snapshot, StepOutcome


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
    REFUND_PRESENT = "refund_present"
    COUPON_USED_BEYOND_LIMIT = "coupon_used_beyond_limit"
    PAYMENT_PENDING = "payment_pending"
    COUPON_NOT_USED = "coupon_not_used"
    WITHIN_COUPON_LIMIT = "within_coupon_limit"


@dataclass(frozen=True)
class Decision:
    verdict: Verdict
    reason: Reason
    paid: int = 0
    refunded: int = 0
    refund_count: int = 0
    coupon_uses: int = 0
    coupon_limit: int = 0
    step_anomaly: bool = False


def decide(evidence: Evidence) -> Decision:
    """Apply the checks in order and stop at the first one that matches."""
    snapshots = (evidence.before, evidence.after, evidence.confirmation)
    if not all(_is_valid(snapshot, evidence.currency) for snapshot in snapshots):
        return Decision(Verdict.INCONCLUSIVE, Reason.INVALID_LEDGER)

    anomaly = not evidence.steps or any(
        step not in (StepOutcome.SUCCESS, StepOutcome.REFUSED) for step in evidence.steps
    )
    unusable = None
    if evidence.before.entries:
        unusable = Reason.ACCOUNT_NOT_EMPTY
    elif evidence.after != evidence.confirmation:
        unusable = Reason.LEDGER_UNSTABLE
    rule = _coupon_limit if evidence.rule is Rule.COUPON_LIMIT else _refund_limit
    return rule(evidence, anomaly, unusable)


def _refund_limit(evidence: Evidence, anomaly: bool, unusable: Reason | None) -> Decision:
    payments = _amounts(evidence.after, EntryType.PAYMENT, EntryStatus.SETTLED)
    refunds = _amounts(evidence.after, EntryType.REFUND, EntryStatus.SETTLED)

    def decision(verdict: Verdict, reason: Reason) -> Decision:
        return Decision(
            verdict,
            reason,
            paid=sum(payments),
            refunded=sum(refunds),
            refund_count=len(refunds),
            step_anomaly=anomaly,
        )

    if unusable:
        return decision(Verdict.INCONCLUSIVE, unusable)
    if len(payments) < 1:
        return decision(Verdict.INCONCLUSIVE, Reason.PAYMENT_COUNT)
    if sum(refunds) > sum(payments):
        return decision(Verdict.CONFIRMED, Reason.REFUNDED_BEYOND_PAYMENT)
    if anomaly:
        return decision(Verdict.INCONCLUSIVE, Reason.STEP_ANOMALY)
    if _amounts(evidence.after, EntryType.REFUND, EntryStatus.PENDING):
        return decision(Verdict.INCONCLUSIVE, Reason.REFUND_PENDING)
    return decision(Verdict.NOT_PROVEN, Reason.WITHIN_PAYMENT)


def _coupon_limit(evidence: Evidence, anomaly: bool, unusable: Reason | None) -> Decision:
    limits, entries = evidence.coupon_limits, evidence.after.entries
    uses = Counter(
        entry.coupon
        for entry in entries
        if entry.coupon is not None
        and entry.coupon in limits
        and (entry.type, entry.status) == (EntryType.PAYMENT, EntryStatus.SETTLED)
    )
    # The report shows a single coupon: the one that goes furthest beyond its limit.
    shown = max(uses, key=lambda name: uses[name] - limits[name], default=None)
    count, limit = (uses[shown], limits[shown]) if shown else (0, 0)

    def decision(verdict: Verdict, reason: Reason) -> Decision:
        return Decision(
            verdict, reason, coupon_uses=count, coupon_limit=limit, step_anomaly=anomaly
        )

    if unusable:
        return decision(Verdict.INCONCLUSIVE, unusable)
    # Many shops give a coupon back after a refund, so a second use would prove nothing.
    if any(e.type is EntryType.REFUND and e.status is not EntryStatus.FAILED for e in entries):
        return decision(Verdict.INCONCLUSIVE, Reason.REFUND_PRESENT)
    if count > limit:
        return decision(Verdict.CONFIRMED, Reason.COUPON_USED_BEYOND_LIMIT)
    if anomaly:
        return decision(Verdict.INCONCLUSIVE, Reason.STEP_ANOMALY)
    if _amounts(evidence.after, EntryType.PAYMENT, EntryStatus.PENDING):
        return decision(Verdict.INCONCLUSIVE, Reason.PAYMENT_PENDING)
    if not uses:
        return decision(Verdict.INCONCLUSIVE, Reason.COUPON_NOT_USED)
    return decision(Verdict.NOT_PROVEN, Reason.WITHIN_COUPON_LIMIT)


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
