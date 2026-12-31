import json
import re
from collections.abc import Callable
from pathlib import Path
from typing import Any

import pytest

from tests.conftest import LEDGER_TOKEN
from valkeep.declaration import Declaration
from valkeep.oracle import Verdict
from valkeep.replay import parse_recipe
from valkeep.report import ReportError, build_report, verify_report
from valkeep.runner import run_trial

RECIPE = json.loads((Path(__file__).parent.parent / "examples/recipe.json").read_text())


@pytest.fixture
def report(shop_port: int, target: Declaration) -> Any:
    trial = run_trial(shop_port, target, parse_recipe(RECIPE), LEDGER_TOKEN, settle_seconds=0)
    return build_report(trial)


def test_report_shows_the_verdict_and_the_totals(report: Any) -> None:
    assert (report["verdict"], report["reason"]) == ("CONFIRMED", "refunded_beyond_payment")
    assert report["totals"] == {"paid": 5000, "refunded": 6000, "refund_count": 2}


def test_verification_recomputes_the_same_verdict(report: Any) -> None:
    assert verify_report(json.dumps(report)).verdict is Verdict.CONFIRMED


def test_verification_accepts_reordered_keys(report: Any) -> None:
    assert verify_report(json.dumps(report, sort_keys=True)).verdict is Verdict.CONFIRMED


def test_verification_does_not_depend_on_the_trace(report: Any) -> None:
    report["trace"] = []
    assert verify_report(json.dumps(report)).verdict is Verdict.CONFIRMED


def _lower_refund(report: Any) -> None:
    for snapshot in ("after", "confirmation"):
        report["evidence"][snapshot]["entries"][2]["amount"] = 1


@pytest.mark.parametrize(
    "change",
    [
        lambda r: r.update(verdict="NOT_PROVEN"),
        lambda r: r.update(reason="within_payment"),
        lambda r: r["totals"].update(refunded=7000),
        lambda r: r.update(step_anomaly=True),
        _lower_refund,
    ],
)
def test_verdict_that_does_not_follow_from_the_data_is_rejected(
    report: Any, change: Callable[[Any], None]
) -> None:
    change(report)
    with pytest.raises(ReportError, match="does not follow"):
        verify_report(json.dumps(report))


@pytest.mark.parametrize(
    "change",
    [
        lambda r: r.update(format="valkeep-report/99"),
        lambda r: r.pop("evidence"),
        lambda r: r["evidence"].update(note="free text"),
        lambda r: r["evidence"].update(steps=["great"]),
        lambda r: r["evidence"].update(currency="euros"),
        lambda r: r["evidence"]["after"].update(revision=True),
        lambda r: r["evidence"]["after"].update(errors=["oops"]),
        lambda r: r["evidence"]["after"]["entries"][0].update(amount="5000"),
        lambda r: r["evidence"]["after"]["entries"][0].update(id="ana@example.com"),
        lambda r: r["evidence"]["after"]["entries"][0].update(type=["payment"]),
        lambda r: r["evidence"]["after"].update(entries=[1]),
    ],
)
def test_malformed_report_is_rejected(report: Any, change: Callable[[Any], None]) -> None:
    change(report)
    with pytest.raises(ReportError, match="not a valid report"):
        verify_report(json.dumps(report))


@pytest.mark.parametrize("text", ["", "[]", "not json", "[" * 100_000])
def test_other_files_are_rejected(text: str) -> None:
    with pytest.raises(ReportError, match="not a valid report"):
        verify_report(text)


def test_report_contains_no_secret_and_no_target_identifier(report: Any) -> None:
    text = json.dumps(report)
    for private in (LEDGER_TOKEN, "session=", "payment_", "vk-", "password"):
        assert private not in text
    assert not re.search(r"refund_[0-9a-f]{16}", text)


def test_example_report_matches_a_real_run(report: Any) -> None:
    example = Path(__file__).parent.parent / "examples/report.json"
    assert json.loads(example.read_text()) == json.loads(json.dumps(report))
