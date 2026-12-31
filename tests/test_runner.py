import json
from dataclasses import replace
from pathlib import Path
from typing import Any

import pytest

from flawty.declaration import Declaration
from flawty.guard import GuardError
from flawty.model import Rule
from flawty.oracle import Reason, Verdict
from flawty.replay import parse_recipe
from flawty.runner import Trial, run_trial
from flawty.session import SetupError
from tests.conftest import LEDGER_TOKEN
from tests.support import recording_server

RECIPE = json.loads((Path(__file__).parent.parent / "examples/recipe.json").read_text())


def trial(port: int, target: Declaration, recipe: Any = RECIPE) -> Trial:
    return run_trial(port, target, parse_recipe(recipe), LEDGER_TOKEN, settle_seconds=0)


def with_refunds(*amounts: int) -> Any:
    refund = RECIPE["steps"][1]
    return {"steps": [RECIPE["steps"][0], *({**refund, "body": {"amount": a}} for a in amounts)]}


def test_vulnerable_shop_is_confirmed(shop_port: int, target: Declaration) -> None:
    decision = trial(shop_port, target).decision
    assert decision.verdict is Verdict.CONFIRMED
    assert (decision.paid, decision.refunded) == (5000, 6000)


def test_fixed_shop_is_not_proven(fixed_shop_port: int, target: Declaration) -> None:
    decision = trial(fixed_shop_port, target).decision
    assert (decision.verdict, decision.refunded) == (Verdict.NOT_PROVEN, 3000)


def test_same_recipe_gives_the_same_verdict_again(shop_port: int, target: Declaration) -> None:
    assert trial(shop_port, target) == trial(shop_port, target)


def test_normal_refund_on_the_vulnerable_shop_is_not_proven(
    shop_port: int, target: Declaration
) -> None:
    assert trial(shop_port, target, with_refunds(2500, 2500)).decision.verdict is Verdict.NOT_PROVEN


def test_goodwill_credit_is_not_mistaken_for_a_refund(shop_port: int, target: Declaration) -> None:
    recipe = with_refunds(5000)
    credit = {"method": "POST", "path": "/credits", "body": {"amount": 900}}
    recipe["steps"].append({**credit, "success": {"status": 201}})
    assert trial(shop_port, target, recipe).decision.verdict is Verdict.NOT_PROVEN


def test_undeclared_answer_is_inconclusive(fixed_shop_port: int, target: Declaration) -> None:
    recipe = with_refunds(3000, 3000)
    del recipe["steps"][2]["refusal"]
    decision = trial(fixed_shop_port, target, recipe).decision
    assert (decision.verdict, decision.reason) == (Verdict.INCONCLUSIVE, Reason.STEP_ANOMALY)


def test_token_that_is_not_declared_is_inconclusive(shop_port: int, target: Declaration) -> None:
    decision = trial(shop_port, replace(target, token=None)).decision
    assert decision.verdict is Verdict.INCONCLUSIVE


def test_wrong_operator_credential_stops_the_trial(shop_port: int, target: Declaration) -> None:
    with pytest.raises(SetupError, match="reset"):
        run_trial(shop_port, target, parse_recipe(RECIPE), "wrong", settle_seconds=0)


def test_only_the_marker_is_requested_from_another_service(target: Declaration) -> None:
    with recording_server() as server, pytest.raises(GuardError):
        trial(server.port, target)
    assert len(server.paths) == 1


def test_coupon_rule_needs_declared_coupons(shop_port: int, target: Declaration) -> None:
    without = replace(target, coupons={})
    with pytest.raises(SetupError, match="no coupons"):
        run_trial(shop_port, without, parse_recipe(RECIPE), LEDGER_TOKEN, Rule.COUPON_LIMIT)
