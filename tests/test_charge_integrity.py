from typing import Any

import pytest

from flawty.model import (
    Entry,
    EntryStatus,
    EntryType,
    Evidence,
    Line,
    Rule,
    Snapshot,
    StepOutcome,
)
from flawty.oracle import Reason, Verdict, decide

EMPTY = Snapshot(revision=0, entries=())


def line(product: str = "product-1", unit_price: Any = 5000, quantity: Any = 1) -> Line:
    return Line(product=product, unit_price=unit_price, quantity=quantity)


def payment(
    *lines: Line, entry_id: str = "payment-1", status: EntryStatus = EntryStatus.SETTLED
) -> Entry:
    return Entry(
        id=entry_id,
        type=EntryType.PAYMENT,
        status=status,
        amount=5000,
        currency="EUR",
        lines=lines,
    )


def evidence(
    *settled: Entry,
    catalogue: dict[str, int] | None = None,
    steps: tuple[StepOutcome, ...] = (StepOutcome.SUCCESS,),
) -> Evidence:
    after = Snapshot(revision=len(settled), entries=settled)
    return Evidence(
        rule=Rule.CHARGE_INTEGRITY,
        currency="EUR",
        coupon_limits={},
        before=EMPTY,
        after=after,
        confirmation=after,
        steps=steps,
        catalogue={"product-1": 5000} if catalogue is None else catalogue,
    )


def check(ev: Evidence, verdict: Verdict, reason: Reason) -> None:
    decision = decide(ev)
    assert (decision.verdict, decision.reason) == (verdict, reason)


def test_a_line_priced_below_the_catalogue_is_confirmed() -> None:
    check(
        evidence(payment(line(unit_price=4000))),
        Verdict.CONFIRMED,
        Reason.CHARGED_BELOW_CATALOGUE,
    )


@pytest.mark.parametrize("quantity", [-1, -5])
def test_a_line_with_a_negative_quantity_is_confirmed(quantity: int) -> None:
    check(
        evidence(payment(line(quantity=quantity))),
        Verdict.CONFIRMED,
        Reason.NEGATIVE_QUANTITY,
    )


def test_a_zero_quantity_line_at_the_catalogue_price_is_not_proven() -> None:
    check(evidence(payment(line(quantity=0))), Verdict.NOT_PROVEN, Reason.WITHIN_CHARGE)


def test_a_free_line_with_a_zero_quantity_is_not_an_underpayment() -> None:
    free = line(unit_price=0, quantity=0)
    check(evidence(payment(line(), free)), Verdict.NOT_PROVEN, Reason.WITHIN_CHARGE)


def test_a_negative_line_that_is_not_a_product_is_inconclusive() -> None:
    # Some shops write a voucher this way: one line, not in the catalogue, taken off the order.
    voucher = line(product="product-2", unit_price=500, quantity=-1)
    check(evidence(payment(line(), voucher)), Verdict.INCONCLUSIVE, Reason.MISSING_CATALOGUE)


def test_a_negative_unit_price_is_confirmed() -> None:
    check(
        evidence(payment(line(unit_price=-100))),
        Verdict.CONFIRMED,
        Reason.CHARGED_BELOW_CATALOGUE,
    )


def test_a_line_at_the_catalogue_price_is_not_proven() -> None:
    check(
        evidence(payment(line(unit_price=5000, quantity=2))),
        Verdict.NOT_PROVEN,
        Reason.WITHIN_CHARGE,
    )


def test_an_uncatalogued_line_does_not_hide_a_proven_underpayment() -> None:
    ev = evidence(
        payment(line(unit_price=4000), line(product="product-2", unit_price=5000)),
        catalogue={"product-1": 5000},
    )
    check(ev, Verdict.CONFIRMED, Reason.CHARGED_BELOW_CATALOGUE)


def test_a_settled_payment_without_lines_among_others_is_inconclusive() -> None:
    ev = evidence(payment(line()), payment(entry_id="payment-2"))
    check(ev, Verdict.INCONCLUSIVE, Reason.NO_LINE_DATA)


def test_a_pending_payment_is_inconclusive() -> None:
    ev = evidence(payment(line()), payment(entry_id="payment-2", status=EntryStatus.PENDING))
    check(ev, Verdict.INCONCLUSIVE, Reason.PAYMENT_PENDING)


def test_a_line_above_the_catalogue_price_is_not_proven() -> None:
    check(evidence(payment(line(unit_price=6000))), Verdict.NOT_PROVEN, Reason.WITHIN_CHARGE)


def test_a_settled_payment_without_lines_is_inconclusive() -> None:
    check(evidence(payment()), Verdict.INCONCLUSIVE, Reason.NO_LINE_DATA)


def test_a_product_absent_from_the_catalogue_is_inconclusive() -> None:
    check(evidence(payment(line()), catalogue={}), Verdict.INCONCLUSIVE, Reason.MISSING_CATALOGUE)


@pytest.mark.parametrize("unit_price", [12.5, "5000", True, None])
def test_a_non_integer_unit_price_is_invalid(unit_price: Any) -> None:
    check(
        evidence(payment(line(unit_price=unit_price))), Verdict.INCONCLUSIVE, Reason.INVALID_LEDGER
    )


@pytest.mark.parametrize("quantity", [1.5, "2", True, None])
def test_a_non_integer_quantity_is_invalid(quantity: Any) -> None:
    check(evidence(payment(line(quantity=quantity))), Verdict.INCONCLUSIVE, Reason.INVALID_LEDGER)


def test_money_lost_is_confirmed_even_when_a_step_failed() -> None:
    ev = evidence(payment(line(unit_price=4000)), steps=(StepOutcome.BLOCKED,))
    check(ev, Verdict.CONFIRMED, Reason.CHARGED_BELOW_CATALOGUE)


def test_a_non_empty_account_is_inconclusive_before_the_rule() -> None:
    ev = evidence(payment(line(unit_price=4000)))
    seeded = Evidence(
        rule=ev.rule,
        currency=ev.currency,
        coupon_limits=ev.coupon_limits,
        before=Snapshot(
            revision=0,
            entries=(Entry("payment-0", EntryType.PAYMENT, EntryStatus.SETTLED, 100, "EUR"),),
        ),
        after=ev.after,
        confirmation=ev.confirmation,
        steps=ev.steps,
        catalogue=ev.catalogue,
    )
    check(seeded, Verdict.INCONCLUSIVE, Reason.ACCOUNT_NOT_EMPTY)
