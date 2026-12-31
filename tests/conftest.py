from collections.abc import Iterator
from pathlib import Path

import pytest

from lab.shop import running_shop
from valkeep.declaration import Declaration, parse_declaration

LEDGER_TOKEN = "test-ledger-token"


@pytest.fixture
def target() -> Declaration:
    return parse_declaration((Path(__file__).parent.parent / "examples/target.toml").read_text())


@pytest.fixture
def shop_port() -> Iterator[int]:
    with running_shop(LEDGER_TOKEN) as port:
        yield port


@pytest.fixture
def fixed_shop_port() -> Iterator[int]:
    with running_shop(LEDGER_TOKEN, fixed=True) as port:
        yield port
