import json
import threading
import time
from collections.abc import Callable
from dataclasses import replace
from typing import Any
from urllib.parse import quote

import pytest

from flawty.declaration import Declaration, TokenSpec
from flawty.guard import LocalClient, NoResponse
from flawty.model import StepOutcome
from flawty.replay import MASK, MAX_STEPS, Exchange, RecipeError, parse_recipe, replay
from flawty.session import Session
from tests.support import Reply, recording_server

PAY = {
    "method": "POST",
    "path": "/payments",
    "body": {"amount": 5000},
    "success": {"status": 201},
    "capture": {"payment": "payment_id"},
}
REFUND = {
    "method": "POST",
    "path": "/payments/${payment}/refunds",
    "body": {"amount": 5000},
    "success": {"status": 201},
    "refusal": {"status": 409, "contains": "refund_exceeds_payment"},
}


PLAIN = {"method": "POST", "path": "/plain", "success": {"status": 201}}


@pytest.fixture
def target(target: Declaration) -> Declaration:
    """Most tests here answer every path the same way, so they do without a token."""
    return replace(target, token=None)


def steps(*items: Any) -> dict[str, Any]:
    return {"steps": list(items)}


def together(*items: Any) -> dict[str, Any]:
    return {"parallel": list(items)}


def run(
    target: Declaration, recipe: Any, reply: Callable[[str], Reply]
) -> tuple[list[StepOutcome], tuple[Exchange, ...], list[str], list[bytes]]:
    with recording_server(reply) as server:
        session = Session(LocalClient(server.port), target)
        exchanges = replay(session, parse_recipe(recipe), target)
    return [e.outcome for e in exchanges], exchanges, server.paths, server.bodies


def answer(status: int, data: Any) -> Reply:
    return status, {}, json.dumps(data).encode()


@pytest.mark.parametrize(
    "recipe",
    [
        None,
        {},
        steps(),
        steps(*[PAY] * (MAX_STEPS + 1)),
        {**steps(PAY), "host": "example.com"},
        steps({**PAY, "url": "http://example.com"}),
        steps({**PAY, "method": "CONNECT"}),
        steps({**PAY, "path": "http://example.com/"}),
        steps({**PAY, "path": "//example.com/"}),
        steps({**PAY, "success": {}}),
        steps({**PAY, "success": {"status": "201"}}),
        steps({**PAY, "refusal": {"status": 409}}),
        steps({**PAY, "refusal": {"status": 409, "contains": ""}}),
        steps({**PAY, "capture": {"Bad Name": "id"}}),
        steps({**PAY, "headers": {"Authorization": "x"}}),
        steps({**PAY, "headers": {"cookie": "x"}}),
        steps({**PAY, "headers": {"Host": "example.com"}}),
        steps({**PAY, "body": "x" * 70000}),
        steps(REFUND),
        steps(REFUND, PAY),
        steps(PAY, {**REFUND, "path": "${payment}"}),
        steps(together()),
        steps(together(PAY)),
        steps(together(*[PLAIN] * 11)),
        steps(*[together(*[PLAIN] * 7)] * 3),
        steps(together(PLAIN, together(PLAIN, PLAIN))),
        steps({**together(PLAIN, PLAIN), "method": "POST"}),
        steps({"parallel": 2}),
        steps(together(PAY, REFUND)),
        steps(together(PAY, PAY)),
    ],
)
def test_invalid_recipe_is_refused_before_any_request(recipe: Any) -> None:
    with pytest.raises(RecipeError):
        parse_recipe(recipe)


def test_deeply_nested_body_is_refused() -> None:
    body: Any = 1
    for _ in range(100_000):
        body = [body]
    with pytest.raises(RecipeError):
        parse_recipe(steps({**PAY, "body": body}))


def test_captured_value_is_used_in_later_steps(target: Declaration) -> None:
    refund = {**REFUND, "body": {"amount": "${paid}"}}
    pay = {**PAY, "capture": {"payment": "data.items.0.id", "paid": "data.paid"}}
    data = {"data": {"items": [{"id": "p1"}], "paid": 7}}
    outcomes, _, paths, bodies = run(target, steps(pay, refund), lambda path: answer(201, data))
    assert outcomes == [StepOutcome.SUCCESS] * 2
    assert paths == ["/payments", "/payments/p1/refunds"]
    assert json.loads(bodies[1]) == {"amount": 7}


def test_declared_refusal_continues(target: Declaration) -> None:
    def reply(path: str) -> Reply:
        if path == "/payments":
            return answer(201, {"payment_id": "p1"})
        return answer(409, {"error": "refund_exceeds_payment"})

    outcomes, _, _, _ = run(target, steps(PAY, REFUND, REFUND), reply)
    assert outcomes == [StepOutcome.SUCCESS, StepOutcome.REFUSED, StepOutcome.REFUSED]


@pytest.mark.parametrize(
    ("reply", "expected"),
    [
        (answer(500, {}), StepOutcome.UNEXPECTED_RESPONSE),
        (answer(409, {"error": "maintenance"}), StepOutcome.UNEXPECTED_RESPONSE),
        (answer(201, {"other": 1}), StepOutcome.CAPTURE_MISSING),
        (answer(201, {"payment_id": {"nested": 1}}), StepOutcome.CAPTURE_MISSING),
        (answer(201, {"payment_id": ""}), StepOutcome.CAPTURE_MISSING),
        ((201, {}, b"not json"), StepOutcome.CAPTURE_MISSING),
    ],
)
def test_first_anomaly_stops_the_replay(
    target: Declaration, reply: Reply, expected: StepOutcome
) -> None:
    pay = {**PAY, "refusal": {"status": 409, "contains": "refused"}}
    outcomes, _, paths, _ = run(target, steps(pay, REFUND), lambda path: reply)
    assert (outcomes, len(paths)) == ([expected], 1)


def test_value_missing_after_a_refusal_is_an_anomaly(target: Declaration) -> None:
    pay = {**PAY, "refusal": {"status": 409, "contains": "no"}}
    outcomes, _, paths, _ = run(target, steps(pay, REFUND), lambda path: answer(409, "no"))
    assert outcomes == [StepOutcome.REFUSED, StepOutcome.CAPTURE_MISSING]
    assert len(paths) == 1


def test_target_without_an_answer_is_reported(target: Declaration) -> None:
    with recording_server() as server:
        port = server.port
    session = Session(LocalClient(port), target)
    exchanges = replay(session, parse_recipe(steps(PAY)), target)
    assert [e.outcome for e in exchanges] == [StepOutcome.NO_RESPONSE]


@pytest.mark.parametrize("value", ["http://example.com/", "//example.com/", "/x\r\nHost: y"])
def test_captured_address_never_leaves_the_target(target: Declaration, value: str) -> None:
    follow = {"method": "GET", "path": "/${payment}", "success": {"status": 201}}
    outcomes, _, paths, _ = run(
        target, steps(PAY, follow), lambda path: answer(201, {"payment_id": value})
    )
    assert outcomes == [StepOutcome.SUCCESS, StepOutcome.SUCCESS]
    assert paths == ["/payments", "/" + quote(value, safe="")]


def test_captured_value_cannot_inject_a_header(target: Declaration) -> None:
    follow = {**REFUND, "headers": {"X-Key": "${payment}"}}
    outcomes, _, paths, _ = run(
        target, steps(PAY, follow), lambda path: answer(201, {"payment_id": "a\r\nX-B: c"})
    )
    assert outcomes[-1] is StepOutcome.BLOCKED
    assert len(paths) == 1


def test_trace_keeps_only_declared_fields(target: Declaration) -> None:
    pay = {
        **PAY,
        "path": "/payments/hunter2?token=hunter2",
        "body": {"amount": 5000, "api_key": "hunter2", "error": "hunter2"},
        "headers": {"X-Key": "hunter2"},
    }
    data = {
        "payment_id": "hunter2",
        "amount": 5000,
        "error": "refund_exceeds_payment",
        "hunter2": 1,
        "nested": {"amount": "hunter2"},
    }
    _, exchanges, _, _ = run(target, steps(pay), lambda path: answer(201, data))
    assert "hunter2" not in repr(exchanges)
    assert exchanges[0].path == f"/payments/{MASK}?{MASK}"
    assert exchanges[0].request == {"amount": 5000, "error": MASK}
    assert exchanges[0].response == {"amount": 5000, "error": "refund_exceeds_payment"}


def test_captured_value_is_masked_even_in_a_declared_field(target: Declaration) -> None:
    def reply(path: str) -> Reply:
        if path == "/payments":
            return answer(201, {"payment_id": "topsecret"})
        return answer(201, {"error": "topsecret", "amount": 5000})

    _, exchanges, _, _ = run(target, steps(PAY, REFUND), reply)
    assert "topsecret" not in repr(exchanges)
    assert exchanges[1].path == f"/payments/{MASK}/refunds"


def test_nothing_is_safe_by_default(target: Declaration) -> None:
    closed = replace(target, safe_fields=frozenset(), safe_segments=frozenset())
    _, exchanges, _, _ = run(closed, steps(PAY), lambda path: answer(201, {"payment_id": "x"}))
    assert (exchanges[0].path, exchanges[0].request, exchanges[0].response) == (f"/{MASK}", {}, {})


def with_token(target: Declaration) -> Declaration:
    spec = TokenSpec("/token", "token", "X-Action-Token", 403, "invalid_token")
    return replace(target, token=spec)


def test_each_action_gets_a_fresh_token(target: Declaration) -> None:
    tokens = iter(["t1", "t2"])

    def reply(path: str) -> Reply:
        if path == "/token":
            return answer(200, {"token": next(tokens)})
        return answer(201, {"payment_id": "p1"})

    read = {"method": "GET", "path": "/payments", "success": {"status": 201}}
    own = {**PAY, "headers": {"x-action-token": "stale"}}
    with recording_server(reply) as server:
        declared = with_token(target)
        session = Session(LocalClient(server.port), declared)
        exchanges = replay(session, parse_recipe(steps(own, read, REFUND)), declared)
    assert [e.outcome for e in exchanges] == [StepOutcome.SUCCESS] * 3
    assert server.paths == ["/token", "/payments", "/payments", "/token", "/payments/p1/refunds"]
    assert [h.get_all("X-Action-Token") for h in server.headers] == [
        None,
        ["t1"],
        None,
        None,
        ["t2"],
    ]


@pytest.mark.parametrize(
    "token_reply",
    [answer(500, {}), answer(200, {}), (200, {}, b"x"), answer(200, {"token": "a\r\nX: b"})],
)
def test_unavailable_token_stops_before_the_action(target: Declaration, token_reply: Reply) -> None:
    outcomes, _, paths, _ = run(with_token(target), steps(PAY), lambda path: token_reply)
    assert (outcomes, paths) == ([StepOutcome.TOKEN_UNHANDLED], ["/token"])


def test_rejected_token_is_never_taken_for_a_business_refusal(target: Declaration) -> None:
    pay = {**PAY, "refusal": {"status": 403, "contains": "invalid"}}

    def reply(path: str) -> Reply:
        return answer(200, {"token": "t"}) if path == "/token" else answer(403, "invalid_token")

    outcomes, _, _, _ = run(with_token(target), steps(pay), reply)
    assert outcomes == [StepOutcome.TOKEN_UNHANDLED]


def test_captured_text_that_cannot_be_encoded_is_blocked(target: Declaration) -> None:
    outcomes, _, paths, _ = run(
        target, steps(PAY, REFUND), lambda path: (201, {}, b'{"payment_id": "\\ud800"}')
    )
    assert (outcomes[-1], paths) == (StepOutcome.BLOCKED, ["/payments"])


def test_parallel_steps_are_in_flight_at_the_same_time(target: Declaration) -> None:
    both = threading.Barrier(2, timeout=5)

    def reply(path: str) -> Reply:
        both.wait()  # Answers only once the two requests have arrived.
        return answer(201, {})

    outcomes, exchanges, _, _ = run(target, steps(together(PLAIN, PLAIN)), reply)
    assert outcomes == [StepOutcome.SUCCESS] * 2
    assert [e.parallel for e in exchanges] == [1, 1]


def test_groups_are_numbered_and_other_steps_run_alone(target: Declaration) -> None:
    recipe = steps(PLAIN, together(PLAIN, PLAIN), together(PLAIN, PLAIN), PLAIN)
    _, exchanges, _, _ = run(target, recipe, lambda path: answer(201, {}))
    assert [e.parallel for e in exchanges] == [None, 1, 1, 2, 2, None]


def test_every_parallel_outcome_counts_and_an_anomaly_stops_after_the_group(
    target: Declaration,
) -> None:
    def reply(path: str) -> Reply:
        return answer({"/a": 500, "/b": 409, "/c": 201}[path], {"error": "no"})

    group = together(
        *(
            {**PLAIN, "path": p, "refusal": {"status": 409, "contains": "no"}}
            for p in "/a /b /c".split()
        )
    )
    outcomes, _, paths, _ = run(target, steps(group, PLAIN), reply)
    assert outcomes == [
        StepOutcome.UNEXPECTED_RESPONSE,
        StepOutcome.REFUSED,
        StepOutcome.SUCCESS,
    ]
    assert sorted(paths) == ["/a", "/b", "/c"]


def test_values_captured_in_a_group_are_used_after_it(target: Declaration) -> None:
    def reply(path: str) -> Reply:
        return answer(201, {"id": path.strip("/")})

    group = together(
        {**PLAIN, "path": "/a", "capture": {"one": "id"}},
        {**PLAIN, "path": "/b", "capture": {"two": "id"}},
    )
    last = {**PLAIN, "path": "/${one}/${two}"}
    _, _, paths, _ = run(target, steps(group, last), reply)
    assert paths[-1] == "/a/b"


def test_each_parallel_step_gets_its_own_token_before_any_of_them_leaves(
    target: Declaration,
) -> None:
    tokens = iter(["t1", "t2"])

    def reply(path: str) -> Reply:
        return answer(200, {"token": next(tokens)}) if path == "/token" else answer(201, {})

    with recording_server(reply) as server:
        declared = with_token(target)
        session = Session(LocalClient(server.port), declared)
        replay(session, parse_recipe(steps(together(PLAIN, PLAIN))), declared)
    assert server.paths == ["/token", "/token", "/plain", "/plain"]
    assert sorted(str(h["X-Action-Token"]) for h in server.headers[2:]) == ["t1", "t2"]


def test_nothing_leaves_when_one_parallel_step_cannot_be_prepared(target: Declaration) -> None:
    replies = iter([answer(200, {"token": "t1"}), answer(500, {})])
    group = steps(together(PLAIN, PLAIN), PLAIN)
    outcomes, _, paths, _ = run(with_token(target), group, lambda path: next(replies))
    assert outcomes == [StepOutcome.TOKEN_UNHANDLED]
    assert paths == ["/token", "/token"]


def test_a_group_can_hold_ten_steps(target: Declaration) -> None:
    outcomes, _, _, _ = run(target, steps(together(*[PLAIN] * 10)), lambda path: answer(201, {}))
    assert outcomes == [StepOutcome.SUCCESS] * 10


def test_nothing_leaves_when_a_captured_value_makes_a_bad_header(target: Declaration) -> None:
    group = together(PLAIN, {**PLAIN, "headers": {"X-A": "${payment}"}})
    outcomes, _, paths, _ = run(
        target, steps(PAY, group), lambda path: answer(201, {"payment_id": "a\nb"})
    )
    assert (outcomes[-1], paths) == (StepOutcome.BLOCKED, ["/payments"])


def test_no_request_leaves_before_every_worker_is_ready(
    target: Declaration, monkeypatch: pytest.MonkeyPatch
) -> None:
    started: list[float] = []
    arrived: list[float] = []
    original = threading.Thread.start

    def slow_start(thread: threading.Thread) -> None:
        if thread.name.startswith("ThreadPoolExecutor"):
            time.sleep(0.2)
            started.append(time.monotonic())
        original(thread)

    def reply(path: str) -> Reply:
        arrived.append(time.monotonic())
        return answer(201, {})

    monkeypatch.setattr(threading.Thread, "start", slow_start)
    run(target, steps(together(PLAIN, PLAIN)), reply)
    assert len(started) == 2
    assert min(arrived) >= max(started)


def test_a_worker_that_cannot_start_does_not_block_the_replay(
    target: Declaration, monkeypatch: pytest.MonkeyPatch
) -> None:
    count = 0
    original = threading.Thread.start

    def failing_start(thread: threading.Thread) -> None:
        nonlocal count
        if thread.name.startswith("ThreadPoolExecutor"):
            count += 1
            if count == 2:
                raise RuntimeError("can't start new thread")
        original(thread)

    caught: list[BaseException] = []

    def attempt() -> None:
        try:
            run(target, steps(together(PLAIN, PLAIN)), lambda path: answer(201, {}))
        except RuntimeError as error:
            caught.append(error)

    monkeypatch.setattr(threading.Thread, "start", failing_start)
    worker = threading.Thread(target=attempt, daemon=True)
    worker.start()
    worker.join(5)
    assert not worker.is_alive()
    assert len(caught) == 1


def test_a_value_captured_again_stays_masked(target: Declaration) -> None:
    def reply(path: str) -> Reply:
        value = "new" if path == "/b" else "topsecret"
        return answer(201, {"id": value, "error": "topsecret"})

    capture = {"x": "id"}
    group = together({**PLAIN, "path": "/a"}, {**PLAIN, "path": "/b", "capture": capture})
    _, exchanges, _, _ = run(target, steps({**PLAIN, "capture": capture}, group), reply)
    assert "topsecret" not in repr(exchanges)


def apart(*items: Any) -> dict[str, Any]:
    return {"parallel": list(items), "separate_sessions": True}


def logins(*cookies: str) -> Callable[[str], Reply]:
    """A shop that gives the next cookie at each login, and accepts everything else."""
    left = iter(cookies)

    def reply(path: str) -> Reply:
        if path == "/login":
            return 200, {"Set-Cookie": next(left)}, b"{}"
        if path == "/token":
            return answer(200, {"token": "t"})
        return answer(201, {})

    return reply


def run_apart(
    target: Declaration, recipe: Any, reply: Callable[[str], Reply]
) -> tuple[list[StepOutcome], list[tuple[str, str]]]:
    """Outcomes, then the path and the cookie of each request made after the opening."""
    with recording_server(reply) as server:
        session = Session(LocalClient(server.port), target)
        session.open()
        opening = len(server.paths)
        exchanges = replay(session, parse_recipe(recipe), target)
    seen = zip(server.paths, (str(h["Cookie"]) for h in server.headers), strict=True)
    return [e.outcome for e in exchanges], list(seen)[opening:]


@pytest.mark.parametrize("value", [None, 1, "true", []])
def test_separate_sessions_must_be_a_boolean(value: Any) -> None:
    with pytest.raises(RecipeError, match="separate_sessions"):
        parse_recipe(steps({"parallel": [PLAIN, PLAIN], "separate_sessions": value}))


def test_separate_sessions_only_applies_to_a_group() -> None:
    with pytest.raises(RecipeError):
        parse_recipe(steps({**PLAIN, "separate_sessions": True}))


@pytest.mark.parametrize("option", [{}, {"separate_sessions": False}])
def test_sessions_are_shared_unless_asked(target: Declaration, option: dict[str, Any]) -> None:
    recipe = steps({**together(PLAIN, PLAIN), **option})
    outcomes, seen = run_apart(target, recipe, logins("s=1"))
    assert outcomes == [StepOutcome.SUCCESS] * 2
    assert seen == [("/plain", "s=1")] * 2


def test_each_step_has_its_own_session_then_the_first_one_goes_on(target: Declaration) -> None:
    recipe = steps(apart(PLAIN, PLAIN, PLAIN), {**PLAIN, "path": "/after"})
    outcomes, seen = run_apart(target, recipe, logins("s=1", "s=2", "s=3"))
    assert outcomes == [StepOutcome.SUCCESS] * 4
    assert seen[:2] == [("/login", "None")] * 2
    assert sorted(seen[2:5]) == [("/plain", "s=1"), ("/plain", "s=2"), ("/plain", "s=3")]
    assert seen[5:] == [("/after", "s=1")]


def test_each_token_is_asked_by_the_session_that_uses_it(target: Declaration) -> None:
    outcomes, seen = run_apart(with_token(target), steps(apart(PLAIN, PLAIN)), logins("s=1", "s=2"))
    assert outcomes == [StepOutcome.SUCCESS] * 2
    assert seen[:3] == [("/login", "None"), ("/token", "s=1"), ("/token", "s=2")]
    assert sorted(seen[3:]) == [("/plain", "s=1"), ("/plain", "s=2")]


@pytest.mark.parametrize(
    "cookies",
    [
        ("s=1", "s=1"),  # The first session again.
        ("s=1", "s=2", "s=2"),  # The second session again.
        ("s=1", "s=2", "s=1"),  # The first one again, after another one.
    ],
)
def test_nothing_leaves_when_a_login_gives_a_session_already_used(
    target: Declaration, cookies: tuple[str, ...]
) -> None:
    group = apart(*[PLAIN] * len(cookies))
    outcomes, seen = run_apart(target, steps(group, PLAIN), logins(*cookies))
    assert outcomes == [StepOutcome.SESSION_UNAVAILABLE]
    assert {path for path, _ in seen} == {"/login"}


def test_a_session_already_used_is_seen_even_if_it_received_more_cookies(
    target: Declaration,
) -> None:
    def reply(path: str) -> Reply:
        return 201 if path != "/login" else 200, {"Set-Cookie": given[path]}, b"{}"

    given = {"/accounts": "a=1", "/login": "s=1", "/plain": "cart=1"}
    outcomes, seen = run_apart(target, steps(PLAIN, apart(PLAIN, PLAIN)), reply)
    assert outcomes == [StepOutcome.SUCCESS, StepOutcome.SESSION_UNAVAILABLE]
    assert [path for path, _ in seen] == ["/plain", "/login"]


@pytest.mark.parametrize("failure", [(429, {}, b"{}"), (200, {}, b"{}"), (302, {}, b"")])
def test_nothing_leaves_when_a_new_login_fails(target: Declaration, failure: Reply) -> None:
    accept = logins("s=1")
    count = iter(range(9))

    def reply(path: str) -> Reply:
        return failure if path == "/login" and next(count) else accept(path)

    outcomes, seen = run_apart(target, steps(apart(PLAIN, PLAIN), PLAIN), reply)
    assert outcomes == [StepOutcome.SESSION_UNAVAILABLE]
    assert [path for path, _ in seen] == ["/login"]


def test_nothing_leaves_when_a_new_login_gets_no_answer(
    target: Declaration, monkeypatch: pytest.MonkeyPatch
) -> None:
    def silent(self: Session) -> Session:
        raise NoResponse("no answer")

    monkeypatch.setattr(Session, "again", silent)
    outcomes, seen = run_apart(target, steps(apart(PLAIN, PLAIN)), logins("s=1"))
    assert (outcomes, seen) == ([StepOutcome.SESSION_UNAVAILABLE], [])
