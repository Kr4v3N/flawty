"""Reads the account ledger and converts it into a snapshot.

The operator credential is used here and in the reset, never by recipe steps.
"""

import json
from typing import Any

from flawty.declaration import Declaration
from flawty.guard import GuardError, LocalClient
from flawty.model import Entry, EntryStatus, EntryType, LedgerError, Line, Snapshot
from flawty.template import fill_path


class LedgerReader:
    """Reads one account. Entry names stay the same from one reading to the next."""

    def __init__(
        self,
        client: LocalClient,
        declaration: Declaration,
        credential: str,
        username: str,
        with_lines: bool = False,
    ) -> None:
        self._with_lines = with_lines
        self._client = client
        self._spec = declaration.ledger
        self._currency = declaration.currency
        self._headers = bearer(credential)
        self._path = fill_path(declaration.ledger.path, {"username": username})
        self._names: dict[str, str] = {}
        self._coupons = coupon_names(declaration)
        self._catalogue = declaration.catalogue
        self._lines_key = declaration.ledger.fields.lines
        self._line = declaration.ledger.fields.line
        self._products: dict[str, str] = {}

    def read_catalogue(self) -> dict[str, int]:
        """Authoritative price per product, read apart from any order."""
        if self._catalogue is None:
            return {}
        try:
            response = self._client.request("GET", self._catalogue.path, self._headers)
            data = json.loads(response.body) if response.status == 200 else None
        except (GuardError, ValueError, RecursionError):
            data = None
        rows = data.get(self._catalogue.products) if isinstance(data, dict) else None
        if not isinstance(rows, list):
            return {}
        names = self._catalogue.fields
        prices: dict[str, int] = {}
        conflicts: set[str] = set()
        for row in rows:
            if not isinstance(row, dict):
                continue
            ref, price = row.get(names.product), row.get(names.price)
            if type(ref) not in (str, int):
                continue
            name = self._product_name(str(ref))
            if type(price) is not int or prices.get(name, price) != price:
                conflicts.add(name)  # An unusable price, or two prices: trust none.
                continue
            prices[name] = price
        return {name: price for name, price in prices.items() if name not in conflicts}

    def _product_name(self, ref: str) -> str:
        return self._products.setdefault(ref, f"product-{len(self._products) + 1}")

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
        coupon = row.get(fields.coupon) if fields.coupon else None
        if coupon is not None and not isinstance(coupon, str):
            return LedgerError.INVALID_COUPON
        lines: tuple[Line, ...] = ()
        if (
            self._with_lines
            and self._line is not None
            and (kind, status)
            == (
                EntryType.PAYMENT,
                EntryStatus.SETTLED,
            )
        ):
            parsed = self._convert_lines(row.get(self._lines_key))
            if isinstance(parsed, LedgerError):
                return parsed
            lines = parsed
        name = self._names.setdefault(str(entry_id), f"entry-{len(self._names) + 1}")
        return Entry(
            name, kind, status, amount, self._currency, self._coupons.get(coupon or ""), lines
        )

    def _convert_lines(self, raw: Any) -> tuple[Line, ...] | LedgerError:
        if raw is None:
            return ()
        if not isinstance(raw, list) or self._line is None:
            return LedgerError.UNREADABLE
        spec, out = self._line, []
        for item in raw:
            if not isinstance(item, dict):
                return LedgerError.UNREADABLE
            ref = item.get(spec.product)
            price, quantity = item.get(spec.unit_price), item.get(spec.quantity)
            if type(ref) not in (str, int):
                return LedgerError.UNREADABLE
            if type(price) is not int or type(quantity) is not int:
                return LedgerError.INVALID_AMOUNT
            out.append(Line(self._product_name(str(ref)), price, quantity))
        return tuple(out)


def coupon_names(declaration: Declaration) -> dict[str, str]:
    """Neutral names, so that reports never show a coupon code."""
    return {code: f"coupon-{n}" for n, code in enumerate(declaration.coupons, start=1)}


def bearer(credential: str) -> dict[str, str]:
    return {"Authorization": f"Bearer {credential}"}
