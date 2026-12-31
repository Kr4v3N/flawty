import json
import re
import threading
import time
from collections.abc import Iterator
from typing import Any

import pytest

import lab.shop
from flawty.guard import LocalClient, Response
from lab.shop import running_shop

TOKEN = "test-ledger-token"
ADMIN = {"Authorization": f"Bearer {TOKEN}"}


class Shopper:
    def __init__(self, port: int) -> None:
        self.client = LocalClient(port)
        self.headers: dict[str, str] = {}

    def post(self, path: str, data: Any = None, headers: dict[str, str] | None = None) -> Response:
        body = json.dumps(data or {}).encode()
        return self.client.request("POST", path, headers or self.headers, body)

    def sign_up(self, name: str) -> None:
        credentials = {"username": name, "password": "pw"}
        assert self.post("/accounts", credentials).status == 201
        response = self.post("/login", credentials)
        assert response.status == 200
        self.headers = {"Cookie": (response.header("Set-Cookie") or "").split(";")[0]}

    def token(self) -> str:
        response = self.client.request("GET", "/token", self.headers)
        assert response.status == 200
        return str(json.loads(response.body)["token"])

    def act(self, path: str, data: Any) -> Response:
        return self.post(path, data, {**self.headers, "X-Action-Token": self.token()})

    def pay(self, amount: int) -> str:
        response = self.act("/payments", {"amount": amount})
        assert response.status == 201
        return str(json.loads(response.body)["payment_id"])

    def refund(self, payment: str, amount: int) -> Response:
        return self.act(f"/payments/{payment}/refunds", {"amount": amount})

    def ledger(self, name: str) -> Any:
        response = self.client.request("GET", f"/admin/accounts/{name}/ledger", ADMIN)
        assert response.status == 200
        return json.loads(response.body)


@pytest.fixture
def shop() -> Iterator[Shopper]:
    with running_shop(TOKEN) as port:
        yield Shopper(port)


@pytest.fixture
def fixed_shop() -> Iterator[Shopper]:
    with running_shop(TOKEN, fixed=True) as port:
        yield Shopper(port)


def test_shop_carries_the_lab_marker(shop: Shopper) -> None:
    shop.client.require_lab()


def test_new_account_has_an_empty_ledger(shop: Shopper) -> None:
    shop.sign_up("ana")
    assert shop.ledger("ana") == {"revision": 0, "entries": []}


def test_ledger_is_append_only_and_keeps_the_payment_unchanged(shop: Shopper) -> None:
    shop.sign_up("ana")
    payment = shop.pay(5000)
    before = shop.ledger("ana")
    assert shop.refund(payment, 2000).status == 201
    after = shop.ledger("ana")
    assert after["entries"][:1] == before["entries"]
    assert (before["revision"], after["revision"]) == (1, 2)
    assert [(e["type"], e["status"], e["amount"], e["currency"]) for e in after["entries"]] == [
        ("payment", "settled", 5000, "EUR"),
        ("refund", "settled", 2000, "EUR"),
    ]


def test_vulnerable_shop_ignores_the_refunded_total(shop: Shopper) -> None:
    shop.sign_up("ana")
    payment = shop.pay(5000)
    assert [shop.refund(payment, 5000).status for _ in range(2)] == [201, 201]


def test_fixed_shop_refuses_to_go_beyond_the_payment(fixed_shop: Shopper) -> None:
    fixed_shop.sign_up("ana")
    payment = fixed_shop.pay(5000)
    assert fixed_shop.refund(payment, 3000).status == 201
    refused = fixed_shop.refund(payment, 2001)
    assert (refused.status, json.loads(refused.body)) == (409, {"error": "refund_exceeds_payment"})
    assert fixed_shop.refund(payment, 2000).status == 201


def test_even_the_vulnerable_shop_refuses_a_single_refund_above_the_payment(shop: Shopper) -> None:
    shop.sign_up("ana")
    assert shop.refund(shop.pay(5000), 5001).status == 409


def test_goodwill_credit_is_recorded_with_its_own_type(shop: Shopper) -> None:
    shop.sign_up("ana")
    assert shop.act("/credits", {"amount": 500}).status == 201
    assert shop.ledger("ana")["entries"][0]["type"] == "credit"


def test_accounts_are_isolated(shop: Shopper) -> None:
    shop.sign_up("ana")
    payment = shop.pay(5000)
    shop.sign_up("bob")
    assert shop.refund(payment, 100).status == 404
    assert shop.ledger("bob")["entries"] == []


@pytest.mark.parametrize("amount", [0, -5, 1.5, "10", True, None])
def test_invalid_amount_is_refused(shop: Shopper, amount: Any) -> None:
    shop.sign_up("ana")
    assert shop.act("/payments", {"amount": amount}).status == 400


def test_login_is_required_to_pay(shop: Shopper) -> None:
    assert shop.post("/payments", {"amount": 5}).status == 401


def test_wrong_password_and_taken_username_are_refused(shop: Shopper) -> None:
    shop.sign_up("ana")
    assert shop.post("/login", {"username": "ana", "password": "no"}).status == 401
    assert shop.post("/accounts", {"username": "ana", "password": "pw"}).status == 409


def test_ledger_and_reset_need_the_operator_token(shop: Shopper) -> None:
    shop.sign_up("ana")
    assert shop.client.request("GET", "/admin/accounts/ana/ledger", shop.headers).status == 403
    assert shop.post("/admin/reset").status == 403


def test_reset_removes_accounts_and_sessions(shop: Shopper) -> None:
    shop.sign_up("ana")
    assert shop.post("/admin/reset", headers=ADMIN).status == 204
    assert shop.post("/payments", {"amount": 5}).status == 401
    assert shop.client.request("GET", "/admin/accounts/ana/ledger", ADMIN).status == 404


@pytest.mark.parametrize("body", [b"not json", b"[]", b"\xff"])
def test_malformed_body_is_a_bad_request(shop: Shopper, body: bytes) -> None:
    assert shop.client.request("POST", "/accounts", body=body).status == 400


def test_unknown_route_is_not_found(shop: Shopper) -> None:
    assert shop.client.request("GET", "/nope").status == 404


def test_empty_operator_token_is_rejected() -> None:
    with pytest.raises(ValueError), running_shop(""):
        pass


def test_web_page_is_self_contained(shop: Shopper) -> None:
    response = shop.client.request("GET", "/")
    page = response.body.decode()
    assert response.status == 200
    assert (response.header("Content-Type") or "").startswith("text/html")
    assert "default-src 'none'" in (response.header("Content-Security-Policy") or "")
    assert "http://" not in page and "https://" not in page


def test_account_page_lists_only_its_own_entries(shop: Shopper) -> None:
    assert shop.client.request("GET", "/account").status == 401
    shop.sign_up("bob")
    shop.pay(900)
    shop.sign_up("ana")
    payment = shop.pay(5000)
    shop.refund(payment, 100)
    response = shop.client.request("GET", "/account", shop.headers)
    account = json.loads(response.body)
    assert account["username"] == "ana"
    assert [(e["type"], e["amount"], e["payment_id"]) for e in account["entries"]] == [
        ("payment", 5000, None),
        ("refund", 100, payment),
    ]


def test_action_token_works_once_and_only_for_its_account(shop: Shopper) -> None:
    shop.sign_up("ana")
    token = shop.token()
    shop.sign_up("bob")

    def pay(value: str) -> tuple[int, Any]:
        headers = {**shop.headers, "X-Action-Token": value}
        response = shop.post("/payments", {"amount": 5}, headers)
        return response.status, json.loads(response.body).get("error")

    assert pay(token) == (403, "invalid_token")
    assert pay("") == (403, "invalid_token")
    own = shop.token()
    assert pay(own) == (201, None)
    assert pay(own) == (403, "invalid_token")


def test_only_known_pictures_are_served(shop: Shopper, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setitem(lab.shop.PICTURES, "/images/test.webp", b"picture")
    response = shop.client.request("GET", "/images/test.webp")
    assert (response.status, response.body) == (200, b"picture")
    assert response.header("Content-Type") == "image/webp"
    for path in ("/images/missing.webp", "/images/../shop.py", "/images/%2e%2e/shop.py"):
        assert shop.client.request("GET", path).status == 404


def test_every_picture_of_the_page_exists(shop: Shopper) -> None:
    page = shop.client.request("GET", "/").body.decode()
    pictures = set(re.findall(r'src="(/images/[^"]+)"', page))
    assert pictures == set(lab.shop.PICTURES)


def pay_with_coupon(shop: Shopper, amount: int) -> Response:
    return shop.act("/payments", {"amount": amount, "coupon": "WELCOME10"})


def refund_to(shop: Shopper, payment: str, amount: int, to: Any) -> Response:
    return shop.act(f"/payments/{payment}/refunds", {"amount": amount, "to": to})


def error(response: Response) -> tuple[int, Any]:
    return response.status, json.loads(response.body).get("error")


def refunds(shop: Shopper, name: str) -> list[tuple[int, str]]:
    entries = shop.ledger(name)["entries"]
    return [(e["amount"], e["status"]) for e in entries if e["type"] == "refund"]


def test_coupon_lowers_the_amount_paid(shop: Shopper) -> None:
    shop.sign_up("ana")
    response = pay_with_coupon(shop, 5000)
    assert (response.status, json.loads(response.body)["amount"]) == (201, 4500)
    assert shop.ledger("ana")["entries"][0]["amount"] == 4500


@pytest.mark.parametrize("coupon", ["NOPE", "", 5, None])
def test_unknown_coupon_is_refused(shop: Shopper, coupon: Any) -> None:
    shop.sign_up("ana")
    response = shop.act("/payments", {"amount": 5000, "coupon": coupon})
    assert error(response) == (409, "invalid_coupon")
    assert shop.ledger("ana")["entries"] == []


def test_vulnerable_shop_refunds_the_price_before_the_coupon(shop: Shopper) -> None:
    shop.sign_up("ana")
    payment = json.loads(pay_with_coupon(shop, 5000).body)["payment_id"]
    assert shop.refund(payment, 5001).status == 409
    assert shop.refund(payment, 5000).status == 201


def test_fixed_shop_refunds_what_was_paid_with_the_coupon(fixed_shop: Shopper) -> None:
    fixed_shop.sign_up("ana")
    payment = json.loads(pay_with_coupon(fixed_shop, 5000).body)["payment_id"]
    assert error(fixed_shop.refund(payment, 4501)) == (409, "refund_exceeds_payment")
    assert fixed_shop.refund(payment, 4500).status == 201


def test_only_the_fixed_shop_limits_the_coupon_to_one_use(
    shop: Shopper, fixed_shop: Shopper
) -> None:
    for each in (shop, fixed_shop):
        each.sign_up("ana")
        assert pay_with_coupon(each, 5000).status == 201
    assert pay_with_coupon(shop, 5000).status == 201
    assert error(pay_with_coupon(fixed_shop, 5000)) == (409, "coupon_already_used")
    fixed_shop.sign_up("bob")
    assert pay_with_coupon(fixed_shop, 5000).status == 201


def test_vulnerable_cancellation_ignores_earlier_refunds(shop: Shopper) -> None:
    shop.sign_up("ana")
    payment = shop.pay(5000)
    shop.refund(payment, 2000)
    assert shop.act(f"/payments/{payment}/cancel", {}).status == 201
    assert refunds(shop, "ana") == [(2000, "settled"), (5000, "settled")]
    assert error(shop.act(f"/payments/{payment}/cancel", {})) == (409, "already_cancelled")


def test_fixed_cancellation_refunds_only_the_rest(fixed_shop: Shopper) -> None:
    fixed_shop.sign_up("ana")
    payment = fixed_shop.pay(5000)
    fixed_shop.refund(payment, 2000)
    assert fixed_shop.act(f"/payments/{payment}/cancel", {}).status == 201
    assert refunds(fixed_shop, "ana") == [(2000, "settled"), (3000, "settled")]
    refunded = fixed_shop.pay(700)
    fixed_shop.refund(refunded, 700)
    answer = fixed_shop.act(f"/payments/{refunded}/cancel", {})
    assert error(answer) == (409, "nothing_to_refund")


def test_cancellation_is_limited_to_the_owner(shop: Shopper) -> None:
    shop.sign_up("ana")
    payment = shop.pay(5000)
    shop.sign_up("bob")
    assert shop.act(f"/payments/{payment}/cancel", {}).status == 404


def test_refund_can_be_accepted_and_still_fail_or_wait(shop: Shopper) -> None:
    shop.sign_up("ana")
    payment = shop.pay(5000)
    assert refund_to(shop, payment, 100, "card").status == 201
    assert refund_to(shop, payment, 200, "expired_card").status == 201
    assert refund_to(shop, payment, 300, "bank_transfer").status == 201
    assert refunds(shop, "ana") == [(100, "settled"), (200, "failed"), (300, "pending")]


@pytest.mark.parametrize("to", ["moon", "", 5, None, []])
def test_unknown_refund_destination_is_refused(shop: Shopper, to: Any) -> None:
    shop.sign_up("ana")
    assert error(refund_to(shop, shop.pay(5000), 100, to)) == (400, "invalid_destination")


def test_fixed_shop_counts_waiting_refunds_but_not_failed_ones(fixed_shop: Shopper) -> None:
    fixed_shop.sign_up("ana")
    payment = fixed_shop.pay(5000)
    assert refund_to(fixed_shop, payment, 5000, "expired_card").status == 201
    assert refund_to(fixed_shop, payment, 3000, "bank_transfer").status == 201
    assert error(fixed_shop.refund(payment, 2001)) == (409, "refund_exceeds_payment")
    assert fixed_shop.refund(payment, 2000).status == 201


def test_a_reset_during_a_cancellation_leaves_the_new_shop_empty(
    shop: Shopper, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(lab.shop, "BANK_SECONDS", 1.0)
    shop.sign_up("ada")
    payment = shop.pay(5000)
    token = {**shop.headers, "X-Action-Token": shop.token()}
    answers: list[Response] = []
    path = f"/payments/{payment}/cancel"
    cancel = threading.Thread(target=lambda: answers.append(shop.post(path, {}, token)))
    cancel.start()
    time.sleep(0.2)
    assert shop.post("/admin/reset", {}, ADMIN).status == 204
    cancel.join()
    shop.sign_up("bob")
    assert answers[0].status == 409
    assert shop.ledger("bob")["entries"] == []
