# Report format and decision rules

A report is a JSON object. See [a real one](../examples/report.json).

| Key | Content |
|---|---|
| `format` | `valkeep-report/1` |
| `verdict`, `reason` | The conclusion |
| `totals` | Settled payments and refunds, in minor units (cents) |
| `step_anomaly` | Whether a step ended in an unexpected way |
| `evidence` | Exactly what the verdict is based on |
| `trace` | Masked HTTP exchanges, for the reader only |

`valkeep verify` reads `evidence`, recomputes the conclusion and compares. It ignores
`trace`. Exit code: 0 when the verdict follows from the data, 1 when it does not or when
the report is malformed, 2 when the file cannot be read.

## Decision rules

The first rule that matches gives the verdict.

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

Rule 5 comes before rule 6 on purpose: money that has left is a fact, even if a later
step failed. Store credit and goodwill gestures have the type `credit` and never count
as refunds.

## Evidence

- `currency`: the declared currency.
- `before`, `after`, `confirmation`: three ledger readings, each with a `revision`, its
  `entries` and its `errors`. Entry identifiers are replaced by neutral names (`entry-1`).
- `steps`: the outcome of each step that ran.

Error codes: `unreadable`, `invalid_amount`, `unknown_type`, `unknown_status`,
`wrong_currency`, `missing_revision`.

Step outcomes: `success`, `refused` (a declared business refusal), `unexpected_response`,
`capture_missing`, `token_unhandled`, `no_response`, `blocked`. The replay stops at the
first outcome other than `success` and `refused`.
