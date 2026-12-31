import http.client
import json
import socket
from typing import Any

import pytest

from tests.support import recording_server
from valkeep.guard import LAB_MARKER_PATH, MAX_BODY_BYTES, GuardError, LocalClient, NoResponse


def test_sends_the_request_and_returns_the_response() -> None:
    with recording_server(lambda path: (201, {"X-Test": "yes"}, b"done")) as server:
        response = LocalClient(server.port).request("POST", "/pay?x=1", body=b"{}")
    assert (response.status, response.body) == (201, b"done")
    assert response.header("x-test") == "yes"
    assert (server.paths, server.bodies) == (["/pay?x=1"], [b"{}"])


@pytest.mark.parametrize(
    "path",
    [
        "",
        "pay",
        "//example.com/",
        "/\\example.com/",
        "http://example.com/",
        "@example.com/",
        "/pay\r\nX-Injected: 1",
        "/pay me",
        "/é",
        "/pay#fragment",
    ],
)
def test_anything_but_a_plain_path_is_refused(path: str) -> None:
    with recording_server() as server:
        with pytest.raises(GuardError):
            LocalClient(server.port).request("GET", path)
    assert server.paths == []


@pytest.mark.parametrize(
    "headers", [{"Host": "example.com"}, {"transfer-encoding": "chunked"}, {"X-A": "1\r\nX-B: 2"}]
)
def test_headers_that_change_routing_or_framing_are_refused(headers: dict[str, str]) -> None:
    with recording_server() as server:
        with pytest.raises(GuardError):
            LocalClient(server.port).request("GET", "/", headers=headers)
    assert server.paths == []


def test_unknown_method_is_refused() -> None:
    with recording_server() as server, pytest.raises(GuardError):
        LocalClient(server.port).request("CONNECT", "/")


@pytest.mark.parametrize("port", [0, 65536, True, "80"])
def test_invalid_port_is_refused(port: Any) -> None:
    with pytest.raises(GuardError):
        LocalClient(port)


def test_redirect_is_returned_and_not_followed() -> None:
    with recording_server() as other:
        location = {"Location": f"http://127.0.0.1:{other.port}/stolen"}
        with recording_server(lambda path: (302, location, b"")) as server:
            assert LocalClient(server.port).request("GET", "/").status == 302
    assert (len(server.paths), other.paths) == (1, [])


def test_proxy_variables_are_ignored(monkeypatch: pytest.MonkeyPatch) -> None:
    with recording_server() as proxy, recording_server() as server:
        for name in ("HTTP_PROXY", "http_proxy", "ALL_PROXY", "all_proxy"):
            monkeypatch.setenv(name, f"http://127.0.0.1:{proxy.port}")
        monkeypatch.delenv("NO_PROXY", raising=False)
        monkeypatch.delenv("no_proxy", raising=False)
        LocalClient(server.port).request("GET", "/")
    assert (len(server.paths), proxy.paths) == (1, [])


def test_connection_to_another_address_is_dropped_before_sending(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    try:
        elsewhere = recording_server(host="127.0.0.2")
        with elsewhere as other:

            def connect(self: http.client.HTTPConnection) -> None:
                self.sock = socket.create_connection(("127.0.0.2", other.port))

            monkeypatch.setattr(http.client.HTTPConnection, "connect", connect)
            with pytest.raises(GuardError, match="unexpected address"):
                LocalClient(other.port).request("GET", "/")
        assert other.paths == []
    except OSError:
        pytest.skip("127.0.0.2 is not available on this system")


def test_oversized_response_is_refused() -> None:
    big = b"x" * (MAX_BODY_BYTES + 1)
    with recording_server(lambda path: (200, {}, big)) as server, pytest.raises(GuardError):
        LocalClient(server.port).request("GET", "/")


def test_unreachable_target_is_a_guard_error() -> None:
    with recording_server() as server:
        port = server.port
    with pytest.raises(GuardError):
        LocalClient(port).request("GET", "/")


def test_lab_marker_is_accepted() -> None:
    marker = json.dumps({"service": "valkeep-lab"}).encode()
    with recording_server(lambda path: (200, {}, marker)) as server:
        LocalClient(server.port).require_lab()
    assert server.paths == [LAB_MARKER_PATH]


@pytest.mark.parametrize(
    "reply",
    [
        (200, b'{"service":"other"}'),
        (200, b"not json"),
        (200, b"[]"),
        (404, b'{"service":"valkeep-lab"}'),
    ],
)
def test_service_without_the_lab_marker_is_refused(reply: tuple[int, bytes]) -> None:
    with recording_server(lambda path: (reply[0], {}, reply[1])) as server:
        with pytest.raises(GuardError, match="not a valkeep lab"):
            LocalClient(server.port).require_lab()


def test_unreachable_target_is_told_apart_from_a_refused_request() -> None:
    with recording_server() as server:
        port = server.port
    with pytest.raises(NoResponse):
        LocalClient(port).request("GET", "/")
    with pytest.raises(GuardError) as error:
        LocalClient(port).request("GET", "//x")
    assert not isinstance(error.value, NoResponse)


def test_truncated_response_is_not_a_response() -> None:
    with recording_server(lambda path: (200, {"Content-Length": "500"}, b"partial")) as server:
        with pytest.raises(NoResponse):
            LocalClient(server.port).request("GET", "/")


def test_deeply_nested_marker_is_refused() -> None:
    with recording_server(lambda path: (200, {}, b"[" * 100_000)) as server:
        with pytest.raises(GuardError, match="not a valkeep lab"):
            LocalClient(server.port).require_lab()
