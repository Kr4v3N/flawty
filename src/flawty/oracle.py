"""The verdict. Pure and deterministic: same evidence, same decision."""

from collections import Counter
from dataclasses import dataclass
from enum import StrEnum

from flawty.model import Entry, EntryStatus, EntryType, Evidence, Line, Rule, Snapshot, StepOutcome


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
    NO_LINE_DATA = "no_line_data"
    MISSING_CATALOGUE = "missing_catalogue"
    NEGATIVE_QUANTITY = "negative_quantity"
    CHARGED_BELOW_CATALOGUE = "charged_below_catalogue"
    WITHIN_CHARGE = "within_charge"


@dataclass(frozen=True)
class Decision:
    verdict: Verdict
    reason: Reason
    paid: int = 0
    refunded: int = 0
    refund_count: int = 0
    coupon_uses: int = 0
    coupon_limit: int = 0
    charged: int = 0
    owed: int = 0
    quantity: int = 0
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
    dispatch = {
        Rule.REFUND_LIMIT: _refund_limit,
        Rule.COUPON_LIMIT: _coupon_limit,
        Rule.CHARGE_INTEGRITY: _charge_integrity,
    }
    return dispatch[evidence.rule](evidence, anomaly, unusable)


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


def _charge_integrity(evidence: Evidence, anomaly: bool, unusable: Reason | None) -> Decision:
    catalogue = evidence.catalogue
    payments = [
        entry
        for entry in evidence.after.entries
        if (entry.type, entry.status) == (EntryType.PAYMENT, EntryStatus.SETTLED)
    ]
    lines = [line for payment in payments for line in payment.lines]

    def price(line: Line) -> int | None:
        value = catalogue.get(line.product)
        return value if type(value) is int and value > 0 else None

    def decision(verdict: Verdict, reason: Reason, line: Line | None = None) -> Decision:
        return Decision(
            verdict,
            reason,
            charged=line.unit_price if line else 0,
            owed=(price(line) or 0) if line else 0,
            quantity=line.quantity if line else 0,
            step_anomaly=anomaly,
        )

    if unusable:
        return decision(Verdict.INCONCLUSIVE, unusable)
    # Money distorted is a fact, whatever else is missing: the CONFIRMED checks come first.
    # A negative line outside the catalogue may be a voucher, so it falls to missing_catalogue.
    negative = [line for line in lines if line.quantity < 0 and price(line) is not None]
    if negative:
        return decision(Verdict.CONFIRMED, Reason.NEGATIVE_QUANTITY, negative[0])
    priced = [(line, p) for line in lines if (p := price(line)) is not None]
    under = [(line, p) for line, p in priced if line.quantity > 0 and line.unit_price < p]
    if under:
        worst, _ = min(under, key=lambda pair: pair[0].unit_price - pair[1])
        return decision(Verdict.CONFIRMED, Reason.CHARGED_BELOW_CATALOGUE, worst)
    # Then the abstentions, from the most specific gap to the least.
    if not lines or any(not payment.lines for payment in payments):
        return decision(Verdict.INCONCLUSIVE, Reason.NO_LINE_DATA)
    if len(priced) != len(lines):
        return decision(Verdict.INCONCLUSIVE, Reason.MISSING_CATALOGUE)
    if _amounts(evidence.after, EntryType.PAYMENT, EntryStatus.PENDING):
        return decision(Verdict.INCONCLUSIVE, Reason.PAYMENT_PENDING)
    if anomaly:
        return decision(Verdict.INCONCLUSIVE, Reason.STEP_ANOMALY)
    return decision(Verdict.NOT_PROVEN, Reason.WITHIN_CHARGE)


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
    return (
        type(entry.amount) is int
        and entry.amount > 0
        and entry.currency == currency
        and all(_is_valid_line(line) for line in entry.lines)
    )


def _is_valid_line(line: Line) -> bool:
    # A negative unit price is valid data: it is the sharpest form of underpayment.
    return (
        isinstance(line.product, str)
        and type(line.unit_price) is int
        and type(line.quantity) is int
    )


def _amounts(snapshot: Snapshot, kind: EntryType, status: EntryStatus) -> list[int]:
    return [e.amount for e in snapshot.entries if e.type is kind and e.status is status]
