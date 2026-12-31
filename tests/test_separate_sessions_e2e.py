"""The separate-sessions race, judged end to end against a per-session lab shop.

A shop that serializes requests sharing a session hides a race from a single-session
recipe, as PHP does with its default session files. Two logins of the same account find it.
"""

from collections.abc import Iterator
from typing import Any

import pytest

from flawty.declaration import Declaration
from flawty.oracle import Verdict
from flawty.replay import parse_recipe
from flawty.runner import run_trial
from lab.shop import running_shop
from tests.conftest import LEDGER_TOKEN

CANCEL = {
    "method": "POST",
    "path": "/payments/${payment}/cancel",
    "success": {"status": 201},
    "refusal": {"status": 409, "contains": "already_cancelled"},
}
PAY = {
    "method": "POST",
    "path": "/payments",
    "body": {"amount": 5000},
    "success": {"status": 201},
    "capture": {"payment": "payment_id"},
}


def recipe(separate: bool) -> dict[str, Any]:
    group = {"parallel": [CANCEL, CANCEL], "separate_sessions": separate}
    return {"steps": [PAY, group]}


@pytest.fixture
def locked_shop_port() -> Iterator[int]:
    with running_shop(LEDGER_TOKEN, session_lock=True) as port:
        yield port


@pytest.fixture
def locked_fixed_shop_port() -> Iterator[int]:
    with running_shop(LEDGER_TOKEN, fixed=True, session_lock=True) as port:
        yield port


def verdict(port: int, target: Declaration, separate: bool) -> Verdict:
    trial = run_trial(port, target, parse_recipe(recipe(separate)), LEDGER_TOKEN, settle_seconds=0)
    return trial.decision.verdict


def test_a_per_session_shop_hides_the_race_from_one_session(
    locked_shop_port: int, target: Declaration
) -> None:
    assert verdict(locked_shop_port, target, separate=False) == Verdict.NOT_PROVEN


def test_two_logins_find_the_race_a_per_session_shop_hides(
    locked_shop_port: int, target: Declaration
) -> None:
    assert verdict(locked_shop_port, target, separate=True) == Verdict.CONFIRMED


def test_the_repaired_shop_resists_even_two_logins(
    locked_fixed_shop_port: int, target: Declaration
) -> None:
    assert verdict(locked_fixed_shop_port, target, separate=True) == Verdict.NOT_PROVEN
