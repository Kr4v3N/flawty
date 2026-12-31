"""Reads the account ledger and converts it into a snapshot.

The operator credential is used here and in the reset, never by recipe steps.
"""

import json
from typing import Any

from valkeep.declaration import Declaration
from valkeep.guard import GuardError, LocalClient
from valkeep.model import Entry, LedgerError, Snapshot
from valkeep.template import fill_path


class LedgerReader:
    """Reads one account. Entry names stay the same from one reading to the next."""

    def __init__(
        self, client: LocalClient, declaration: Declaration, credential: str, username: str
    ) -> None:
        self._client = client
        self._spec = declaration.ledger
        self._currency = declaration.currency
        self._headers = bearer(credential)
        self._path = fill_path(declaration.ledger.path, {"username": username})
        self._names: dict[str, str] = {}

    def read(self) -> Snapshot:
        try:
            response = self._client.request("GET", self._path, self._headers)
            data = json.loads(response.body) if response.status == 200 else None
        except (GuardError, ValueError, RecursionError):
            data = None
        rows = data.get(self._spec.entries) if isinstance(data, dict) else None
        if not isinstance(data, dict) or not isinstance(rows, list):
            return Snapshot(None, (), (LedgerError.UNREADABLE,))

        errors: set[LedgerError] = set()
        revision = data.get(self._spec.revision)
        if type(revision) is not int:
            revision = None
            errors.add(LedgerError.MISSING_REVISION)
        entries = []
        for row in rows:
            result = self._convert(row)
            if isinstance(result, Entry):
                entries.append(result)
            else:
                errors.add(result)
        return Snapshot(revision, tuple(entries), tuple(sorted(errors)))

    def _convert(self, row: Any) -> Entry | LedgerError:
        fields = self._spec.fields
        if not isinstance(row, dict):
            return LedgerError.UNREADABLE
        entry_id, amount = row.get(fields.id), row.get(fields.amount)
        if type(entry_id) not in (str, int):
            return LedgerError.UNREADABLE
        kind = self._spec.types.get(str(row.get(fields.type)))
        if kind is None:
            return LedgerError.UNKNOWN_TYPE
        status = self._spec.statuses.get(str(row.get(fields.status)))
        if status is None:
            return LedgerError.UNKNOWN_STATUS
        if type(amount) is not int or amount <= 0:
            return LedgerError.INVALID_AMOUNT
        if row.get(fields.currency) != self._currency:
            return LedgerError.WRONG_CURRENCY
        name = self._names.setdefault(str(entry_id), f"entry-{len(self._names) + 1}")
        return Entry(name, kind, status, amount, self._currency)


def bearer(credential: str) -> dict[str, str]:
    return {"Authorization": f"Bearer {credential}"}
