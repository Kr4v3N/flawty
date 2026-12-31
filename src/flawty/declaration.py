"""Describes the target. Written by the operator, never by the calling agent."""

import re
import tomllib
from collections.abc import Mapping
from dataclasses import dataclass, field
from enum import StrEnum
from typing import Any, TypeVar

from flawty.guard import GuardError, check_request
from flawty.model import EntryStatus, EntryType
from flawty.template import fill_path, references

E = TypeVar("E", bound=StrEnum)

ACCOUNT_VALUES = ("username", "password")
SESSION_HEADERS = frozenset({"authorization", "cookie"})


class DeclarationError(Exception):
    """The declaration is not valid. The message names the key."""


@dataclass(frozen=True)
class Call:
    method: str
    path: str
    status: int
    body: dict[str, Any] | None = None


@dataclass(frozen=True)
class LineFields:
    product: str
    unit_price: str
    quantity: str


@dataclass(frozen=True)
class LedgerFields:
    id: str
    type: str
    status: str
    amount: str
    currency: str
    coupon: str | None = None
    lines: str | None = None
    """Key on a payment row holding its list of order lines."""
    line: LineFields | None = None
    """Field names inside one order line."""


@dataclass(frozen=True)
class CatalogueFields:
    product: str
    price: str


@dataclass(frozen=True)
class CatalogueSpec:
    path: str
    products: str
    fields: CatalogueFields


@dataclass(frozen=True)
class LedgerSpec:
    path: str
    revision: str
    entries: str
    fields: LedgerFields
    types: Mapping[str, EntryType]
    statuses: Mapping[str, EntryStatus]


@dataclass(frozen=True)
class TokenSpec:
    path: str
    field: str
    header: str
    rejected_status: int
    rejected_contains: str


@dataclass(frozen=True)
class Declaration:
    currency: str
    credential_env: str
    reset: Call
    create: Call
    login: Call
    ledger: LedgerSpec
    safe_fields: frozenset[str]
    safe_segments: frozenset[str]
    token: TokenSpec | None = None
    coupons: Mapping[str, int] = field(default_factory=dict)
    """How many payments of one account may use each coupon."""
    catalogue: CatalogueSpec | None = None
    """Authoritative product prices, read apart from any order."""


def parse_declaration(text: str) -> Declaration:
    try:
        root = _Table(tomllib.loads(text))
    except tomllib.TOMLDecodeError as error:
        raise DeclarationError(f"not valid TOML: {error}") from None
    account = root.table("account")
    trace = root.table("trace")
    declaration = Declaration(
        currency=root.text("currency", r"[A-Z]{3}"),
        credential_env=root.text("credential_env", r"[A-Z][A-Z0-9_]*"),
        reset=_call(root.table("reset"), ()),
        create=_call(account.table("create"), ACCOUNT_VALUES),
        login=_call(account.table("login"), ACCOUNT_VALUES),
        ledger=_ledger(root.table("ledger")),
        safe_fields=trace.texts("safe_fields"),
        safe_segments=trace.texts("safe_segments"),
        token=_token(root.table("token")) if root.has("token") else None,
        coupons=root.limits("coupons") if root.has("coupons") else {},
        catalogue=_catalogue(root.table("catalogue")) if root.has("catalogue") else None,
    )
    if declaration.coupons and declaration.ledger.fields.coupon is None:
        raise DeclarationError("ledger.fields.coupon: required when coupons are declared")
    charge_parts = (
        declaration.ledger.fields.lines is not None,
        declaration.ledger.fields.line is not None,
        declaration.catalogue is not None,
    )
    if any(charge_parts) and not all(charge_parts):
        raise DeclarationError(
            "ledger.fields.lines, ledger.fields.line and [catalogue] must be declared together"
        )
    for table in (root, account, trace):
        table.finish()
    return declaration


class _Table:
    """A TOML table that remembers its location and refuses unknown keys."""

    def __init__(self, data: Mapping[str, Any], prefix: str = "") -> None:
        self._data = dict(data)
        self.prefix = prefix

    def take(self, key: str, kind: type) -> Any:
        value = self._data.pop(key, None)
        if type(value) is not kind:
            raise DeclarationError(f"{self.prefix}{key}: expected a {kind.__name__}")
        return value

    def has(self, key: str) -> bool:
        return key in self._data

    def optional(self, key: str, kind: type) -> Any:
        return self.take(key, kind) if self.has(key) else None

    def text(self, key: str, pattern: str = r".+") -> str:
        value = str(self.take(key, str))
        if not re.fullmatch(pattern, value):
            raise DeclarationError(f"{self.prefix}{key}: invalid value")
        return value

    def texts(self, key: str) -> frozenset[str]:
        values = self.take(key, list)
        if not all(isinstance(value, str) for value in values):
            raise DeclarationError(f"{self.prefix}{key}: expected a list of strings")
        return frozenset(values)

    def table(self, key: str) -> "_Table":
        return _Table(self.take(key, dict), f"{self.prefix}{key}.")

    def mapping(self, key: str, kind: type[E]) -> dict[str, E]:
        try:
            return {name: kind(value) for name, value in self.take(key, dict).items()}
        except ValueError as error:
            raise DeclarationError(f"{self.prefix}{key}: {error}") from None

    def limits(self, key: str) -> dict[str, int]:
        table = self.table(key)
        limits = {name: table.take(name, int) for name in tuple(table._data)}
        for name, limit in limits.items():
            if limit < 1:
                raise DeclarationError(f"{table.prefix}{name}: expected at least 1")
        return limits

    def finish(self) -> None:
        for key in self._data:
            raise DeclarationError(f"unknown key: {self.prefix}{key}")


def _call(table: _Table, allowed: tuple[str, ...]) -> Call:
    call = Call(
        method=table.text("method"),
        path=table.text("path"),
        status=table.take("status", int),
        body=table.optional("body", dict),
    )
    table.finish()
    _check_references([call.path, call.body], allowed, table.prefix)
    _check_target(call.method, call.path, table.prefix)
    return call


def _ledger(table: _Table) -> LedgerSpec:
    fields = table.table("fields")
    spec = LedgerSpec(
        path=table.text("path"),
        revision=table.text("revision"),
        entries=table.text("entries"),
        fields=LedgerFields(
            **{name: fields.text(name) for name in ("id", "type", "status", "amount", "currency")},
            coupon=fields.text("coupon") if fields.has("coupon") else None,
            lines=fields.text("lines") if fields.has("lines") else None,
            line=_line_fields(fields.table("line")) if fields.has("line") else None,
        ),
        types=table.mapping("types", EntryType),
        statuses=table.mapping("statuses", EntryStatus),
    )
    fields.finish()
    table.finish()
    _check_references(spec.path, ("username",), table.prefix)
    _check_target("GET", spec.path, table.prefix)
    return spec


def _line_fields(table: _Table) -> LineFields:
    spec = LineFields(**{name: table.text(name) for name in ("product", "unit_price", "quantity")})
    table.finish()
    return spec


def _catalogue(table: _Table) -> CatalogueSpec:
    fields = table.table("fields")
    spec = CatalogueSpec(
        path=table.text("path"),
        products=table.text("products"),
        fields=CatalogueFields(product=fields.text("product"), price=fields.text("price")),
    )
    fields.finish()
    table.finish()
    _check_references(spec.path, (), table.prefix)
    _check_target("GET", spec.path, table.prefix)
    return spec


def _token(table: _Table) -> TokenSpec:
    rejected = table.table("rejected")
    spec = TokenSpec(
        path=table.text("path"),
        field=table.text("field"),
        header=table.text("header"),
        rejected_status=rejected.take("status", int),
        rejected_contains=rejected.text("contains"),
    )
    rejected.finish()
    table.finish()
    _check_references(spec.path, (), table.prefix)
    _check_target("GET", spec.path, table.prefix)
    try:
        check_request("GET", "/", {spec.header: "x"})
    except GuardError as error:
        raise DeclarationError(f"{table.prefix}header: {error}") from None
    if spec.header.lower() in SESSION_HEADERS:
        raise DeclarationError(f"{table.prefix}header: managed by flawty")
    return spec


def _check_references(value: Any, allowed: tuple[str, ...], prefix: str) -> None:
    for name in references(value) - set(allowed):
        raise DeclarationError(f"{prefix}: unknown reference {name}")


def _check_target(method: str, path: str, prefix: str) -> None:
    try:
        check_request(method, fill_path(path, dict.fromkeys(ACCOUNT_VALUES, "x")), {})
    except GuardError as error:
        raise DeclarationError(f"{prefix}path: {error}") from None
