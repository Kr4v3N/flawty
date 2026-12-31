"""Command line: run a trial, verify a report, or start the MCP server."""

import argparse
import json
import os
import sys
from collections.abc import Sequence
from pathlib import Path

from valkeep.declaration import Declaration, DeclarationError, parse_declaration
from valkeep.guard import GuardError
from valkeep.oracle import Decision
from valkeep.replay import RecipeError, parse_recipe
from valkeep.report import ReportError, build_report, verify_report
from valkeep.runner import run_trial
from valkeep.session import SetupError


class UsageError(Exception):
    pass


def main(arguments: Sequence[str] | None = None) -> int:
    options = _parser().parse_args(arguments)
    try:
        if options.command == "verify":
            print(_summary(verify_report(options.report.read_text())))
            return 0
        declaration = parse_declaration(options.target.read_text())
        credential = _credential(declaration)
        if options.command == "serve":
            from valkeep.server import build_server

            build_server(options.port, declaration, credential).run()
            return 0
        steps = parse_recipe(_load_json(options.recipe))
        trial = run_trial(options.port, declaration, steps, credential)
        report = json.dumps(build_report(trial), indent=2)
        if options.output:
            options.output.write_text(report + "\n")
            print(_summary(trial.decision))
        else:
            print(report)
        return 0
    except ReportError as error:
        print(f"valkeep: {error}", file=sys.stderr)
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
        print(f"valkeep: {error}", file=sys.stderr)
        return 2


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="valkeep", description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)

    verify = commands.add_parser("verify", help="recompute the verdict of a report, offline")
    verify.add_argument("report", type=Path)

    run = commands.add_parser("run", help="run a recipe against the local test shop")
    serve = commands.add_parser("serve", help="start the MCP server on standard input and output")
    for command in (run, serve):
        command.add_argument("--port", type=int, required=True, help="port on 127.0.0.1")
        command.add_argument("--target", type=Path, required=True, help="target declaration")
    run.add_argument("--recipe", type=Path, required=True, help="steps to replay")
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


def _summary(decision: Decision) -> str:
    return (
        f"{decision.verdict} ({decision.reason}): paid {decision.paid}, refunded "
        f"{decision.refunded} in {decision.refund_count} refund(s), in minor units"
    )


if __name__ == "__main__":
    sys.exit(main())
