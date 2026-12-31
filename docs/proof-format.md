# Report format and decision rules

A report is a JSON object. See [a real one](../examples/report.json).

| Key | Content |
|---|---|
| `format` | `flawty-report/3`. An older `flawty-report/2` report can still be checked. The current rules apply: a refund report of 0.6 or earlier with several payments, or a 0.8.0 charge report with a free or uncatalogued line, may no longer match |
| `rule` | `refund_limit`, `coupon_limit` or `charge_integrity` |
| `verdict`, `reason` | The conclusion |
| `totals` | Refund rule: settled payments and refunds, in minor units (cents). Coupon rule: uses and limit. Charge rule: the offending line's recorded and catalogue unit price, and its quantity |
| `step_anomaly` | Whether a step ended in an unexpected way |
| `evidence` | Exactly what the verdict is based on |
| `trace` | Masked HTTP exchanges, for the reader only. `parallel` numbers the groups of requests sent together |

`flawty verify` reads `evidence`, recomputes the conclusion and compares. It ignores
`trace`. Exit code: 0 when the verdict follows from the data, 1 when it does not or when
the report is malformed, 2 when the file cannot be read.

## Decision rules

The first line that matches gives the verdict. Lines 1 to 3 are common to all rules.

### Refund rule

| # | Situation | Verdict | `reason` |
|---|---|---|---|
| 1 | A ledger reading is unusable: see the error codes | `INCONCLUSIVE` | `invalid_ledger` |
| 2 | The account already had entries | `INCONCLUSIVE` | `account_not_empty` |
| 3 | Two readings after the steps differ | `INCONCLUSIVE` | `ledger_unstable` |
| 4 | There is no settled payment | `INCONCLUSIVE` | `payment_count` |
| 5 | Settled refunds exceed the settled payments | `CONFIRMED` | `refunded_beyond_payment` |
| 6 | A step ended in an unexpected way | `INCONCLUSIVE` | `step_anomaly` |
| 7 | A refund is still pending | `INCONCLUSIVE` | `refund_pending` |
| 8 | None of the above | `NOT_PROVEN` | `within_payment` |

Line 5 comes before line 6 on purpose: money that has left is a fact, even if a later
step failed. Store credit and goodwill gestures have the type `credit` and never count
as refunds.

### Coupon rule

| # | Situation | Verdict | `reason` |
|---|---|---|---|
| 4 | A refund is settled or pending: the shop may have given the coupon back | `INCONCLUSIVE` | `refund_present` |
| 5 | More settled payments use a coupon than its limit | `CONFIRMED` | `coupon_used_beyond_limit` |
| 6 | A step ended in an unexpected way | `INCONCLUSIVE` | `step_anomaly` |
| 7 | A payment is still pending | `INCONCLUSIVE` | `payment_pending` |
| 8 | No settled payment uses a declared coupon | `INCONCLUSIVE` | `coupon_not_used` |
| 9 | None of the above | `NOT_PROVEN` | `within_coupon_limit` |

The limit comes from the operator's declaration, never from the agent.

### Charge rule

| # | Situation | Verdict | `reason` |
|---|---|---|---|
| 4 | A settled line has a negative quantity of a product with a catalogue price | `CONFIRMED` | `negative_quantity` |
| 5 | A settled line, with a quantity above zero, is charged below its catalogue price | `CONFIRMED` | `charged_below_catalogue` |
| 6 | A settled payment carries no line | `INCONCLUSIVE` | `no_line_data` |
| 7 | A line's product has no catalogue price, or its price changed during the trial | `INCONCLUSIVE` | `missing_catalogue` |
| 8 | A payment is still pending | `INCONCLUSIVE` | `payment_pending` |
| 9 | A step ended in an unexpected way | `INCONCLUSIVE` | `step_anomaly` |
| 10 | None of the above | `NOT_PROVEN` | `within_charge` |

Lines 4 and 5 come before the rest on purpose: a distorted charge is a fact, even when
another line has no price yet or a later step failed. The rule compares each settled line's
recorded unit price to the authoritative catalogue price, never the order total, so tax,
shipping and order-level discounts never trigger it. This assumes the line's `unit_price` is
the undiscounted price on the same tax basis as the catalogue: a genuine per-line discount
written into `unit_price` would read as a flaw, so a shop that does this is out of scope.
So is a shop that records an exchange as a negative quantity of the returned product.

The rule does not compare the amount paid with the sum of the lines. A payment smaller than its
lines looks the same whether the shop gave a discount or trusted a total sent by the client.

## Evidence

- `rule`: the rule that was checked.
- `currency`: the declared currency.
- `coupon_limits`: the declared limits. Coupon codes are replaced by neutral names (`coupon-1`).
- `before`, `after`, `confirmation`: three ledger readings, each with a `revision`, its
  `entries` and its `errors`. Entry identifiers are replaced by neutral names (`entry-1`).
  A settled payment read for the charge rule also lists its `lines` (product, unit price,
  quantity); other entries carry an empty list.
- `steps`: the outcome of each step that ran.
- `catalogue`: for the charge rule, the authoritative unit price per product, read apart
  from any order, once before the steps and once after. A price that differs is left out.
  Product identifiers are replaced by neutral names (`product-1`). Empty for
  the other rules.

Error codes: `unreadable`, `invalid_amount`, `unknown_type`, `unknown_status`,
`wrong_currency`, `invalid_coupon`, `missing_revision`.

Step outcomes: `success`, `refused` (a declared business refusal), `unexpected_response`,
`capture_missing`, `token_unhandled`, `session_unavailable` (a separate login for a
simultaneous step failed or did not open a distinct session), `no_response`, `blocked`. The replay stops at the
first outcome other than `success` and `refused`, or after the group when it is a parallel one.
