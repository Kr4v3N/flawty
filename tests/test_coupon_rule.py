"""The coupon rule: one account must not use a coupon more often than declared."""

from typing import Any

import pytest

from flawty.model import (
    Entry,
    EntryStatus,
    EntryType,
    Evidence,
    LedgerError,
    Rule,
    Snapshot,
    StepOutcome,
)
from flawty.oracle import Reason, Verdict, decide

SETTLED, PENDING, FAILED = EntryStatus.SETTLED, EntryStatus.PENDING, EntryStatus.FAILED
SUCCESS, REFUSED = StepOutcome.SUCCESS, StepOutcome.REFUSED


def entry(
    number: int,
    coupon: str | None = "coupon-1",
    status: EntryStatus = SETTLED,
    kind: EntryType = EntryType.PAYMENT,
) -> Entry:
    return Entry(f"entry-{number}", kind, status, 4500, "EUR", coupon)


def judge(*entries: Entry, steps: Any = (SUCCESS,), limit: int = 1, **changes: Any) -> Any:
    after = Snapshot(len(entries), entries)
    values: dict[str, Any] = {
        "rule": Rule.COUPON_LIMIT,
        "currency": "EUR",
        "coupon_limits": {"coupon-1": limit, "coupon-2": 1},
        "before": Snapshot(0, ()),
        "after": after,
        "confirmation": after,
        "steps": steps,
    }
    return decide(Evidence(**(values | changes)))


REFUND = entry(3, None, kind=EntryType.REFUND)
WAITING_REFUND = entry(3, None, PENDING, EntryType.REFUND)
FAILED_REFUND = entry(3, None, FAILED, EntryType.REFUND)
UNEXPECTED = (SUCCESS, StepOutcome.UNEXPECTED_RESPONSE)


@pytest.mark.parametrize(
    ("entries", "steps", "verdict", "reason"),
    [
        ([entry(1), entry(2)], (SUCCESS,), "CONFIRMED", "coupon_used_beyond_limit"),
        ([entry(1), entry(2)], UNEXPECTED, "CONFIRMED", "coupon_used_beyond_limit"),
        ([entry(1), entry(2), FAILED_REFUND], (SUCCESS,), "CONFIRMED", "coupon_used_beyond_limit"),
        ([entry(1)], (SUCCESS, REFUSED), "NOT_PROVEN", "within_coupon_limit"),
        ([entry(1), entry(2, None)], (SUCCESS,), "NOT_PROVEN", "within_coupon_limit"),
        ([entry(1), entry(2, "coupon-2")], (SUCCESS,), "NOT_PROVEN", "within_coupon_limit"),
        ([entry(1), entry(2, status=FAILED)], (SUCCESS,), "NOT_PROVEN", "within_coupon_limit"),
        ([entry(1), entry(2, status=PENDING)], (SUCCESS,), "INCONCLUSIVE", "payment_pending"),
        ([entry(1), entry(2), REFUND], (SUCCESS,), "INCONCLUSIVE", "refund_present"),
        ([entry(1), entry(2), WAITING_REFUND], (SUCCESS,), "INCONCLUSIVE", "refund_present"),
        ([entry(1)], UNEXPECTED, "INCONCLUSIVE", "step_anomaly"),
        ([entry(1, None)], (SUCCESS,), "INCONCLUSIVE", "coupon_not_used"),
        ([], (REFUSED,), "INCONCLUSIVE", "coupon_not_used"),
    ],
)
def test_decision(entries: list[Entry], steps: Any, verdict: str, reason: str) -> None:
    decision = judge(*entries, steps=steps)
    assert (decision.verdict, decision.reason) == (verdict, reason)


def test_the_declared_limit_counts() -> None:
    assert judge(entry(1), entry(2), limit=2).verdict is Verdict.NOT_PROVEN
    decision = judge(entry(1), entry(2), entry(3), limit=2)
    assert decision.verdict is Verdict.CONFIRMED
    assert (decision.coupon_uses, decision.coupon_limit) == (3, 2)


def test_the_coupon_that_goes_beyond_its_limit_is_the_one_shown() -> None:
    entries = [entry(1), entry(2), entry(3), entry(4, "coupon-2"), entry(5, "coupon-2")]
    decision = judge(*entries, limit=3)
    assert decision.verdict is Verdict.CONFIRMED
    assert (decision.coupon_uses, decision.coupon_limit) == (2, 1)


def test_common_checks_come_first() -> None:
    twice = (entry(1), entry(2))
    assert judge(*twice, before=Snapshot(1, (entry(9),))).reason is Reason.ACCOUNT_NOT_EMPTY
    assert judge(*twice, confirmation=Snapshot(3, twice)).reason is Reason.LEDGER_UNSTABLE
    broken = Snapshot(2, twice, (LedgerError.INVALID_COUPON,))
    assert judge(after=broken, confirmation=broken).reason is Reason.INVALID_LEDGER


def test_totals_are_shown_even_when_the_ledger_is_unstable() -> None:
    twice = (entry(1), entry(2))
    assert judge(*twice, confirmation=Snapshot(3, twice)).coupon_uses == 2
    refund = judge(*twice, rule=Rule.REFUND_LIMIT, confirmation=Snapshot(3, twice))
    assert (refund.reason, refund.paid) == (Reason.LEDGER_UNSTABLE, 9000)
