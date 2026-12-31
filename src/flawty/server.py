"""MCP server with a single tool. It checks a suspicion, it does not look for one."""

import json
import threading
from typing import Any

from mcp.server import MCPServer
from mcp.server.mcpserver.exceptions import ToolError

from flawty.declaration import Declaration
from flawty.guard import GuardError
from flawty.replay import RecipeError, parse_recipe
from flawty.report import build_report
from flawty.runner import run_trial
from flawty.session import SetupError

DESCRIPTION = """\
Check whether a sequence of HTTP steps makes the test shop refund a payment beyond its amount.

The shop is erased and a new account is created and logged in before the steps run. The
steps must make exactly one payment and must not sign up or log in: flawty only reads the
ledger of the account it created. Each step is an object:
- method, path: the path starts with "/", without a host.
- body: optional JSON value. headers: optional object.
- success: {"status": 201}, the answer that means the step worked.
- refusal: optional {"status": 409, "contains": "text"}, a normal business refusal.
  When present, status and contains are both required. contains is part of the answer body.
- capture: optional {"name": "field.in.response"}, reused later as ${name}.

Returns a JSON report. CONFIRMED: the ledger shows the excess. NOT_PROVEN: these steps did
not show it, which does not mean the shop is safe. INCONCLUSIVE: the data does not allow a
verdict."""


def build_server(port: int, declaration: Declaration, credential: str) -> MCPServer:
    server = MCPServer("flawty", log_level="WARNING")
    one_trial_at_a_time = threading.Lock()  # Each trial erases the shop.

    @server.tool(description=DESCRIPTION, structured_output=False)
    def check_refund_limit(steps: list[dict[str, Any]]) -> str:
        try:
            recipe = parse_recipe({"steps": steps})
            with one_trial_at_a_time:
                trial = run_trial(port, declaration, recipe, credential)
        except (RecipeError, SetupError, GuardError) as error:
            raise ToolError(str(error)) from None
        return json.dumps(build_report(trial), indent=2)

    return server
