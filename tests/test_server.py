import json
import os
import sys
from pathlib import Path
from typing import Any

import anyio
from mcp import Client, StdioServerParameters

from flawty.declaration import Declaration
from flawty.report import verify_report
from flawty.server import DESCRIPTION, build_server
from tests.conftest import LEDGER_TOKEN

EXAMPLES = Path(__file__).parent.parent / "examples"
STEPS = json.loads((EXAMPLES / "recipe.json").read_text())["steps"]


def call(server: Any, arguments: dict[str, Any]) -> tuple[bool, str]:
    async def talk() -> tuple[bool, str]:
        async with Client(server) as client:
            tools = (await client.list_tools()).tools
            assert [tool.name for tool in tools] == ["check_refund_limit"]
            result = await client.call_tool("check_refund_limit", arguments)
            return bool(result.is_error), str(getattr(result.content[0], "text", ""))

    return anyio.run(talk)


def test_tool_returns_a_report_that_can_be_verified(shop_port: int, target: Declaration) -> None:
    failed, text = call(build_server(shop_port, target, LEDGER_TOKEN), {"steps": STEPS})
    assert not failed
    assert verify_report(text).verdict == "CONFIRMED"


def test_invalid_recipe_is_explained_to_the_agent(shop_port: int, target: Declaration) -> None:
    steps = [{**STEPS[0], "path": "http://example.com/"}]
    failed, text = call(build_server(shop_port, target, LEDGER_TOKEN), {"steps": steps})
    assert failed
    assert "step 1: path not allowed" in text


def test_operator_problem_never_shows_the_credential(target: Declaration, shop_port: int) -> None:
    failed, text = call(build_server(shop_port, target, "wrong-credential"), {"steps": STEPS})
    assert failed
    assert "reset failed" in text
    assert "wrong-credential" not in text


def test_server_works_over_standard_input_and_output(shop_port: int) -> None:
    target = str(EXAMPLES / "target.toml")
    server = StdioServerParameters(
        command=sys.executable,
        args=["-m", "flawty.cli", "serve", "--port", str(shop_port), "--target", target],
        env={**os.environ, "FLAWTY_LAB_LEDGER_TOKEN": LEDGER_TOKEN},
    )
    failed, text = call(server, {"steps": STEPS})
    assert not failed
    assert json.loads(text)["verdict"] == "CONFIRMED"


def test_description_says_that_a_refusal_needs_its_text() -> None:
    assert "status and contains are both required" in DESCRIPTION
