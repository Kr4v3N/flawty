"""One trial: clean target, new account, recipe, ledger before and after, verdict."""

import json
import time
from dataclasses import dataclass

from valkeep.declaration import Declaration
from valkeep.guard import LocalClient
from valkeep.ledger import LedgerReader, bearer
from valkeep.model import Evidence
from valkeep.oracle import Decision, decide
from valkeep.replay import Exchange, Step, replay
from valkeep.session import Session, SetupError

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
    settle_seconds: float = SETTLE_SECONDS,
) -> Trial:
    """The target is erased first, so its identity is checked before anything else."""
    client = LocalClient(port)
    client.require_lab()
    reset = declaration.reset
    body = None if reset.body is None else json.dumps(reset.body).encode()
    status = client.request(reset.method, reset.path, bearer(credential), body).status
    if status != reset.status:
        raise SetupError(f"reset failed with status {status}")

    session = Session(client, declaration)
    session.open()
    ledger = LedgerReader(client, declaration, credential, session.username)
    before = ledger.read()
    trace = replay(session, steps, declaration)
    after = ledger.read()
    time.sleep(settle_seconds)
    evidence = Evidence(
        currency=declaration.currency,
        before=before,
        after=after,
        confirmation=ledger.read(),
        steps=tuple(exchange.outcome for exchange in trace),
    )
    return Trial(evidence, decide(evidence), trace)
