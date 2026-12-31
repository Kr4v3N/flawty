from dataclasses import replace

import pytest

from tests.support import recording_server
from valkeep.declaration import Declaration
from valkeep.guard import LocalClient
from valkeep.session import Session, SetupError


def test_each_session_logs_in_with_a_new_account(shop_port: int, target: Declaration) -> None:
    sessions = [Session(LocalClient(shop_port), target) for _ in range(2)]
    for session in sessions:
        session.open()
        assert session.request("POST", "/payments", {}, b'{"amount": 5}').status == 201
    assert sessions[0].username != sessions[1].username


def test_failed_login_stops_the_setup(shop_port: int, target: Declaration) -> None:
    broken = replace(target, login=replace(target.login, status=299))
    with pytest.raises(SetupError, match="login"):
        Session(LocalClient(shop_port), broken).open()


def test_login_without_a_cookie_stops_the_setup(target: Declaration) -> None:
    def reply(path: str) -> tuple[int, dict[str, str], bytes]:
        return (201 if path == "/accounts" else 200), {}, b"{}"

    with recording_server(reply) as server, pytest.raises(SetupError, match="cookie"):
        Session(LocalClient(server.port), target).open()


def test_renewed_cookie_replaces_the_previous_one(target: Declaration) -> None:
    cookies = iter(["s=1; Path=/", "s=2; Path=/", "s=3; Path=/"])
    with recording_server(lambda path: (200, {"Set-Cookie": next(cookies)}, b"")) as server:
        session = Session(LocalClient(server.port), target)
        session.request("GET", "/a")
        session.request("GET", "/b")
        assert session.cookies == {"s": "2"}


def test_error_does_not_contain_the_password(shop_port: int, target: Declaration) -> None:
    session = Session(LocalClient(shop_port), replace(target, login=target.create))
    with pytest.raises(SetupError) as error:
        session.open()
    assert session.password not in str(error.value)
