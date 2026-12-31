"""Writes reports and checks them offline.

A report has two parts. `evidence` is exactly what the oracle used. `trace` is
there for the reader: it is masked and verification ignores it.
"""

import json
import re
from collections.abc import Mapping
from dataclasses import asdict
from typing import Any

from flawty.model import (
    Entry,
    EntryStatus,
    EntryType,
    Evidence,
    LedgerError,
    Line,
    Rule,
    Snapshot,
    StepOutcome,
)
from flawty.oracle import Decision, decide
from flawty.runner import Trial

FORMAT = "flawty-report/3"
KNOWN_FORMATS = {"flawty-report/2", FORMAT}
COUPON = r"coupon-[0-9]{1,9}"
PRODUCT = r"product-[0-9]{1,9}"


class ReportError(Exception):
    """The report is malformed, or its verdict does not follow from its data."""


def build_report(trial: Trial) -> dict[str, Any]:
    return {
        "format": FORMAT,
        **_conclusion(trial.evidence.rule, trial.decision),
        "evidence": asdict(trial.evidence),
        "trace": [asdict(exchange) for exchange in trial.trace],
    }


def verify_report(text: str) -> Decision:
    """Recompute the verdict from the evidence and compare it with the report."""
    try:
        report = json.loads(text)
        version = report["format"]
        if version not in KNOWN_FORMATS:
            raise ValueError("unknown format")
        evidence = _evidence(report["evidence"], version)
    except (ValueError, TypeError, KeyError, RecursionError) as error:
        raise ReportError(f"not a valid report ({type(error).__name__})") from None
    decision = decide(evidence)
    expected = _conclusion(evidence.rule, decision)
    # Compared as text because True equals 1 in Python.
    found = json.dumps({key: report.get(key) for key in expected}, sort_keys=True)
    if found != json.dumps(expected, sort_keys=True):
        raise ReportError(
            f"the verdict does not follow from the data, which gives {decision.verdict}"
        )
    return decision


def _conclusion(rule: Rule, decision: Decision) -> dict[str, Any]:
    if rule is Rule.COUPON_LIMIT:
        totals = {"coupon_uses": decision.coupon_uses, "coupon_limit": decision.coupon_limit}
    elif rule is Rule.CHARGE_INTEGRITY:
        totals = {
            "charged": decision.charged,
            "owed": decision.owed,
            "quantity": decision.quantity,
        }
    else:
        totals = {
            "paid": decision.paid,
            "refunded": decision.refunded,
            "refund_count": decision.refund_count,
        }
    return {
        "rule": rule,
        "verdict": decision.verdict,
        "reason": decision.reason,
        "totals": totals,
        "step_anomaly": decision.step_anomaly,
    }


def _evidence(data: Any, version: str) -> Evidence:
    keys = {"rule", "currency", "coupon_limits", "before", "after", "confirmation", "steps"}
    has_charge = version == FORMAT
    _expect_keys(data, keys | {"catalogue"} if has_charge else keys)
    rule = Rule(data["rule"])
    if rule is Rule.CHARGE_INTEGRITY and not has_charge:
        raise ValueError("this format has no charge rule")
    return Evidence(
        rule=rule,
        currency=_match(data["currency"], r"[A-Z]{3}"),
        coupon_limits=_coupon_limits(data["coupon_limits"]),
        before=_snapshot(data["before"], has_charge),
        after=_snapshot(data["after"], has_charge),
        confirmation=_snapshot(data["confirmation"], has_charge),
        steps=tuple(StepOutcome(step) for step in _list(data["steps"])),
        catalogue=_catalogue(data["catalogue"]) if has_charge else {},
    )


def _catalogue(data: Any) -> dict[str, int]:
    if not isinstance(data, Mapping):
        raise ValueError("unexpected catalogue")
    return {_match(name, PRODUCT): _integer(price) for name, price in data.items()}


def _coupon_limits(data: Any) -> dict[str, int]:
    if not isinstance(data, Mapping) or any(_integer(limit) < 1 for limit in data.values()):
        raise ValueError("unexpected limits")
    return {_match(name, COUPON): limit for name, limit in data.items()}


def _snapshot(data: Any, has_charge: bool) -> Snapshot:
    _expect_keys(data, {"revision", "entries", "errors"})
    revision = data["revision"]
    return Snapshot(
        revision=None if revision is None else _integer(revision),
        entries=tuple(_entry(entry, has_charge) for entry in _list(data["entries"])),
        errors=tuple(LedgerError(error) for error in _list(data["errors"])),
    )


def _entry(data: Any, has_charge: bool) -> Entry:
    keys = {"id", "type", "status", "amount", "currency", "coupon"}
    _expect_keys(data, keys | {"lines"} if has_charge else keys)
    return Entry(
        id=_match(data["id"], r"entry-[0-9]{1,9}"),
        type=EntryType(data["type"]),
        status=EntryStatus(data["status"]),
        amount=_integer(data["amount"]),
        currency=_match(data["currency"], r"[A-Z]{3}"),
        coupon=None if data["coupon"] is None else _match(data["coupon"], COUPON),
        lines=tuple(_line(entry) for entry in _list(data["lines"])) if has_charge else (),
    )


def _line(data: Any) -> Line:
    _expect_keys(data, {"product", "unit_price", "quantity"})
    return Line(
        product=_match(data["product"], PRODUCT),
        unit_price=_integer(data["unit_price"]),
        quantity=_integer(data["quantity"]),
    )


def _expect_keys(data: Any, keys: set[str]) -> None:
    if not isinstance(data, Mapping) or data.keys() != keys:
        raise ValueError("unexpected structure")


def _list(value: Any) -> list[Any]:
    if not isinstance(value, list):
        raise ValueError("expected a list")
    return value


def _integer(value: Any) -> int:
    if type(value) is not int:
        raise ValueError("expected an integer")
    return value


def _match(value: Any, pattern: str) -> str:
    if not isinstance(value, str) or not re.fullmatch(pattern, value):
        raise ValueError("unexpected text")
    return value
