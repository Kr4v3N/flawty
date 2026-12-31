import json
from typing import Any

import pytest

from flawty.declaration import Declaration
from flawty.guard import LocalClient
from flawty.ledger import LedgerReader
from flawty.model import Entry, EntryStatus, EntryType, LedgerError, Snapshot
from tests.support import Reply, recording_server

ROW = {"id": "pay_9", "type": "payment", "status": "settled", "amount": 5000, "currency": "EUR"}


def read(target: Declaration, reply: Reply) -> Snapshot:
    with recording_server(lambda path: reply) as server:
        return LedgerReader(LocalClient(server.port), target, "secret", "ana").read()


def ledger(*rows: Any, revision: Any = 1) -> Reply:
    return 200, {}, json.dumps({"revision": revision, "entries": rows}).encode()


def test_entries_get_neutral_names(target: Declaration) -> None:
    assert read(target, ledger(ROW)) == Snapshot(
        revision=1,
        entries=(Entry("entry-1", EntryType.PAYMENT, EntryStatus.SETTLED, 5000, "EUR"),),
    )


@pytest.mark.parametrize(
    ("coupon", "name"), [("WELCOME10", "coupon-1"), ("OTHER", None), (None, None)]
)
def test_coupon_gets_a_neutral_name(
    target: Declaration, coupon: str | None, name: str | None
) -> None:
    assert read(target, ledger({**ROW, "coupon": coupon})).entries[0].coupon == name


def test_names_are_stable_between_readings(target: Declaration) -> None:
    replies = iter([ledger(ROW), ledger({**ROW, "id": "new"}, ROW)])
    with recording_server(lambda path: next(replies)) as server:
        reader = LedgerReader(LocalClient(server.port), target, "secret", "ana")
        reader.read()
        assert [e.id for e in reader.read().entries] == ["entry-2", "entry-1"]


@pytest.mark.parametrize(
    ("change", "error"),
    [
        ({"amount": 0}, LedgerError.INVALID_AMOUNT),
        ({"amount": -1}, LedgerError.INVALID_AMOUNT),
        ({"amount": "12.50"}, LedgerError.INVALID_AMOUNT),
        ({"amount": 12.5}, LedgerError.INVALID_AMOUNT),
        ({"amount": True}, LedgerError.INVALID_AMOUNT),
        ({"type": "mystery"}, LedgerError.UNKNOWN_TYPE),
        ({"type": ["refund"]}, LedgerError.UNKNOWN_TYPE),
        ({"status": "maybe"}, LedgerError.UNKNOWN_STATUS),
        ({"currency": "USD"}, LedgerError.WRONG_CURRENCY),
        ({"id": None}, LedgerError.UNREADABLE),
        ({"coupon": 7}, LedgerError.INVALID_COUPON),
        ({"coupon": ["WELCOME10"]}, LedgerError.INVALID_COUPON),
    ],
)
def test_unusable_entry_becomes_an_error_code(
    target: Declaration, change: dict[str, Any], error: LedgerError
) -> None:
    snapshot = read(target, ledger({**ROW, **change}))
    assert (snapshot.entries, snapshot.errors) == ((), (error,))


@pytest.mark.parametrize("revision", [None, "1", True])
def test_missing_revision_is_an_error(target: Declaration, revision: Any) -> None:
    snapshot = read(target, ledger(ROW, revision=revision))
    assert (snapshot.revision, snapshot.errors) == (None, (LedgerError.MISSING_REVISION,))


@pytest.mark.parametrize(
    "reply",
    [
        (500, {}, b"{}"),
        (200, {}, b"not json"),
        (200, {}, b"[]"),
        (200, {}, b"\xff"),
        (200, {}, b'{"revision": 1}'),
        (200, {}, b'{"revision": 1, "entries": ["x"]}'),
        (200, {}, b"[" * 100_000),
    ],
)
def test_unreadable_ledger_is_an_error(target: Declaration, reply: Reply) -> None:
    snapshot = read(target, reply)
    assert (snapshot.entries, snapshot.errors) == ((), (LedgerError.UNREADABLE,))
