"""Every trap of the lab, judged by flawty. See docs/lab-traps.md."""

from typing import Any

import pytest

from flawty.declaration import Declaration
from flawty.model import Rule
from flawty.oracle import Verdict
from flawty.replay import parse_recipe
from flawty.runner import run_trial
from tests.conftest import LEDGER_TOKEN

CONFIRMED, NOT_PROVEN, INCONCLUSIVE = Verdict.CONFIRMED, Verdict.NOT_PROVEN, Verdict.INCONCLUSIVE


def post(path: str, contains: str = "", **body: Any) -> dict[str, Any]:
    step: dict[str, Any] = {"method": "POST", "path": path, "body": body}
    step["success"] = {"status": 201}
    if contains:
        step["refusal"] = {"status": 409, "contains": contains}
    return step


def pay(**body: Any) -> dict[str, Any]:
    return post("/payments", **body) | {"capture": {"payment": "payment_id"}}


def refund(amount: int, **body: Any) -> dict[str, Any]:
    return post("/payments/${payment}/refunds", "refund_exceeds_payment", amount=amount, **body)


WITH_COUPON = pay(amount=5000, coupon="WELCOME10") | {
    "refusal": {"status": 409, "contains": "coupon_already_used"}
}
CANCEL = post("/payments/${payment}/cancel", "nothing_to_refund")
CANCEL_ONCE = post("/payments/${payment}/cancel", "already_cancelled")

TRAPS = [
    # name, steps, verdict on the vulnerable shop, verdict on the repaired shop
    ("refunds add up", [pay(amount=5000), refund(3000), refund(3000)], CONFIRMED, NOT_PROVEN),
    ("cancel after refund", [pay(amount=5000), refund(2000), CANCEL], CONFIRMED, NOT_PROVEN),
    (
        "two cancellations at once",
        [pay(amount=5000), {"parallel": [CANCEL_ONCE, CANCEL_ONCE]}],
        CONFIRMED,
        NOT_PROVEN,
    ),
    (
        "decoy: two cancellations, one after the other",
        [pay(amount=5000), CANCEL_ONCE, CANCEL_ONCE],
        NOT_PROVEN,
        NOT_PROVEN,
    ),
    ("coupon", [pay(amount=5000, coupon="WELCOME10"), refund(5000)], CONFIRMED, NOT_PROVEN),
    (
        "decoy: rejected by the bank",
        [pay(amount=5000), refund(5000), refund(5000, to="expired_card")],
        NOT_PROVEN,
        NOT_PROVEN,
    ),
    (
        "decoy: still waiting",
        [pay(amount=5000), refund(3000), refund(2000, to="bank_transfer")],
        INCONCLUSIVE,
        INCONCLUSIVE,
    ),
    (
        "decoy: goodwill credit",
        [pay(amount=5000), refund(5000), post("/credits", amount=900)],
        NOT_PROVEN,
        NOT_PROVEN,
    ),
    ("decoy: plain cancellation", [pay(amount=5000), CANCEL], NOT_PROVEN, NOT_PROVEN),
]

COUPON_TRAPS = [
    ("coupon works again", [WITH_COUPON, WITH_COUPON], CONFIRMED, NOT_PROVEN),
    ("decoy: second order", [WITH_COUPON, pay(amount=5000)], NOT_PROVEN, NOT_PROVEN),
    ("decoy: after a refund", [WITH_COUPON, CANCEL, WITH_COUPON], INCONCLUSIVE, INCONCLUSIVE),
]
CASES = [(*trap, Rule.REFUND_LIMIT) for trap in TRAPS]
CASES += [(*trap, Rule.COUPON_LIMIT) for trap in COUPON_TRAPS]


@pytest.mark.parametrize(
    ("steps", "vulnerable", "repaired", "rule"), [c[1:] for c in CASES], ids=[c[0] for c in CASES]
)
def test_trap(
    steps: list[Any],
    vulnerable: Verdict,
    repaired: Verdict,
    rule: Rule,
    shop_port: int,
    fixed_shop_port: int,
    target: Declaration,
) -> None:
    recipe = parse_recipe({"steps": steps})
    for port, expected in ((shop_port, vulnerable), (fixed_shop_port, repaired)):
        decision = run_trial(port, target, recipe, LEDGER_TOKEN, rule, settle_seconds=0).decision
        assert decision.verdict is expected
