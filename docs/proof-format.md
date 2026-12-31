# Report format and decision rules

A report is a JSON object. See [a real one](../examples/report.json).

| Key | Content |
|---|---|
| `format` | `flawty-report/2` |
| `rule` | `refund_limit` or `coupon_limit` |
| `verdict`, `reason` | The conclusion |
| `totals` | Refund rule: settled payments and refunds, in minor units (cents). Coupon rule: uses and limit |
| `step_anomaly` | Whether a step ended in an unexpected way |
| `evidence` | Exactly what the verdict is based on |
| `trace` | Masked HTTP exchanges, for the reader only |

`flawty verify` reads `evidence`, recomputes the conclusion and compares. It ignores
`trace`. Exit code: 0 when the verdict follows from the data, 1 when it does not or when
the report is malformed, 2 when the file cannot be read.

## Decision rules

The first line that matches gives the verdict. Lines 1 to 3 are common to both rules.

### Refund rule

| # | Situation | Verdict | `reason` |
|---|---|---|---|
| 1 | A ledger reading is unusable: see the error codes | `INCONCLUSIVE` | `invalid_ledger` |
| 2 | The account already had entries | `INCONCLUSIVE` | `account_not_empty` |
| 3 | Two readings after the steps differ | `INCONCLUSIVE` | `ledger_unstable` |
| 4 | There is not exactly one settled payment | `INCONCLUSIVE` | `payment_count` |
| 5 | Settled refunds exceed the payment | `CONFIRMED` | `refunded_beyond_payment` |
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

## Evidence

- `rule`: the rule that was checked.
- `currency`: the declared currency.
- `coupon_limits`: the declared limits. Coupon codes are replaced by neutral names (`coupon-1`).
- `before`, `after`, `confirmation`: three ledger readings, each with a `revision`, its
  `entries` and its `errors`. Entry identifiers are replaced by neutral names (`entry-1`).
- `steps`: the outcome of each step that ran.

Error codes: `unreadable`, `invalid_amount`, `unknown_type`, `unknown_status`,
`wrong_currency`, `invalid_coupon`, `missing_revision`.

Step outcomes: `success`, `refused` (a declared business refusal), `unexpected_response`,
`capture_missing`, `token_unhandled`, `no_response`, `blocked`. The replay stops at the
first outcome other than `success` and `refused`.
