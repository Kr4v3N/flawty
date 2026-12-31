from pathlib import Path

import pytest

from valkeep.declaration import Declaration, DeclarationError, parse_declaration
from valkeep.model import EntryStatus, EntryType

TARGET = (Path(__file__).parent.parent / "examples" / "target.toml").read_text()


def test_example_target_is_valid() -> None:
    target = parse_declaration(TARGET)
    assert isinstance(target, Declaration)
    assert target.currency == "EUR"
    assert target.credential_env == "VALKEEP_LAB_LEDGER_TOKEN"
    assert (target.login.method, target.login.path, target.login.status) == ("POST", "/login", 200)
    assert target.ledger.types["refund"] is EntryType.REFUND
    assert target.ledger.statuses["settled"] is EntryStatus.SETTLED
    assert "amount" in target.safe_fields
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
        ("status = 200", "status = true", "status"),
        ("status = 200", "status = 302.5", "status"),
        ('currency = "EUR"', "currency = ", "TOML"),
    ],
)
def test_invalid_declaration_names_the_problem(old: str, new: str, message: str) -> None:
    assert old in TARGET
    with pytest.raises(DeclarationError, match=message):
        parse_declaration(TARGET.replace(old, new, 1))
