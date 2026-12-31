"""Runs the recipe, one step after the other, and records a masked trace.

The recipe comes from an untrusted caller. It is checked in full before the
first request, and it can only describe paths on the declared target.
"""

import json
import re
from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any

from valkeep.declaration import SESSION_HEADERS, Declaration, TokenSpec
from valkeep.guard import GuardError, NoResponse, Response, check_request
from valkeep.model import StepOutcome
from valkeep.session import Session
from valkeep.template import NAME, fill, fill_path, references

MAX_STEPS = 20
MAX_STEP_BYTES = 64 * 1024
MAX_DEPTH = 20
MAX_CAPTURED_LENGTH = 1024
MASK = "[masked]"

_PLAIN_CODE = re.compile(r"[A-Za-z_]{1,64}")


class RecipeError(Exception):
    """The recipe is not valid. Nothing was sent."""


@dataclass(frozen=True)
class Refusal:
    status: int
    contains: str


@dataclass(frozen=True)
class Step:
    method: str
    path: str
    success: int
    refusal: Refusal | None
    headers: Mapping[str, str]
    body: Any
    capture: Mapping[str, str]


@dataclass(frozen=True)
class Exchange:
    """What the report shows of a step. Only declared fields are kept."""

    method: str
    path: str
    request: dict[str, Any]
    status: int | None
    response: dict[str, Any]
    outcome: StepOutcome


def parse_recipe(data: Any) -> tuple[Step, ...]:
    recipe = _object(data, {"steps"}, "recipe")
    items = recipe.get("steps")
    if not isinstance(items, list) or not 1 <= len(items) <= MAX_STEPS:
        raise RecipeError(f"steps: expected 1 to {MAX_STEPS} steps")
    known: set[str] = set()
    steps = []
    for number, item in enumerate(items, 1):
        step = _step(item, known, f"step {number}")
        known |= step.capture.keys()
        steps.append(step)
    return tuple(steps)


def replay(
    session: Session, steps: tuple[Step, ...], declaration: Declaration
) -> tuple[Exchange, ...]:
    """Stop at the first anomaly: later steps would run in an unknown state."""
    captured: dict[str, Any] = {}
    exchanges = []
    for step in steps:
        response, outcome = _run(session, step, captured, declaration.token)
        exchanges.append(_exchange(step, response, outcome, captured, declaration))
        if outcome not in (StepOutcome.SUCCESS, StepOutcome.REFUSED):
            break
    return tuple(exchanges)


def _run(
    session: Session, step: Step, captured: dict[str, Any], token: TokenSpec | None
) -> tuple[Response | None, StepOutcome]:
    if references([step.path, step.body, dict(step.headers)]) - captured.keys():
        return None, StepOutcome.CAPTURE_MISSING
    headers = {name: str(fill(value, captured)) for name, value in step.headers.items()}
    body = None
    if step.body is not None:
        body = json.dumps(fill(step.body, captured)).encode()
        headers.setdefault("Content-Type", "application/json")
    if token and step.method != "GET":
        fresh = _fresh_token(session, token)
        if fresh is None:
            return None, StepOutcome.TOKEN_UNHANDLED
        headers = {k: v for k, v in headers.items() if k.lower() != token.header.lower()}
        headers[token.header] = fresh
    try:
        response = session.request(step.method, fill_path(step.path, captured), headers, body)
    except NoResponse:
        return None, StepOutcome.NO_RESPONSE
    except (GuardError, UnicodeEncodeError):
        return None, StepOutcome.BLOCKED
    if token and _matches(response, token.rejected_status, token.rejected_contains):
        return response, StepOutcome.TOKEN_UNHANDLED
    if response.status == step.success:
        found = _capture(response, step.capture)
        if found is None:
            return response, StepOutcome.CAPTURE_MISSING
        captured.update(found)
        return response, StepOutcome.SUCCESS
    refusal = step.refusal
    if refusal and _matches(response, refusal.status, refusal.contains):
        return response, StepOutcome.REFUSED
    return response, StepOutcome.UNEXPECTED_RESPONSE


def _matches(response: Response, status: int, text: str) -> bool:
    return response.status == status and text in response.body.decode(errors="replace")


def _fresh_token(session: Session, spec: TokenSpec) -> str | None:
    try:
        response = session.request("GET", spec.path)
        data = _json(response.body)
        value = data.get(spec.field) if isinstance(data, dict) else None
        if response.status != 200 or not isinstance(value, str) or not value:
            return None
        check_request("GET", "/", {spec.header: value})
        return value
    except GuardError:
        return None


def _capture(response: Response, wanted: Mapping[str, str]) -> dict[str, Any] | None:
    data = _json(response.body) if wanted else None
    found = {}
    for name, location in wanted.items():
        value = data
        for key in location.split("."):
            if isinstance(value, dict):
                value = value.get(key)
            elif isinstance(value, list) and re.fullmatch(r"[0-9]{1,6}", key):
                value = value[int(key)] if int(key) < len(value) else None
            else:
                value = None
        if type(value) not in (str, int) or not 1 <= len(str(value)) <= MAX_CAPTURED_LENGTH:
            return None
        found[name] = value
    return found


def _json(body: bytes) -> Any:
    try:
        return json.loads(body)
    except (ValueError, RecursionError):
        return None


def _exchange(
    step: Step,
    response: Response | None,
    outcome: StepOutcome,
    captured: Mapping[str, Any],
    declaration: Declaration,
) -> Exchange:
    path, _, query = step.path.partition("?")
    shown = "/".join(
        part if not part or part in declaration.safe_segments else MASK for part in path.split("/")
    )

    def visible(data: Any) -> dict[str, Any]:
        if not isinstance(data, dict):
            return {}
        return {
            key: _mask(value, captured)
            for key, value in data.items()
            if key in declaration.safe_fields
        }

    return Exchange(
        method=step.method,
        path=f"{shown}?{MASK}" if query else shown,
        request=visible(step.body),
        status=response.status if response else None,
        response=visible(_json(response.body)) if response else {},
        outcome=outcome,
    )


def _mask(value: Any, captured: Mapping[str, Any]) -> Any:
    if str(value) in {str(secret) for secret in captured.values()}:
        return MASK
    if type(value) is int or (isinstance(value, str) and _PLAIN_CODE.fullmatch(value)):
        return value
    return MASK


def _step(data: Any, known: set[str], where: str) -> Step:
    allowed = {"method", "path", "success", "refusal", "headers", "body", "capture"}
    item = _object(data, allowed, where)
    if not _is_shallow(item, MAX_DEPTH) or len(json.dumps(item)) > MAX_STEP_BYTES:
        raise RecipeError(f"{where}: too large")
    success = _object(item.get("success"), {"status"}, f"{where}.success")
    refusal = None
    if "refusal" in item:
        raw = _object(item["refusal"], {"status", "contains"}, f"{where}.refusal")
        contains = _text(raw.get("contains"), f"{where}.refusal.contains")
        refusal = Refusal(_status(raw.get("status"), f"{where}.refusal.status"), contains)
    headers = _texts(item.get("headers", {}), f"{where}.headers")
    capture = _texts(item.get("capture", {}), f"{where}.capture")
    if not all(re.fullmatch(NAME, name) for name in capture):
        raise RecipeError(f"{where}.capture: invalid name")
    if SESSION_HEADERS & {name.lower() for name in headers}:
        raise RecipeError(f"{where}.headers: the session headers are managed by valkeep")
    step = Step(
        method=_text(item.get("method"), f"{where}.method"),
        path=_text(item.get("path"), f"{where}.path"),
        success=_status(success.get("status"), f"{where}.success.status"),
        refusal=refusal,
        headers=headers,
        body=item.get("body"),
        capture=capture,
    )
    used = references([step.path, step.body, headers])
    if used - known:
        raise RecipeError(f"{where}: a reference is not captured by an earlier step")
    try:
        sample = dict.fromkeys(used, "x")
        check_request(step.method, fill_path(step.path, sample), fill(headers, sample))
    except GuardError as error:
        raise RecipeError(f"{where}: {error}") from None
    return step


def _object(data: Any, allowed: set[str], where: str) -> dict[str, Any]:
    if not isinstance(data, dict):
        raise RecipeError(f"{where}: expected an object")
    if not data.keys() <= allowed:
        raise RecipeError(f"{where}: unknown key, expected only {', '.join(sorted(allowed))}")
    return data


def _text(value: Any, where: str) -> str:
    if not isinstance(value, str) or not value:
        raise RecipeError(f"{where}: expected a non-empty string")
    return value


def _texts(value: Any, where: str) -> dict[str, str]:
    if not isinstance(value, dict):
        raise RecipeError(f"{where}: expected an object")
    return {name: _text(item, where) for name, item in value.items()}


def _status(value: Any, where: str) -> int:
    if type(value) is not int or not 100 <= value <= 599:
        raise RecipeError(f"{where}: expected an HTTP status")
    return value


def _is_shallow(value: Any, left: int) -> bool:
    if isinstance(value, dict):
        value = list(value.values())
    if not isinstance(value, list):
        return True
    return left > 0 and all(_is_shallow(item, left - 1) for item in value)
