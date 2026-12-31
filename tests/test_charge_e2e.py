import json
from pathlib import Path

from flawty.declaration import parse_declaration
from flawty.model import Rule
from flawty.oracle import Reason, Verdict
from flawty.replay import parse_recipe
from flawty.runner import Trial, run_trial
from lab.shop import running_shop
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
