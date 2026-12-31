# flawty

**AI agents find business logic flaws. flawty proves them.**

Business logic flaws break no technical rule, so classic scanners miss them. AI agents can
suspect them, but they also report flaws that do not exist.

flawty is an open source proof engine: the agent searches, flawty replays what it found and
returns a verdict that anyone can recompute, with no AI in the decision.

**Example.** A customer pays 50 €, then asks twice for a 30 € refund. Each request is valid, so
nothing looks wrong, but the shop has given back 60 €. flawty replays the three steps on a new
account, reads the shop's own ledger and answers:

```text
CONFIRMED (refunded_beyond_payment): paid 5000, refunded 6000 in 2 refund(s), in minor units
```

> **Status: v0.9, early version.** Three rules work end to end: a payment must never be
> refunded beyond its amount, a coupon must not be used more often than its limit, and an
> order line must never be charged below its catalogue price or carry a negative quantity.
> flawty only talks to test shops on your own machine: the small one in this repository, and
> [flawty-lab](https://github.com/Kr4v3N/flawty-lab), built on a real open source shop engine.
> The rest of the vision is on the [roadmap](#roadmap), not in the code yet.

## The vision

1. **The AI does the searching.** It maps the application, guesses which business rules
   apply, and tries to break them, with less and less human help as models improve.
2. **The rules are explicit.** Some hold almost everywhere: money is not created from nothing,
   a single-use token works once, a quantity is never negative. Rules specific to one
   application can be suggested by the AI, but they are shown and confirmed, never hidden in
   its reasoning.
3. **A deterministic engine decides.** Better models will find more flaws. They will still
   not be the judge.

The engine is meant to stay independent from any business. The knowledge of a domain belongs
in a pack: e-commerce first, in depth, then fintech or booking.

## How it works today

An agent or a tester suspects a flaw and sends the steps. flawty replays them on a fresh
account of the test shop, reads the ledger before and after, and applies the rule.

```text
agent or tester  --steps-->  flawty  --replay-->  test shop
                               |                      |
                            verdict  <--no AI--  ledger before and after
```

### Verdicts

| Verdict | Meaning |
|---|---|
| `CONFIRMED` | The ledger shows more refunded than paid, a coupon used beyond its limit, or a line charged below its catalogue price. |
| `NOT_PROVEN` | These steps did not show it. This does not mean the shop is safe. |
| `INCONCLUSIVE` | The data does not allow a verdict, and the report says why. |

## Try it

You need Python 3.11 or later, [uv](https://docs.astral.sh/uv/) and Docker with Compose.

```bash
git clone https://github.com/Kr4v3N/flawty.git
cd flawty
uv sync

export FLAWTY_LAB_LEDGER_TOKEN=choose-any-ascii-value
docker compose -f lab/compose.yaml up --build --detach --wait

uv run flawty run --port 8080 --target examples/target.toml \
  --recipe examples/recipe.json --output report.json
uv run flawty verify report.json
```

Both commands print:

```text
CONFIRMED (refunded_beyond_payment): paid 5000, refunded 6000 in 2 refund(s), in minor units
```

The second rule checks that a single-use coupon really works once:

```bash
uv run flawty run --port 8080 --target examples/target.toml --rule coupon_limit \
  --recipe examples/coupon-recipe.json --output coupon-report.json
```

```text
CONFIRMED (coupon_used_beyond_limit): coupon used 2 time(s), limit 1
```

The third rule checks that a line is not charged below its catalogue price:

```bash
uv run flawty run --port 8080 --target examples/charge-target.toml --rule charge_integrity \
  --recipe examples/charge-recipe.json --output charge-report.json
```

```text
CONFIRMED (charged_below_catalogue): charged 100, owed 1500, quantity 1, in minor units
```

A step can also be a group of requests sent at the same instant, to look for a race condition.
Here, two cancellations of one order leave together, and both are paid:

```bash
uv run flawty run --port 8080 --target examples/target.toml \
  --recipe examples/race-recipe.json --output race-report.json
```

```text
CONFIRMED (refunded_beyond_payment): paid 5000, refunded 10000 in 2 refund(s), in minor units
```

Now repair the shop and run the same recipes again. The verdicts become `NOT_PROVEN`:

```bash
FLAWTY_LAB_FIXED=1 docker compose -f lab/compose.yaml up --detach --wait
```

You can also open <http://127.0.0.1:8080> and find the flaws by hand. Each run of flawty
erases the shop. Stop it with `docker compose -f lab/compose.yaml down`.

## Use it from an AI agent

flawty is an MCP server with one tool per rule, `check_refund_limit`, `check_coupon_limit`
and `check_charge_integrity`. The agent sends the steps, flawty replays them and returns the
report.
It works with any client that can start an MCP server over standard input and output:

```json
{
  "mcpServers": {
    "flawty": {
      "command": "uv",
      "args": [
        "run", "--directory", "/path/to/flawty",
        "flawty", "serve", "--port", "8080", "--target", "examples/target.toml"
      ],
      "env": { "FLAWTY_LAB_LEDGER_TOKEN": "choose-any-ascii-value" }
    }
  }
}
```

## What makes a verdict trustworthy

- **The agent never decides.** The verdict comes from a pure function that only sees ledger data.
- **The agent never picks the target.** The address is fixed to `127.0.0.1`. The port, the
  target description and the ledger credential come from the operator.
- **Doubt is never a proof.** An unstable ledger, an unknown entry type or an unexpected
  answer gives `INCONCLUSIVE`, unless a valid ledger already shows the excess.
- **Reports can be re-checked offline.** `flawty verify` recomputes the verdict from the data.
- **Reports are masked by default.** Only the fields that the operator listed appear in the trace.

## Current limits

- No result published here comes from an autonomous AI agent yet: we wrote the example steps.
- flawty needs a ledger to read. A shop without one needs a small adapter, see
  [Connect another shop](docs/declaration-format.md#connect-another-shop).
- `verify` proves that the verdict follows from the recorded data, not that the data is authentic.
- The refund rule sums all settled payments and all settled refunds. Entries carry no payment
  link, so an over-refund on one payment that another payment hides in the total is missed.
- The charge rule assumes a line's recorded unit price is undiscounted and on the catalogue's
  tax basis. A shop that writes a genuine per-line discount into the unit price is out of scope.
- The charge rule ignores the amount paid. A shop that trusts a total sent by the client, with
  correct lines, gets `NOT_PROVEN`: a normal discount looks the same.
- A catalogue price that changes during a run is ignored, which gives `INCONCLUSIVE`. A price
  changed and then put back during the run is not detected.
- One currency.
- A race condition depends on luck. `CONFIRMED` is a proof, the money has moved. `NOT_PROVEN`
  only means that it did not happen this time.
- The requests of a group share one session by default. A shop that handles one request at a
  time per session, as PHP does with its default session files, never shows a race this way.
  Add `"separate_sessions": true` to the group and each request logs in again as the same
  account, like an attacker on two devices. A shop that drops the older session at each login,
  or hands back the same one, usually gives `INCONCLUSIVE`. flawty cannot tell which cookie
  is the session: if the shop hands back the same session with another cookie that changed, the
  reuse is not seen and the group may give `NOT_PROVEN`.
- A group needs one token per request. If a new token cancels the previous one, the group ends
  with `token_unhandled` and trying again does not help.
- Someone else acting on the same account during a run cannot be told apart. The fresh
  account makes this unlikely, not impossible.

## Roadmap

| Step | Status |
|---|---|
| Refunds never exceed the payment | **Available in v0.5** |
| A coupon is not used more often than its limit | **Available in v0.6** |
| A line is not charged below its catalogue price, nor given a negative quantity | **Available in v0.8** |
| Several requests at the same instant, to find race conditions | **Available in v0.9** |
| A login per simultaneous request, for shops that lock the session | **Available in v0.10** |
| Replay, ledger reading, reports that can be re-checked offline | **Available in v0.5** |
| MCP server, to plug in an AI agent | **Available in v0.5** |
| Vulnerable test shop with a repaired mode | **Available in v0.5** |
| Test on an open source shop that we did not write: [flawty-lab](https://github.com/Kr4v3N/flawty-lab) | **Started**, coupon and charge rules |
| More e-commerce rules: single-use tokens, returned value | Planned |
| Integration with [Decepticon](https://github.com/BitterSecurity/Decepticon), an autonomous red team agent | Planned |
| Generic engine with domain packs, then fintech or booking | Planned |
| Rules suggested by the AI and confirmed by a human | Exploring |

There are no dates: this is a part-time project. Ideas and contributions are welcome, see
[CONTRIBUTING](CONTRIBUTING.md).

## Documentation

- [Architecture](docs/architecture.md)
- [Report format and decision rules](docs/proof-format.md)
- [Traps of the test shop](docs/lab-traps.md) (spoiler)
- [flawty-lab](https://github.com/Kr4v3N/flawty-lab): flawty on a shop engine we did not write, with a case study
- [Target and recipe format](docs/declaration-format.md)
- [Contributing](CONTRIBUTING.md) and [security policy](SECURITY.md)

## License

[Apache-2.0](LICENSE)
