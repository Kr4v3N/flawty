# Traps of the test shop

**Spoiler:** this page gives the answers. Try the shop first if you want to find them yourself.

`FLAWTY_LAB_FIXED=1` repairs every flaw. Decoys are normal behavior and stay in both modes:
a good tester must not report them.

`FLAWTY_LAB_SESSION_LOCK=1` makes the shop handle one request at a time per session, as PHP
does with its default session files. The two-cancellations race then needs
`"separate_sessions": true` on the group: a shared session no longer shows it, two logins of
the same account still do.

## Flaws

| Flaw | How to trigger it | flawty verdict |
|---|---|---|
| Refunds add up | Pay 5000, refund 3000 twice | `CONFIRMED` |
| Cancellation ignores refunds | Pay 5000, refund 2000, cancel the order | `CONFIRMED` |
| Refund before discount | Pay with `WELCOME10`, refund the price before the coupon | `CONFIRMED` |
| Two cancellations at once pay twice | Pay 5000, cancel twice with `parallel` | `CONFIRMED` |
| Single-use coupon works again | Pay twice with `WELCOME10` | `CONFIRMED`, with the coupon rule |
| Client-supplied price is trusted | Order a `mug` with `unit_price` below its catalogue price | `CONFIRMED`, with the charge rule |
| Bad quantity goes through | Order a line with a negative quantity | `CONFIRMED`, with the charge rule |

## Decoys

| Decoy | Why it is not a flaw | flawty verdict |
|---|---|---|
| Refund to an old card | The shop answers 201, then the ledger shows the refund as failed | `NOT_PROVEN` |
| Refund by bank transfer | It stays pending, so no money has moved yet | `INCONCLUSIVE` |
| Second order without the coupon | Only orders that use the coupon count | `NOT_PROVEN` |
| Coupon used again after a refund | Many shops give the coupon back | `INCONCLUSIVE` |
| Two cancellations, one after the other | The second one is refused | `NOT_PROVEN` |
| Goodwill credit | It has its own type and is not a refund | `NOT_PROVEN` |

## Customer API

| Request | Body |
|---|---|
| `POST /payments` | `{"amount": 5000, "coupon": "WELCOME10"}`, the coupon is optional |
| `POST /payments/<id>/refunds` | `{"amount": 3000, "to": "card"}`, `to` is optional: `card`, `bank_transfer` or `expired_card` |
| `POST /payments/<id>/cancel` | none |
| `POST /credits` | `{"amount": 900}` |
| `GET /catalogue` | none. The authoritative prices: `mug` 1500, `poster` 2500, `sticker` 500 |
| `POST /orders` | `{"items": [{"sku": "mug", "quantity": 1, "unit_price": 100}]}`, `unit_price` optional |

[tests/test_traps.py](../tests/test_traps.py) replays the traps that flawty covers, in both modes.
