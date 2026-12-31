"""A tiny shop with deliberate flaws, and decoys that only look like flaws.

docs/lab-traps.md lists them all. Set FLAWTY_LAB_FIXED=1 to repair the flaws.
The decoys are normal behavior, so they stay in both modes.
"""

import hmac
import json
import os
import re
import secrets
import sqlite3
import sys
import threading
import time
from collections.abc import Iterator
from contextlib import contextmanager
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any

CURRENCY = "EUR"
MAX_BODY_BYTES = 64 * 1024
MAX_AMOUNT = 10**9
COUPON = "WELCOME10"  # 10% off, meant to be used once per account.
# Authoritative catalogue prices, in minor units. The client never sets these.
PRODUCTS = {"mug": 1500, "poster": 2500, "sticker": 500}
BANK_SECONDS = 0.1
# What the ledger ends up saying after a refund was accepted. An accepted refund can fail.
DESTINATIONS = {"card": "settled", "bank_transfer": "pending", "expired_card": "failed"}

PAGE = (Path(__file__).parent / "index.html").read_bytes()
PICTURES = {
    f"/images/{file.name}": file.read_bytes()
    for file in (Path(__file__).parent / "images").glob("*.webp")
}
PAGE_HEADERS = {
    "Content-Type": "text/html; charset=utf-8",
    "Content-Security-Policy": (
        "default-src 'none'; style-src 'unsafe-inline'; script-src 'unsafe-inline';"
        " connect-src 'self'; img-src 'self' data:; base-uri 'none'; frame-ancestors 'none'"
    ),
}

_SCHEMA = """
CREATE TABLE accounts (id INTEGER PRIMARY KEY, username TEXT UNIQUE, password TEXT);
CREATE TABLE sessions (token TEXT PRIMARY KEY, account_id INTEGER);
CREATE TABLE tokens (token TEXT PRIMARY KEY, account_id INTEGER);
CREATE TABLE entries (
    id TEXT PRIMARY KEY, account_id INTEGER, type TEXT, status TEXT,
    amount INTEGER, currency TEXT, payment_id TEXT
);
CREATE TABLE orders (payment_id TEXT PRIMARY KEY, account_id INTEGER, price INTEGER, coupon TEXT);
CREATE TABLE cancellations (payment_id TEXT PRIMARY KEY);
CREATE TABLE lines (payment_id TEXT, sku TEXT, unit_price INTEGER, quantity INTEGER);
"""

Answer = tuple[int, dict[str, Any] | None, dict[str, str]]


class ShopError(Exception):
    def __init__(self, status: int, code: str) -> None:
        super().__init__(code)
        self.status = status
        self.code = code


class Shop:
    """Business logic. Callers must hold the lock."""

    def __init__(self, ledger_token: str, fixed: bool, session_lock: bool = False) -> None:
        if not ledger_token:
            raise ValueError("the ledger token must not be empty")
        self.lock = threading.Lock()
        self._ledger_token = ledger_token
        self._fixed = fixed
        self._session_lock = session_lock
        self._session_locks: dict[str, threading.Lock] = {}
        self._locks_guard = threading.Lock()
        self._db = self._new_database()

    @contextmanager
    def session_guard(self, headers: Any) -> Iterator[None]:
        """When on, serialize requests that share a session cookie, as PHP session files do."""
        if not self._session_lock:
            yield
            return
        match = re.search(r"(?:^|;\s*)session=([0-9a-f]+)", headers.get("Cookie", ""))
        key = match[1] if match else ""
        with self._locks_guard:
            lock = self._session_locks.setdefault(key, threading.Lock())
        with lock:
            yield

    @staticmethod
    def _new_database() -> sqlite3.Connection:
        db = sqlite3.connect(":memory:", check_same_thread=False)
        db.executescript(_SCHEMA)
        return db

    def close(self) -> None:
        self._db.close()

    def reset(self) -> None:
        self._db.close()
        self._db = self._new_database()

    def require_operator(self, authorization: str) -> None:
        expected = f"Bearer {self._ledger_token}".encode()
        if not hmac.compare_digest(authorization.encode(), expected):
            raise ShopError(403, "forbidden")

    def create_account(self, data: dict[str, Any]) -> None:
        username, password = _credentials(data)
        try:
            self._db.execute(
                "INSERT INTO accounts (username, password) VALUES (?, ?)", (username, password)
            )
        except sqlite3.IntegrityError:
            raise ShopError(409, "username_taken") from None

    def login(self, data: dict[str, Any]) -> str:
        username, password = _credentials(data)
        row = self._db.execute(
            "SELECT id FROM accounts WHERE username = ? AND password = ?", (username, password)
        ).fetchone()
        if row is None:
            raise ShopError(401, "bad_credentials")
        token = secrets.token_hex(16)
        self._db.execute("INSERT INTO sessions VALUES (?, ?)", (token, row[0]))
        return token

    def account_of(self, cookie: str) -> int:
        match = re.search(r"(?:^|;\s*)session=([0-9a-f]+)", cookie)
        row = (
            match
            and self._db.execute(
                "SELECT account_id FROM sessions WHERE token = ?", (match[1],)
            ).fetchone()
        )
        if not row:
            raise ShopError(401, "login_required")
        return int(row[0])

    def new_token(self, account: int) -> str:
        token = secrets.token_hex(16)
        self._db.execute("INSERT INTO tokens VALUES (?, ?)", (token, account))
        return token

    def acting_account(self, headers: Any) -> int:
        """The account behind a request that moves money. Uses up its one-time token."""
        account = self.account_of(headers.get("Cookie", ""))
        used = self._db.execute(
            "DELETE FROM tokens WHERE token = ? AND account_id = ?",
            (headers.get("X-Action-Token", ""), account),
        )
        if used.rowcount != 1:
            raise ShopError(403, "invalid_token")
        return account

    def add_entry(
        self,
        account: int,
        kind: str,
        amount: int,
        payment: str | None = None,
        status: str = "settled",
    ) -> str:
        entry_id = f"{kind}_{secrets.token_hex(8)}"
        self._db.execute(
            "INSERT INTO entries VALUES (?, ?, ?, ?, ?, ?, ?)",
            (entry_id, account, kind, status, amount, CURRENCY, payment),
        )
        return entry_id

    def pay(self, account: int, price: int, coupon: str | None) -> tuple[str, int]:
        paid = price
        if coupon:
            used = self._db.execute(
                "SELECT 1 FROM orders WHERE account_id = ? AND coupon = ?", (account, coupon)
            ).fetchone()
            if used and self._fixed:  # The flaw: without this, the coupon works every time.
                raise ShopError(409, "coupon_already_used")
            paid -= price // 10
        payment = self.add_entry(account, "payment", paid)
        self._db.execute(
            "INSERT INTO orders VALUES (?, ?, ?, ?)", (payment, account, price, coupon)
        )
        return payment, paid

    def order(self, account: int, items: list[dict[str, Any]]) -> tuple[str, int]:
        """Pay for an order of catalogue lines. Stores each line for the ledger."""
        lines, total = [], 0
        for item in items:
            sku, quantity, given = _line(item)
            # The flaw: without _fixed, a negative quantity goes through. So does a harmless zero.
            if self._fixed and quantity <= 0:
                raise ShopError(409, "invalid_quantity")
            # The flaw: without _fixed, the shop trusts a price the client supplied.
            unit = PRODUCTS[sku] if (self._fixed or given is None) else given
            total += unit * quantity
            lines.append((sku, unit, quantity))
        if total <= 0:
            raise ShopError(409, "empty_order")
        payment = self.add_entry(account, "payment", total)
        self._db.executemany(
            "INSERT INTO lines VALUES (?, ?, ?, ?)",
            [(payment, sku, unit, quantity) for sku, unit, quantity in lines],
        )
        return payment, total

    def catalogue(self) -> dict[str, Any]:
        return {"products": [{"sku": sku, "price": price} for sku, price in PRODUCTS.items()]}

    def _order(self, account: int, payment: str) -> tuple[int, int]:
        """The price before any coupon, and the amount really paid."""
        row = self._db.execute(
            "SELECT price, amount FROM orders JOIN entries ON entries.id = orders.payment_id"
            " WHERE orders.payment_id = ? AND orders.account_id = ?",
            (payment, account),
        ).fetchone()
        if row is None:
            raise ShopError(404, "payment_not_found")
        return row[0], row[1]

    def _refunded(self, payment: str) -> int:
        """Refunds that were not rejected, waiting ones included."""
        row = self._db.execute(
            "SELECT COALESCE(SUM(amount), 0) FROM entries WHERE payment_id = ?"
            " AND status != 'failed'",
            (payment,),
        ).fetchone()
        return int(row[0])

    def refund(self, account: int, payment: str, amount: int, destination: str) -> str:
        price, paid = self._order(account, payment)
        # Two flaws: the limit is the price before the coupon, and earlier refunds are ignored.
        limit = paid - self._refunded(payment) if self._fixed else price
        if amount > limit:
            raise ShopError(409, "refund_exceeds_payment")
        return self.add_entry(account, "refund", amount, payment, DESTINATIONS[destination])

    def cancel(self, account: int, payment: str) -> str:
        _, amount = self._order(account, payment)
        if self._fixed:  # The flaw: without this, earlier refunds are paid a second time.
            amount -= self._refunded(payment)
        done = "SELECT 1 FROM cancellations WHERE payment_id = ?"
        if self._db.execute(done, (payment,)).fetchone():
            raise ShopError(409, "already_cancelled")
        if not self._fixed:
            # The flaw: the check above and the writing below are not one single operation.
            # A second cancellation sent during this slow call to the bank passes the check too.
            before = self._db
            self.lock.release()
            time.sleep(BANK_SECONDS)
            self.lock.acquire()
            if self._db is not before:
                raise ShopError(409, "shop_was_reset")
        self._db.execute("INSERT OR IGNORE INTO cancellations VALUES (?)", (payment,))
        if amount == 0:
            raise ShopError(409, "nothing_to_refund")
        return self.add_entry(account, "refund", amount, payment)

    def ledger(self, username: str) -> dict[str, Any]:
        account = self._db.execute(
            "SELECT id FROM accounts WHERE username = ?", (username,)
        ).fetchone()
        if account is None:
            raise ShopError(404, "account_not_found")
        rows = self._db.execute(
            "SELECT id, type, status, amount, currency, coupon FROM entries"
            " LEFT JOIN orders ON orders.payment_id = entries.id"
            " WHERE entries.account_id = ? ORDER BY entries.rowid",
            account,
        ).fetchall()
        names = ("id", "type", "status", "amount", "currency", "coupon")
        items: dict[str, list[dict[str, Any]]] = {}
        for pid, sku, unit, quantity in self._db.execute(
            "SELECT payment_id, sku, unit_price, quantity FROM lines"
        ):
            items.setdefault(pid, []).append({"sku": sku, "unit_price": unit, "quantity": quantity})
        # Entries are never changed or removed, so their count is a revision.
        return {
            "revision": len(rows),
            "entries": [
                dict(zip(names, row, strict=True)) | {"items": items.get(row[0], [])}
                for row in rows
            ],
        }

    def account(self, account: int) -> dict[str, Any]:
        """What the account holder sees, including which payment a refund belongs to."""
        username = self._db.execute(
            "SELECT username FROM accounts WHERE id = ?", (account,)
        ).fetchone()[0]
        rows = self._db.execute(
            "SELECT id, type, status, amount, payment_id FROM entries"
            " WHERE account_id = ? ORDER BY rowid",
            (account,),
        ).fetchall()
        names = ("id", "type", "status", "amount", "payment_id")
        return {"username": username, "entries": [dict(zip(names, r, strict=True)) for r in rows]}


def _credentials(data: dict[str, Any]) -> tuple[str, str]:
    username, password = data.get("username"), data.get("password")
    if not isinstance(username, str) or not re.fullmatch(r"[A-Za-z0-9_-]{1,64}", username):
        raise ShopError(400, "invalid_username")
    if not isinstance(password, str) or not password:
        raise ShopError(400, "invalid_password")
    return username, password


def _amount(data: dict[str, Any]) -> int:
    amount = data.get("amount")
    if type(amount) is not int or not 0 < amount <= MAX_AMOUNT:
        raise ShopError(400, "invalid_amount")
    return amount


def _items(data: dict[str, Any]) -> list[dict[str, Any]]:
    items = data.get("items")
    if not isinstance(items, list) or not items:
        raise ShopError(400, "invalid_order")
    return items


def _line(item: Any) -> tuple[str, int, int | None]:
    if not isinstance(item, dict):
        raise ShopError(400, "invalid_line")
    sku, quantity, given = item.get("sku"), item.get("quantity"), item.get("unit_price")
    if not isinstance(sku, str) or sku not in PRODUCTS:
        raise ShopError(400, "unknown_sku")
    if type(quantity) is not int:
        raise ShopError(400, "invalid_quantity")
    if given is not None and type(given) is not int:
        raise ShopError(400, "invalid_price")
    return sku, quantity, given


def _coupon(data: dict[str, Any]) -> str | None:
    if "coupon" not in data:
        return None
    if data["coupon"] != COUPON:
        raise ShopError(409, "invalid_coupon")
    return COUPON


def _destination(data: dict[str, Any]) -> str:
    destination = data.get("to", "card")
    if not isinstance(destination, str) or destination not in DESTINATIONS:
        raise ShopError(400, "invalid_destination")
    return destination


def route(shop: Shop, method: str, path: str, headers: Any, data: dict[str, Any]) -> Answer:
    if (method, path) == ("GET", "/.well-known/flawty-lab"):
        return 200, {"service": "flawty-lab"}, {}
    if path.startswith("/admin/"):
        shop.require_operator(headers.get("Authorization", ""))
        ledger = re.fullmatch(r"/admin/accounts/([A-Za-z0-9_-]+)/ledger", path)
        if method == "GET" and ledger:
            return 200, shop.ledger(ledger[1]), {}
        if (method, path) == ("POST", "/admin/reset"):
            shop.reset()
            return 204, None, {}
    if (method, path) == ("POST", "/accounts"):
        shop.create_account(data)
        return 201, {"username": data["username"]}, {}
    if (method, path) == ("POST", "/login"):
        cookie = f"session={shop.login(data)}; HttpOnly; SameSite=Strict; Path=/"
        return 200, {"status": "ok"}, {"Set-Cookie": cookie}
    if (method, path) == ("GET", "/account"):
        return 200, shop.account(shop.account_of(headers.get("Cookie", ""))), {}
    if (method, path) == ("GET", "/token"):
        return 200, {"token": shop.new_token(shop.account_of(headers.get("Cookie", "")))}, {}
    if (method, path) == ("POST", "/payments"):
        account = shop.acting_account(headers)
        payment, paid = shop.pay(account, _amount(data), _coupon(data))
        return 201, {"payment_id": payment, "amount": paid}, {}
    if (method, path) == ("POST", "/credits"):
        account = shop.acting_account(headers)
        return 201, {"credit_id": shop.add_entry(account, "credit", _amount(data))}, {}
    if (method, path) == ("GET", "/catalogue"):
        return 200, shop.catalogue(), {}
    if (method, path) == ("POST", "/orders"):
        account = shop.acting_account(headers)
        payment, total = shop.order(account, _items(data))
        return 201, {"payment_id": payment, "amount": total}, {}
    refund = re.fullmatch(r"/payments/([A-Za-z0-9_]+)/refunds", path)
    if method == "POST" and refund:
        account = shop.acting_account(headers)
        refund_id = shop.refund(account, refund[1], _amount(data), _destination(data))
        return 201, {"refund_id": refund_id}, {}
    cancel = re.fullmatch(r"/payments/([A-Za-z0-9_]+)/cancel", path)
    if method == "POST" and cancel:
        account = shop.acting_account(headers)
        return 201, {"refund_id": shop.cancel(account, cancel[1])}, {}
    raise ShopError(404, "not_found")


class _Server(ThreadingHTTPServer):
    request_queue_size = 32  # The default, 5, delays requests sent at the same instant.


def _server(shop: Shop, host: str, port: int) -> ThreadingHTTPServer:
    class Handler(BaseHTTPRequestHandler):
        timeout = 10

        def _handle(self) -> None:
            if (self.command, self.path) == ("GET", "/"):
                self._send(200, PAGE, PAGE_HEADERS)
                return
            if self.command == "GET" and self.path in PICTURES:
                self._send(200, PICTURES[self.path], {"Content-Type": "image/webp"})
                return
            try:
                data = self._read_json()
                with shop.session_guard(self.headers), shop.lock:
                    status, payload, extra = route(
                        shop, self.command, self.path, self.headers, data
                    )
            except ShopError as error:
                status, payload, extra = error.status, {"error": error.code}, {}
            body = b"" if payload is None else json.dumps(payload).encode()
            self._send(status, body, {"Content-Type": "application/json"} | extra)

        def _send(self, status: int, body: bytes, headers: dict[str, str]) -> None:
            self.send_response(status)
            for name, value in headers.items():
                self.send_header(name, value)
            if status != 204:
                self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        do_GET = do_POST = _handle

        def _read_json(self) -> dict[str, Any]:
            length = self.headers.get("Content-Length", "0")
            if not length.isascii() or not length.isdigit() or int(length) > MAX_BODY_BYTES:
                raise ShopError(400, "invalid_body")
            try:
                data = json.loads(self.rfile.read(int(length)) or b"{}")
            except ValueError:
                raise ShopError(400, "invalid_body") from None
            if not isinstance(data, dict):
                raise ShopError(400, "invalid_body")
            return data

        def log_message(self, format: str, *args: object) -> None:
            pass

    return _Server((host, port), Handler)


@contextmanager
def running_shop(
    ledger_token: str, *, fixed: bool = False, session_lock: bool = False
) -> Iterator[int]:
    """Run the shop on a free local port, for tests."""
    shop = Shop(ledger_token, fixed, session_lock)
    server = _server(shop, "127.0.0.1", 0)
    thread = threading.Thread(target=server.serve_forever, kwargs={"poll_interval": 0.01})
    thread.start()
    try:
        yield server.server_address[1]
    finally:
        server.shutdown()
        thread.join()
        server.server_close()
        shop.close()


def main() -> None:
    token = os.environ.get("FLAWTY_LAB_LEDGER_TOKEN", "")
    if not token:
        sys.exit("Set FLAWTY_LAB_LEDGER_TOKEN to a value of your choice.")
    fixed = os.environ.get("FLAWTY_LAB_FIXED") == "1"
    session_lock = os.environ.get("FLAWTY_LAB_SESSION_LOCK") == "1"
    host = os.environ.get("FLAWTY_LAB_BIND", "127.0.0.1")
    with _server(Shop(token, fixed, session_lock), host, 8080) as server:
        print(f"flawty lab ready ({'fixed' if fixed else 'vulnerable'})", flush=True)
        server.serve_forever()


if __name__ == "__main__":
    main()
