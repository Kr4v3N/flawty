from pathlib import Path

import pytest

from flawty.declaration import Declaration, DeclarationError, parse_declaration
from flawty.model import EntryStatus, EntryType

TARGET = (Path(__file__).parent.parent / "examples" / "target.toml").read_text()
CHARGE_TARGET = (Path(__file__).parent.parent / "examples" / "charge-target.toml").read_text()


def test_example_charge_target_declares_lines_and_a_catalogue() -> None:
    target = parse_declaration(CHARGE_TARGET)
    assert target.ledger.fields.lines == "items"
    assert target.ledger.fields.line is not None
    assert target.ledger.fields.line.unit_price == "unit_price"
    assert target.catalogue is not None
    assert (target.catalogue.path, target.catalogue.fields.price) == ("/catalogue", "price")


def test_line_fields_without_a_catalogue_are_rejected() -> None:
    start = CHARGE_TARGET.index("# Authoritative")
    end = CHARGE_TARGET.index("[ledger.types]")
    with pytest.raises(DeclarationError, match="declared together"):
        parse_declaration(CHARGE_TARGET[:start] + CHARGE_TARGET[end:])


def test_example_target_is_valid() -> None:
    target = parse_declaration(TARGET)
    assert isinstance(target, Declaration)
    assert target.currency == "EUR"
    assert target.credential_env == "FLAWTY_LAB_LEDGER_TOKEN"
    assert (target.login.method, target.login.path, target.login.status) == ("POST", "/login", 200)
    assert target.ledger.types["refund"] is EntryType.REFUND
    assert target.ledger.statuses["settled"] is EntryStatus.SETTLED
    assert "amount" in target.safe_fields
    assert target.coupons == {"WELCOME10": 1}
    assert target.ledger.fields.coupon == "coupon"
    assert target.token is not None
    assert (target.token.path, target.token.header) == ("/token", "X-Action-Token")


def test_token_is_optional() -> None:
    start, end = TARGET.index("[token]"), TARGET.index("[ledger]")
    assert parse_declaration(TARGET[:start] + TARGET[end:]).token is None


@pytest.mark.parametrize(
    ("old", "new", "message"),
    [
        ('currency = "EUR"', "", "currency"),
        ('currency = "EUR"', 'currency = "euro"', "currency"),
        ('currency = "EUR"', 'currency = "EUR"\nhost = "example.com"', "unknown key: host"),
        ("[reset]", "[resett]", "reset: expected"),
        ('path = "/login"', 'path = "http://example.com/"', "login.path"),
        ('path = "/login"', 'path = "/login/${secret}"', "login"),
        ('refund = "refund"', 'refund = "money"', "ledger.types"),
        ('settled = "settled"', 'settled = "maybe"', "ledger.statuses"),
        ('header = "X-Action-Token"', 'header = "Host"', "token.header"),
        ('header = "X-Action-Token"', 'header = "Cookie"', "token.header"),
        ("WELCOME10 = 1", "WELCOME10 = 0", "coupons.WELCOME10"),
        ("WELCOME10 = 1", "WELCOME10 = true", "coupons.WELCOME10"),
        ("WELCOME10 = 1", 'WELCOME10 = "1"', "coupons.WELCOME10"),
        ('coupon = "coupon"\n', "", "ledger.fields.coupon"),
        ("status = 200", "status = true", "status"),
        ("status = 200", "status = 302.5", "status"),
        ('currency = "EUR"', "currency = ", "TOML"),
    ],
)
def test_invalid_declaration_names_the_problem(old: str, new: str, message: str) -> None:
    assert old in TARGET
    with pytest.raises(DeclarationError, match=message):
        parse_declaration(TARGET.replace(old, new, 1))


def test_coupons_are_optional() -> None:
    text = TARGET.replace("[coupons]\nWELCOME10 = 1\n", "").replace('coupon = "coupon"\n', "")
    target = parse_declaration(text)
    assert target.coupons == {}
    assert target.ledger.fields.coupon is None
