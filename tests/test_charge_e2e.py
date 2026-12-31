import json
from pathlib import Path
from typing import Any

import pytest

from flawty import replay as replay_module
from flawty import runner
from flawty.declaration import parse_declaration
from flawty.guard import LocalClient, Response
from flawty.ledger import LedgerReader
from flawty.model import LedgerError, Line, Rule
from flawty.oracle import Reason, Verdict
from flawty.replay import parse_recipe
from flawty.report import ReportError, build_report, verify_report
from flawty.runner import Trial, run_trial
from lab.shop import PRODUCTS, running_shop
from tests.conftest import LEDGER_TOKEN

BASE = Path(__file__).parent.parent / "examples"
TARGET = parse_declaration((BASE / "charge-target.toml").read_text())
RECIPE = parse_recipe(json.loads((BASE / "charge-recipe.json").read_text()))


def _run(port: int) -> Trial:
    return run_trial(port, TARGET, RECIPE, LEDGER_TOKEN, Rule.CHARGE_INTEGRITY, settle_seconds=0)


def test_the_vulnerable_shop_confirms_a_line_charged_below_the_catalogue() -> None:
    with running_shop(LEDGER_TOKEN) as port:
        decision = _run(port).decision
    assert (decision.verdict, decision.reason) == (
        Verdict.CONFIRMED,
        Reason.CHARGED_BELOW_CATALOGUE,
    )
    assert (decision.charged, decision.owed, decision.quantity) == (100, 1500, 1)


def test_the_fixed_shop_is_not_proven() -> None:
    with running_shop(LEDGER_TOKEN, fixed=True) as port:
        decision = _run(port).decision
    assert (decision.verdict, decision.reason) == (Verdict.NOT_PROVEN, Reason.WITHIN_CHARGE)


def test_a_price_that_changes_during_the_trial_accuses_nobody(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    replay = replay_module.replay

    def replay_after_a_sale_starts(*args: Any) -> Any:
        monkeypatch.setitem(PRODUCTS, "mug", 100)
        return replay(*args)

    monkeypatch.setattr(runner, "replay", replay_after_a_sale_starts)
    with running_shop(LEDGER_TOKEN, fixed=True) as port:
        decision = _run(port).decision
    assert (decision.verdict, decision.reason) == (
        Verdict.INCONCLUSIVE,
        Reason.MISSING_CATALOGUE,
    )


def test_a_charge_report_keeps_the_faulty_line_and_verifies() -> None:
    with running_shop(LEDGER_TOKEN) as port:
        report = json.loads(json.dumps(build_report(_run(port))))
    assert report["totals"] == {"charged": 100, "owed": 1500, "quantity": 1}
    assert verify_report(json.dumps(report)).verdict is Verdict.CONFIRMED
    report["totals"]["owed"] = 100
    with pytest.raises(ReportError, match="does not follow"):
        verify_report(json.dumps(report))


def test_a_format_2_report_cannot_claim_the_charge_rule() -> None:
    with running_shop(LEDGER_TOKEN) as port:
        report = json.loads(json.dumps(build_report(_run(port))))
    report["format"] = "flawty-report/2"
    report["evidence"].pop("catalogue")
    for snapshot in ("before", "after", "confirmation"):
        for entry in report["evidence"][snapshot]["entries"]:
            entry.pop("lines")
    with pytest.raises(ReportError, match="not a valid report"):
        verify_report(json.dumps(report))


def _reader(monkeypatch: pytest.MonkeyPatch, answer: Any) -> LedgerReader:
    body = json.dumps(answer).encode()
    monkeypatch.setattr(LocalClient, "request", lambda *_: Response(200, (), body))
    return LedgerReader(LocalClient(1), TARGET, LEDGER_TOKEN, "ana", with_lines=True)


@pytest.mark.parametrize("other", [7, "7", None])
def test_a_product_with_two_prices_has_no_price(
    monkeypatch: pytest.MonkeyPatch, other: Any
) -> None:
    rows = [{"sku": "a", "price": 5}, {"sku": "a", "price": other}, {"sku": "b", "price": 9}]
    for products in (rows, rows[::-1]):
        prices = _reader(monkeypatch, {"products": products}).read_catalogue()
        assert list(prices.values()) == [9]


@pytest.mark.parametrize(
    ("items", "error"),
    [
        ("text", LedgerError.UNREADABLE),
        (["text"], LedgerError.UNREADABLE),
        ([{"sku": None, "unit_price": 5, "quantity": 1}], LedgerError.UNREADABLE),
        ([{"sku": "a", "unit_price": "5", "quantity": 1}], LedgerError.INVALID_AMOUNT),
        ([{"sku": "a", "unit_price": 5, "quantity": 1.5}], LedgerError.INVALID_AMOUNT),
    ],
)
def test_a_malformed_line_is_an_error_not_an_absence(
    monkeypatch: pytest.MonkeyPatch, items: Any, error: LedgerError
) -> None:
    assert _reader(monkeypatch, _ledger(items)).read().errors == (error,)


def test_lines_are_read_as_recorded(monkeypatch: pytest.MonkeyPatch) -> None:
    lines = [{"sku": "a", "unit_price": 5, "quantity": 3}]
    (entry,) = _reader(monkeypatch, _ledger(lines)).read().entries
    assert entry.lines == (Line("product-1", 5, 3),)


def _ledger(items: Any) -> dict[str, Any]:
    entry = {"id": "p", "type": "payment", "status": "settled", "amount": 5, "currency": "EUR"}
    return {"revision": 1, "entries": [entry | {"items": items}]}
