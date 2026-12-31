"""A brand-new account on the target, logged in."""

import json
import secrets
from collections.abc import Mapping
from http.cookies import CookieError, SimpleCookie

from flawty.declaration import Call, Declaration
from flawty.guard import LocalClient, Response
from flawty.template import fill, fill_path


class SetupError(Exception):
    """The trial could not start. No verdict is possible."""


class Session:
    def __init__(self, client: LocalClient, declaration: Declaration) -> None:
        self._client = client
        self._declaration = declaration
        self.username = f"vk-{secrets.token_hex(8)}"
        self.password = secrets.token_hex(16)
        self.cookies: dict[str, str] = {}

    def open(self) -> None:
        self._setup("account creation", self._declaration.create)
        self._setup("login", self._declaration.login)
        if not self.cookies:
            raise SetupError("login did not return a session cookie")

    def again(self) -> "Session":
        """Another session of the same account: log in afresh, no second sign-up."""
        other = Session(self._client, self._declaration)
        other.username = self.username
        other.password = self.password
        other._setup("login", self._declaration.login)
        if not other.cookies:
            raise SetupError("login did not return a session cookie")
        return other

    def request(
        self,
        method: str,
        path: str,
        headers: Mapping[str, str] | None = None,
        body: bytes | None = None,
    ) -> Response:
        """Send a request as this account and keep the cookies it returns."""
        sent = dict(headers or {})
        cookies = dict(self.cookies)  # A copy: a request sent at the same time may add one.
        if cookies:
            sent["Cookie"] = "; ".join(f"{name}={value}" for name, value in cookies.items())
        response = self._client.request(method, path, sent, body)
        for name, value in response.headers:
            if name.lower() == "set-cookie":
                self._store(value)
        return response

    def _store(self, header: str) -> None:
        try:
            parsed = SimpleCookie(header)
        except CookieError:
            return
        self.cookies.update({name: morsel.coded_value for name, morsel in parsed.items()})

    def _setup(self, label: str, call: Call) -> None:
        values = {"username": self.username, "password": self.password}
        body = None if call.body is None else json.dumps(fill(call.body, values)).encode()
        headers = {} if body is None else {"Content-Type": "application/json"}
        response = self.request(call.method, fill_path(call.path, values), headers, body)
        if response.status != call.status:
            raise SetupError(f"{label} failed with status {response.status}")
