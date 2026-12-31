"""The only HTTP client in valkeep. It can reach 127.0.0.1 and nothing else.

http.client is used on purpose: it ignores proxy variables and never follows
redirects.
"""

import http.client
import json
import re
from collections.abc import Mapping
from dataclasses import dataclass

HOST = "127.0.0.1"
TIMEOUT_SECONDS = 10.0
MAX_BODY_BYTES = 1024 * 1024
LAB_MARKER_PATH = "/.well-known/valkeep-lab"
LAB_SERVICE = "valkeep-lab"

_METHODS = frozenset({"GET", "POST", "PUT", "PATCH", "DELETE"})
# One leading slash, then printable ASCII without space, backslash or fragment.
_PATH = re.compile(r"/(?!/)[!-\"$-\[\]-~]*")
_HEADER_NAME = re.compile(r"[A-Za-z0-9-]+")
_HEADER_VALUE = re.compile(r"[ -~]*")
_RESERVED_HEADERS = frozenset(
    {"host", "content-length", "transfer-encoding", "connection", "upgrade", "expect"}
)


class GuardError(Exception):
    """The request was refused, or the target could not be reached safely."""


class NoResponse(GuardError):
    """The request was sent or attempted, but no complete response came back."""


@dataclass(frozen=True)
class Response:
    status: int
    headers: tuple[tuple[str, str], ...]
    body: bytes

    def header(self, name: str) -> str | None:
        return next((v for k, v in self.headers if k.lower() == name.lower()), None)


class LocalClient:
    def __init__(self, port: int) -> None:
        if type(port) is not int or not 1 <= port <= 65535:
            raise GuardError("invalid port")
        self._port = port

    def request(
        self,
        method: str,
        path: str,
        headers: Mapping[str, str] | None = None,
        body: bytes | None = None,
    ) -> Response:
        headers = dict(headers or {})
        check_request(method, path, headers)
        connection = http.client.HTTPConnection(HOST, self._port, timeout=TIMEOUT_SECONDS)
        try:
            connection.connect()
            if connection.sock.getpeername()[:2] != (HOST, self._port):
                raise GuardError("connected to an unexpected address")
            connection.request(method, path, body=body, headers=headers)
            raw = connection.getresponse()
            content = raw.read(MAX_BODY_BYTES + 1)
            if len(content) > MAX_BODY_BYTES:
                raise GuardError("response is too large")
            if raw.length:
                raise NoResponse("response was cut short")
            return Response(raw.status, tuple(raw.getheaders()), content)
        except (OSError, http.client.HTTPException) as error:
            raise NoResponse(f"request failed: {type(error).__name__}") from error
        finally:
            connection.close()

    def require_lab(self) -> None:
        """Stop unless the service on this port identifies itself as the lab."""
        response = self.request("GET", LAB_MARKER_PATH)
        try:
            marker = json.loads(response.body)
        except (ValueError, RecursionError):
            marker = None
        if (
            response.status != 200
            or not isinstance(marker, dict)
            or marker.get("service") != LAB_SERVICE
        ):
            raise GuardError("the service on this port is not a valkeep lab")


def check_request(method: str, path: str, headers: Mapping[str, str]) -> None:
    """Raise GuardError unless the request is safe to send."""
    if method not in _METHODS:
        raise GuardError("method not allowed")
    if not _PATH.fullmatch(path):
        raise GuardError("path not allowed")
    for name, value in headers.items():
        if not _HEADER_NAME.fullmatch(name) or not _HEADER_VALUE.fullmatch(value):
            raise GuardError("invalid header")
        if name.lower() in _RESERVED_HEADERS:
            raise GuardError("header not allowed")
