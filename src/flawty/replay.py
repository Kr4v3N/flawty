"""Runs the recipe, step by step or several steps at once, and records a masked trace.

The recipe comes from an untrusted caller. It is checked in full before the
first request, and it can only describe paths on the declared target.
"""

import json
import re
import threading
from collections.abc import Mapping
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, replace
from typing import Any

from flawty.declaration import SESSION_HEADERS, Declaration, TokenSpec
from flawty.guard import GuardError, NoResponse, Response, check_request
from flawty.model import StepOutcome
from flawty.session import Session, SetupError
from flawty.template import NAME, fill, fill_path, references

MAX_STEPS = 20
MAX_PARALLEL = 10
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
    parallel: int | None = None
    """Number of the group whose requests leave together. None: the step runs alone."""
    separate: bool = False
    """The group's requests each use their own login of the same account."""


@dataclass(frozen=True)
class _Request:
    path: str
    headers: dict[str, str]
    body: bytes | None


@dataclass(frozen=True)
class Exchange:
    """What the report shows of a step. Only declared fields are kept."""

    method: str
    path: str
    request: dict[str, Any]
    status: int | None
    response: dict[str, Any]
    outcome: StepOutcome
    parallel: int | None


def parse_recipe(data: Any) -> tuple[Step, ...]:
    recipe = _object(data, {"steps"}, "recipe")
    items = recipe.get("steps")
    if not isinstance(items, list) or not 1 <= len(items) <= MAX_STEPS:
        raise RecipeError(f"steps: expected 1 to {MAX_STEPS} steps")
    known: set[str] = set()
    steps: list[Step] = []
    groups = 0
    for number, item in enumerate(items, 1):
        where = f"step {number}"
        if isinstance(item, dict) and "parallel" in item:
            groups += 1
            found = _group(item, known, where, groups)
        else:
            found = [_step(item, known, where)]
        known |= {name for step in found for name in step.capture}
        steps += found
    if len(steps) > MAX_STEPS:
        raise RecipeError(f"steps: expected 1 to {MAX_STEPS} steps, parallel ones included")
    return tuple(steps)


def _group(data: Any, known: set[str], where: str, number: int) -> list[Step]:
    obj = _object(data, {"parallel", "separate_sessions"}, where)
    separate = obj.get("separate_sessions", False)
    if not isinstance(separate, bool):
        raise RecipeError(f"{where}.separate_sessions: expected a boolean")
    items = obj["parallel"]
    if not isinstance(items, list) or not 2 <= len(items) <= MAX_PARALLEL:
        raise RecipeError(f"{where}.parallel: expected 2 to {MAX_PARALLEL} steps")
    # They leave together, so none can use what another one captures.
    steps = [
        replace(_step(item, known, f"{where}.parallel {n}"), parallel=number, separate=separate)
        for n, item in enumerate(items, 1)
    ]
    names = [name for step in steps for name in step.capture]
    if len(names) != len(set(names)):
        raise RecipeError(f"{where}.parallel: two steps capture the same name")
    return steps


def replay(
    session: Session, steps: tuple[Step, ...], declaration: Declaration
) -> tuple[Exchange, ...]:
    """Stop at the first anomaly: later steps would run in an unknown state."""
    captured: dict[str, Any] = {}
    secrets: set[str] = set()  # Every value ever captured, even if replaced since.
    exchanges: list[Exchange] = []
    for group in _groups(steps):
        sessions = _sessions(session, group)
        results: list[tuple[Step, Response | None, StepOutcome]]
        if isinstance(sessions, StepOutcome):
            results = [(group[0], None, sessions)]
        else:
            results = _run(sessions, group, captured, declaration.token)
        secrets |= {str(value) for value in captured.values()}
        exchanges += [
            _exchange(step, response, outcome, secrets, declaration)
            for step, response, outcome in results
        ]
        if any(o not in (StepOutcome.SUCCESS, StepOutcome.REFUSED) for _, _, o in results):
            break
    return tuple(exchanges)


def _groups(steps: tuple[Step, ...]) -> list[list[Step]]:
    groups: list[list[Step]] = []
    for step in steps:
        if step.parallel is not None and groups and groups[-1][0].parallel == step.parallel:
            groups[-1].append(step)
        else:
            groups.append([step])
    return groups


def _sessions(main: Session, steps: list[Step]) -> list[Session] | StepOutcome:
    """One session per step. Shared, unless the group asked each to log in on its own."""
    if not steps[0].separate:
        return [main] * len(steps)
    sessions = [main]
    try:
        for _ in steps[1:]:
            sessions.append(main.again())
    except (SetupError, GuardError):
        return StepOutcome.SESSION_UNAVAILABLE
    # A fresh login that only returns cookies an earlier session already holds is not a
    # distinct session: the shop ignored it, and a race between the two would prove nothing.
    seen = dict(main.cookies)
    for fresh in sessions[1:]:
        if fresh.cookies and all(seen.get(name) == value for name, value in fresh.cookies.items()):
            return StepOutcome.SESSION_UNAVAILABLE
        seen.update(fresh.cookies)
    return sessions


def _run(
    sessions: list[Session], steps: list[Step], captured: dict[str, Any], token: TokenSpec | None
) -> list[tuple[Step, Response | None, StepOutcome]]:
    """Prepare every request, then send them together. If one is not ready, none leaves."""
    requests = []
    for session, step in zip(sessions, steps, strict=True):
        request = _prepare(session, step, captured, token)
        if isinstance(request, StepOutcome):
            return [(step, None, request)]
        requests.append(request)
    if len(steps) == 1:
        answers = [_send(sessions[0], steps[0], requests[0])]
    else:
        answers = _send_together(sessions, steps, requests)
    return [
        (step, None, answer)
        if isinstance(answer, StepOutcome)
        else (step, answer, _judge(step, answer, captured, token))
        for step, answer in zip(steps, answers, strict=True)
    ]


def _send_together(
    sessions: list[Session], steps: list[Step], requests: list[_Request]
) -> list[Response | StepOutcome]:
    start = threading.Barrier(len(steps))

    def send(session: Session, step: Step, request: _Request) -> Response | StepOutcome:
        start.wait()
        return _send(session, step, request)

    with ThreadPoolExecutor(len(steps)) as pool:
        try:
            return list(pool.map(send, sessions, steps, requests))
        except BaseException:
            start.abort()  # Otherwise the workers already started would wait forever.
            raise


def _prepare(
    session: Session, step: Step, captured: Mapping[str, Any], token: TokenSpec | None
) -> _Request | StepOutcome:
    if references([step.path, step.body, dict(step.headers)]) - captured.keys():
        return StepOutcome.CAPTURE_MISSING
    headers = {name: str(fill(value, captured)) for name, value in step.headers.items()}
    body = None
    if step.body is not None:
        body = json.dumps(fill(step.body, captured)).encode()
        headers.setdefault("Content-Type", "application/json")
    if token and step.method != "GET":
        fresh = _fresh_token(session, token)
        if fresh is None:
            return StepOutcome.TOKEN_UNHANDLED
        headers = {k: v for k, v in headers.items() if k.lower() != token.header.lower()}
        headers[token.header] = fresh
    try:
        path = fill_path(step.path, captured)
        check_request(step.method, path, headers)
        return _Request(path, headers, body)
    except (GuardError, UnicodeEncodeError):
        return StepOutcome.BLOCKED


def _send(session: Session, step: Step, request: _Request) -> Response | StepOutcome:
    try:
        return session.request(step.method, request.path, request.headers, request.body)
    except NoResponse:
        return StepOutcome.NO_RESPONSE
    except (GuardError, UnicodeEncodeError):
        return StepOutcome.BLOCKED


def _judge(
    step: Step, response: Response, captured: dict[str, Any], token: TokenSpec | None
) -> StepOutcome:
    if token and _matches(response, token.rejected_status, token.rejected_contains):
        return StepOutcome.TOKEN_UNHANDLED
    if response.status == step.success:
        found = _capture(response, step.capture)
        if found is None:
            return StepOutcome.CAPTURE_MISSING
        captured.update(found)
        return StepOutcome.SUCCESS
    refusal = step.refusal
    if refusal and _matches(response, refusal.status, refusal.contains):
        return StepOutcome.REFUSED
    return StepOutcome.UNEXPECTED_RESPONSE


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
    secrets: set[str],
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
            key: _mask(value, secrets)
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
        parallel=step.parallel,
    )


def _mask(value: Any, secrets: set[str]) -> Any:
    if str(value) in secrets:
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
        raise RecipeError(f"{where}.headers: the session headers are managed by flawty")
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
