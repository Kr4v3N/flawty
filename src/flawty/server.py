"""MCP server with one tool per rule. They check a suspicion, they do not look for one."""

import json
import threading
from typing import Any

from mcp.server import MCPServer
from mcp.server.mcpserver.exceptions import ToolError

from flawty.declaration import Declaration
from flawty.guard import GuardError
from flawty.model import Rule
from flawty.replay import RecipeError, parse_recipe
from flawty.report import build_report
from flawty.runner import run_trial
from flawty.session import SetupError

STEPS_DESCRIPTION = """
The shop is erased and a new account is created and logged in before the steps run. The
steps must not sign up or log in: flawty only reads the ledger of the account it created.
Each step is an object:
- method, path: the path starts with "/", without a host.
- body: optional JSON value. headers: optional object.
- success: {"status": 201}, the answer that means the step worked.
- refusal: optional {"status": 409, "contains": "text"}, a normal business refusal.
  When present, status and contains are both required. contains is part of the answer body.
- capture: optional {"name": "field.in.response"}, reused later as ${name}.

To look for a race condition, replace a step by {"parallel": [step, step]}, with 2 to 10 steps
that leave at the same instant. Repeat the same step, or use steps that share a limit. None of
them can reuse a value captured by another one of the group. A race depends on luck: run it
again before you give up. The group shares one session, so a shop that handles one request at a
time per session never shows a race; add "separate_sessions": true to the group and each request
runs on its own session of the same account, like an attacker on two devices. A group that ends with
session_unavailable found no distinct second session, and one that ends with token_unhandled hit
a new token that cancels the previous one: trying again does not help for either.

Returns a JSON report. CONFIRMED: the ledger shows the excess. NOT_PROVEN: these steps did
not show it, which does not mean the shop is safe. INCONCLUSIVE: the data does not allow a
verdict."""

REFUND_DESCRIPTION = (
    """\
Check whether a sequence of HTTP steps makes the test shop refund more than it was paid.

The steps make one or more payments; the rule compares the settled refunds to the settled payments.
"""
    + STEPS_DESCRIPTION
)

COUPON_DESCRIPTION = (
    """\
Check whether a sequence of HTTP steps uses a coupon more often than the shop allows.

The operator declared the coupons and their limits per account. The steps must pay with the
coupon and must not refund or cancel: many shops give a coupon back after a refund.
"""
    + STEPS_DESCRIPTION
)

CHARGE_DESCRIPTION = (
    """\
Check whether a sequence of HTTP steps makes the test shop charge a line below its price.

The steps place and pay one or more orders. The rule compares each settled line's recorded
unit price to the authoritative catalogue price the operator declared, and flags a line
charged below it or carrying a negative quantity. Order totals, tax and shipping are never
used. The steps must not change a price: a price that moved proves nothing.
"""
    + STEPS_DESCRIPTION
)


def build_server(port: int, declaration: Declaration, credential: str) -> MCPServer:
    server = MCPServer("flawty", log_level="WARNING")
    one_trial_at_a_time = threading.Lock()  # Each trial erases the shop.

    def check(steps: list[dict[str, Any]], rule: Rule) -> str:
        try:
            recipe = parse_recipe({"steps": steps})
            with one_trial_at_a_time:
                trial = run_trial(port, declaration, recipe, credential, rule)
        except (RecipeError, SetupError, GuardError) as error:
            raise ToolError(str(error)) from None
        return json.dumps(build_report(trial), indent=2)

    @server.tool(description=REFUND_DESCRIPTION, structured_output=False)
    def check_refund_limit(steps: list[dict[str, Any]]) -> str:
        return check(steps, Rule.REFUND_LIMIT)

    @server.tool(description=COUPON_DESCRIPTION, structured_output=False)
    def check_coupon_limit(steps: list[dict[str, Any]]) -> str:
        return check(steps, Rule.COUPON_LIMIT)

    @server.tool(description=CHARGE_DESCRIPTION, structured_output=False)
    def check_charge_integrity(steps: list[dict[str, Any]]) -> str:
        return check(steps, Rule.CHARGE_INTEGRITY)

    return server
