"""Command line: run a trial, verify a report, or start the MCP server."""

import argparse
import json
import os
import sys
from collections.abc import Sequence
from pathlib import Path

from flawty.declaration import Declaration, DeclarationError, parse_declaration
from flawty.guard import GuardError
from flawty.model import Rule
from flawty.oracle import Decision
from flawty.replay import RecipeError, parse_recipe
from flawty.report import ReportError, build_report, verify_report
from flawty.runner import run_trial
from flawty.session import SetupError


class UsageError(Exception):
    pass


def main(arguments: Sequence[str] | None = None) -> int:
    options = _parser().parse_args(arguments)
    try:
        if options.command == "verify":
            text = options.report.read_text()
            decision = verify_report(text)
            print(_summary(json.loads(text)["rule"], decision))
            return 0
        declaration = parse_declaration(options.target.read_text())
        credential = _credential(declaration)
        if options.command == "serve":
            from flawty.server import build_server

            build_server(options.port, declaration, credential).run()
            return 0
        steps = parse_recipe(_load_json(options.recipe))
        trial = run_trial(options.port, declaration, steps, credential, options.rule)
        report = json.dumps(build_report(trial), indent=2)
        if options.output:
            options.output.write_text(report + "\n")
            print(_summary(options.rule, trial.decision))
        else:
            print(report)
        return 0
    except ReportError as error:
        print(f"flawty: {error}", file=sys.stderr)
        return 1
    except (
        OSError,
        UnicodeDecodeError,
        UsageError,
        DeclarationError,
        RecipeError,
        SetupError,
        GuardError,
    ) as error:
        print(f"flawty: {error}", file=sys.stderr)
        return 2


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="flawty", description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)

    verify = commands.add_parser("verify", help="recompute the verdict of a report, offline")
    verify.add_argument("report", type=Path)

    run = commands.add_parser("run", help="run a recipe against the local test shop")
    serve = commands.add_parser("serve", help="start the MCP server on standard input and output")
    for command in (run, serve):
        command.add_argument("--port", type=int, required=True, help="port on 127.0.0.1")
        command.add_argument("--target", type=Path, required=True, help="target declaration")
    run.add_argument("--recipe", type=Path, required=True, help="steps to replay")
    run.add_argument(
        "--rule",
        type=Rule,
        choices=list(Rule),
        default=Rule.REFUND_LIMIT,
        help="rule to check (default: refund_limit)",
    )
    run.add_argument("--output", type=Path, help="write the report to this file")
    return parser


def _credential(declaration: Declaration) -> str:
    credential = os.environ.get(declaration.credential_env)
    if not credential:
        raise UsageError(f"set the environment variable {declaration.credential_env}")
    if not (credential.isascii() and credential.isprintable()):
        raise UsageError(f"{declaration.credential_env}: use only printable ASCII characters")
    return credential


def _load_json(path: Path) -> object:
    try:
        return json.loads(path.read_text())
    except (ValueError, RecursionError):
        raise UsageError(f"{path}: the recipe is not valid JSON") from None


def _summary(rule: str, decision: Decision) -> str:
    if rule == Rule.COUPON_LIMIT:
        return (
            f"{decision.verdict} ({decision.reason}): coupon used {decision.coupon_uses} time(s), "
            f"limit {decision.coupon_limit}"
        )
    if rule == Rule.CHARGE_INTEGRITY:
        return (
            f"{decision.verdict} ({decision.reason}): charged {decision.charged}, owed "
            f"{decision.owed}, quantity {decision.quantity}, in minor units"
        )
    return (
        f"{decision.verdict} ({decision.reason}): paid {decision.paid}, refunded "
        f"{decision.refunded} in {decision.refund_count} refund(s), in minor units"
    )


if __name__ == "__main__":
    sys.exit(main())
