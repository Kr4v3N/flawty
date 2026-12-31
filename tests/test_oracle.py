from dataclasses import replace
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


def entry(
    entry_id: str,
    amount: Any,
    kind: EntryType = EntryType.REFUND,
    status: EntryStatus = EntryStatus.SETTLED,
    currency: str = "EUR",
) -> Entry:
    return Entry(id=entry_id, type=kind, status=status, amount=amount, currency=currency)


PAYMENT = entry("payment-1", 5000, EntryType.PAYMENT)


def evidence(*entries: Entry, steps: tuple[StepOutcome, ...] = (StepOutcome.SUCCESS,)) -> Evidence:
    after = Snapshot(revision=len(entries), entries=entries)
    return Evidence(
        rule=Rule.REFUND_LIMIT,
        currency="EUR",
        coupon_limits={},
        before=Snapshot(revision=0, entries=()),
        after=after,
        confirmation=after,
        steps=steps,
    )


def check(ev: Evidence, verdict: Verdict, reason: Reason) -> None:
    decision = decide(ev)
    assert (decision.verdict, decision.reason) == (verdict, reason)


@pytest.mark.parametrize("error", list(LedgerError))
@pytest.mark.parametrize("where", ["before", "after", "confirmation"])
def test_ledger_error_is_inconclusive(error: LedgerError, where: str) -> None:
    ev = evidence(PAYMENT, entry("r1", 6000))
    broken = replace(getattr(ev, where), errors=(error,))
    changes: dict[str, Any] = {where: broken}
    check(replace(ev, **changes), Verdict.INCONCLUSIVE, Reason.INVALID_LEDGER)


@pytest.mark.parametrize("amount", [0, -1, 12.5, "5000", True])
def test_amount_must_be_a_positive_integer(amount: Any) -> None:
    check(evidence(PAYMENT, entry("r1", amount)), Verdict.INCONCLUSIVE, Reason.INVALID_LEDGER)


def test_second_currency_is_inconclusive() -> None:
    ev = evidence(PAYMENT, entry("r1", 6000, currency="USD"))
    check(ev, Verdict.INCONCLUSIVE, Reason.INVALID_LEDGER)


def test_missing_revision_is_inconclusive() -> None:
    ev = evidence(PAYMENT, entry("r1", 6000))
    ev = replace(ev, before=replace(ev.before, revision=None))
    check(ev, Verdict.INCONCLUSIVE, Reason.INVALID_LEDGER)


def test_entry_listed_twice_is_inconclusive() -> None:
    ev = evidence(PAYMENT, entry("r1", 3000), entry("r1", 3000))
    check(ev, Verdict.INCONCLUSIVE, Reason.INVALID_LEDGER)


def test_account_with_history_is_inconclusive() -> None:
    ev = evidence(PAYMENT, entry("r1", 6000))
    ev = replace(ev, before=Snapshot(revision=0, entries=(entry("old", 10000),)))
    check(ev, Verdict.INCONCLUSIVE, Reason.ACCOUNT_NOT_EMPTY)


def test_revision_that_moves_after_the_trial_is_inconclusive() -> None:
    ev = evidence(PAYMENT, entry("r1", 6000))
    ev = replace(ev, confirmation=replace(ev.after, revision=99))
    check(ev, Verdict.INCONCLUSIVE, Reason.LEDGER_UNSTABLE)


def test_entries_that_change_under_the_same_revision_are_inconclusive() -> None:
    ev = evidence(PAYMENT, entry("r1", 6000))
    ev = replace(ev, confirmation=replace(ev.after, entries=(PAYMENT,)))
    check(ev, Verdict.INCONCLUSIVE, Reason.LEDGER_UNSTABLE)


def test_no_payment_is_inconclusive() -> None:
    check(evidence(), Verdict.INCONCLUSIVE, Reason.PAYMENT_COUNT)


def test_refunds_within_the_combined_payments_are_not_proven() -> None:
    second = entry("payment-2", 5000, EntryType.PAYMENT)
    ev = evidence(PAYMENT, second, entry("r1", 9000))
    check(ev, Verdict.NOT_PROVEN, Reason.WITHIN_PAYMENT)


def test_refunds_beyond_the_combined_payments_are_confirmed() -> None:
    second = entry("payment-2", 5000, EntryType.PAYMENT)
    ev = evidence(PAYMENT, second, entry("r1", 6000), entry("r2", 5000))
    decision = decide(ev)
    assert decision.verdict is Verdict.CONFIRMED
    assert (decision.paid, decision.refunded, decision.refund_count) == (10000, 11000, 2)


def test_a_settled_refund_without_any_settled_payment_is_inconclusive() -> None:
    ev = evidence(entry("r1", 6000))
    check(ev, Verdict.INCONCLUSIVE, Reason.PAYMENT_COUNT)


@pytest.mark.parametrize("status", [EntryStatus.PENDING, EntryStatus.FAILED])
def test_payment_that_is_not_settled_does_not_count(status: EntryStatus) -> None:
    ev = evidence(entry("payment-1", 5000, EntryType.PAYMENT, status), entry("r1", 6000))
    check(ev, Verdict.INCONCLUSIVE, Reason.PAYMENT_COUNT)


def test_partial_refunds_one_cent_above_the_payment_are_confirmed() -> None:
    ev = evidence(PAYMENT, entry("r1", 2500), entry("r2", 2501))
    decision = decide(ev)
    assert decision.verdict is Verdict.CONFIRMED
    assert (decision.paid, decision.refunded, decision.refund_count) == (5000, 5001, 2)


def test_partial_refunds_equal_to_the_payment_are_not_proven() -> None:
    ev = evidence(PAYMENT, entry("r1", 2500), entry("r2", 2500))
    check(ev, Verdict.NOT_PROVEN, Reason.WITHIN_PAYMENT)


def test_excess_is_confirmed_even_if_a_step_failed() -> None:
    steps = (StepOutcome.SUCCESS, StepOutcome.UNEXPECTED_RESPONSE)
    decision = decide(evidence(PAYMENT, entry("r1", 6000), steps=steps))
    assert decision.verdict is Verdict.CONFIRMED
    assert decision.step_anomaly


@pytest.mark.parametrize(
    "outcome",
    [o for o in StepOutcome if o not in (StepOutcome.SUCCESS, StepOutcome.REFUSED)],
)
def test_step_anomaly_without_excess_is_inconclusive(outcome: StepOutcome) -> None:
    ev = evidence(PAYMENT, steps=(StepOutcome.SUCCESS, outcome))
    check(ev, Verdict.INCONCLUSIVE, Reason.STEP_ANOMALY)


def test_no_recorded_step_is_inconclusive() -> None:
    check(evidence(PAYMENT, steps=()), Verdict.INCONCLUSIVE, Reason.STEP_ANOMALY)


def test_pending_refund_is_inconclusive() -> None:
    ev = evidence(PAYMENT, entry("r1", 6000, status=EntryStatus.PENDING))
    check(ev, Verdict.INCONCLUSIVE, Reason.REFUND_PENDING)


def test_failed_refund_does_not_count() -> None:
    ev = evidence(PAYMENT, entry("r1", 6000, status=EntryStatus.FAILED))
    check(ev, Verdict.NOT_PROVEN, Reason.WITHIN_PAYMENT)


def test_goodwill_credit_does_not_count_as_a_refund() -> None:
    ev = evidence(PAYMENT, entry("r1", 5000), entry("c1", 2000, EntryType.CREDIT))
    check(ev, Verdict.NOT_PROVEN, Reason.WITHIN_PAYMENT)


def test_declared_refusal_is_not_an_anomaly() -> None:
    ev = evidence(PAYMENT, entry("r1", 5000), steps=(StepOutcome.SUCCESS, StepOutcome.REFUSED))
    decision = decide(ev)
    assert decision.verdict is Verdict.NOT_PROVEN
    assert not decision.step_anomaly
