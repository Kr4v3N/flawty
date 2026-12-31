# Target and recipe format

## Target declaration

A TOML file written by the operator. [examples/target.toml](../examples/target.toml) is
complete and commented. Unknown keys are refused.

| Section | Role |
|---|---|
| `currency`, `credential_env` | Currency, and the variable that holds the operator credential |
| `[reset]` | Puts the shop back to a clean state before each run, with the operator credential |
| `[account.create]`, `[account.login]` | Create the account. `${username}` and `${password}` are generated |
| `[token]` | Optional one-time token, renewed before each step other than GET |
| `[ledger]` | Where the ledger is, and how to translate its fields, types and statuses |
| `[coupons]` | Optional. How many payments of one account may use each coupon: `WELCOME10 = 1`. Needs `ledger.fields.coupon` |
| `[catalogue]` | Optional. The authoritative product prices for the charge rule: a `path`, the `products` list key, and `fields.product`, `fields.price` |
| `[trace]` | The only field names and path segments shown in clear in the report |

The login must return a session cookie. The ledger must give amounts as integers in minor
units, an integer `revision` that changes with each new entry, and must never modify a past
entry.

For the charge rule, declare three things together: `ledger.fields.lines` (the key on a
payment that holds its order lines), a `[ledger.fields.line]` table (`product`, `unit_price`,
`quantity`), and a `[catalogue]` section. flawty reads the catalogue apart from any order and
compares each settled line's recorded `unit_price` to it. The two prices must be on the same
basis: undiscounted and with the same tax treatment. A genuine per-line discount written into
`unit_price` is out of scope. The catalogue must be in the currency of the ledger, with one price
per reference: if variants have their own prices, list the variants, not the product. See [examples/charge-target.toml](../examples/charge-target.toml).

## Recipe

A JSON object with 1 to 20 `steps`, parallel ones included. See [examples/recipe.json](../examples/recipe.json).

| Key | Required | Role |
|---|---|---|
| `method`, `path` | yes | `GET`, `POST`, `PUT`, `PATCH` or `DELETE`, and a path without a host |
| `success` | yes | `{"status": 201}` |
| `refusal` | no | `{"status": 409, "contains": "text"}`, a normal business refusal |
| `body`, `headers` | no | JSON body and extra headers |
| `capture` | no | `{"name": "field.0.id"}`, a value of the response reused as `${name}` |

To look for a race condition, use `{"parallel": [step, step]}` instead of a step, with 2 to 10
steps. See [examples/race-recipe.json](../examples/race-recipe.json). flawty first prepares every
request, with one token each, then sends them together. If one cannot be prepared, none leaves. A
step cannot use a value captured by another step of its group. An unexpected answer stops the
replay after the group. Keep groups small: 2 to 5 requests arrive closer together than 10.

A shop that handles one request at a time per session, as PHP does with its default session
files, never shows a race to a group that shares one session. Add `"separate_sessions": true`
to the group and each request runs on its own session of the same account, so they race as an attacker
logged in on two devices would. See
[examples/race-two-logins-recipe.json](../examples/race-two-logins-recipe.json). The limits are
per account, so the logins stay on one account; flawty reads its ledger as before. If a login
fails or the shop returns a session another request already holds, no request of the group
leaves and the step ends `session_unavailable`, which gives `INCONCLUSIVE`, never `NOT_PROVEN`.

flawty manages the account, the session cookie and the token. A recipe cannot set the
`Cookie` or `Authorization` headers. For the refund rule it must make at least one payment;
for the charge rule it must place at least one paid order that carries lines.
It must not sign up or log in either: flawty only reads the ledger of the account it created,
so it would miss what another account does.

## Connect another shop

flawty only accepts a test shop on `127.0.0.1` that answers `{"service": "flawty-lab"}` on
`GET /.well-known/flawty-lab`. This marker says that the shop is there to be tested and reset.
Never add it to a shop that holds real data.

A shop rarely offers a session cookie, a reset and a ledger in this form. A small adapter in
front of it can translate. The one of
[flawty-lab](https://github.com/Kr4v3N/flawty-lab/blob/main/adapter/adapter.py) does it for
Sylius, using only its public API. The verdict depends on the ledger, so test the adapter with
care, and add a control trial that must give `CONFIRMED`.
