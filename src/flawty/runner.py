"""One trial: clean target, new account, recipe, ledger before and after, verdict."""

import json
import time
from dataclasses import dataclass

from flawty.declaration import Declaration
from flawty.guard import LocalClient
from flawty.ledger import LedgerReader, bearer, coupon_names
from flawty.model import Evidence, Rule
from flawty.oracle import Decision, decide
from flawty.replay import Exchange, Step, replay
from flawty.session import Session, SetupError

SETTLE_SECONDS = 0.5


@dataclass(frozen=True)
class Trial:
    evidence: Evidence
    decision: Decision
    trace: tuple[Exchange, ...]


def run_trial(
    port: int,
    declaration: Declaration,
    steps: tuple[Step, ...],
    credential: str,
    rule: Rule = Rule.REFUND_LIMIT,
    settle_seconds: float = SETTLE_SECONDS,
) -> Trial:
    """The target is erased first, so its identity is checked before anything else."""
    if rule is Rule.COUPON_LIMIT and not declaration.coupons:
        raise SetupError("the target declaration has no coupons to check")
    if rule is Rule.CHARGE_INTEGRITY and declaration.catalogue is None:
        raise SetupError("the target declaration has no catalogue to check charges against")
    client = LocalClient(port)
    client.require_lab()
    reset = declaration.reset
    body = None if reset.body is None else json.dumps(reset.body).encode()
    status = client.request(reset.method, reset.path, bearer(credential), body).status
    if status != reset.status:
        raise SetupError(f"reset failed with status {status}")

    session = Session(client, declaration)
    session.open()
    charge = rule is Rule.CHARGE_INTEGRITY
    ledger = LedgerReader(client, declaration, credential, session.username, with_lines=charge)
    catalogue = ledger.read_catalogue() if charge else {}
    before = ledger.read()
    trace = replay(session, steps, declaration)
    after = ledger.read()
    time.sleep(settle_seconds)
    confirmation = ledger.read()
    # A price that moved during the trial cannot say what an order should have cost.
    final = ledger.read_catalogue() if charge else {}
    catalogue = {name: price for name, price in catalogue.items() if final.get(name) == price}
    evidence = Evidence(
        rule=rule,
        currency=declaration.currency,
        coupon_limits={
            name: declaration.coupons[code] for code, name in coupon_names(declaration).items()
        },
        before=before,
        after=after,
        confirmation=confirmation,
        steps=tuple(exchange.outcome for exchange in trace),
        catalogue=catalogue,
    )
    return Trial(evidence, decide(evidence), trace)
