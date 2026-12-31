# valkeep

**Turn a suspected refund flaw into evidence anyone can re-check, with no AI in the verdict.**

An AI agent or a tester suspects that a shop refunds more than was paid. valkeep replays
the steps on a fresh account of a local test shop, reads the ledger before and after, and
applies one fixed rule: a payment must never be refunded beyond its amount.

> **Status: v0.5, early version.** It only works against the test shop included in this
> repository. It is not a scanner and does not work on real shops.

## Verdicts

| Verdict | Meaning |
|---|---|
| `CONFIRMED` | The ledger shows more refunded than paid. |
| `NOT_PROVEN` | These steps did not show it. This does not mean the shop is safe. |
| `INCONCLUSIVE` | The data does not allow a verdict, and the report says why. |

## Try it

You need Python 3.11 or later, [uv](https://docs.astral.sh/uv/) and Docker with Compose.

```bash
git clone https://github.com/Kr4v3N/valkeep.git
cd valkeep
uv sync

export VALKEEP_LAB_LEDGER_TOKEN=choose-any-ascii-value
docker compose -f lab/compose.yaml up --build --detach --wait

uv run valkeep run --port 8080 --target examples/target.toml \
  --recipe examples/recipe.json --output report.json
uv run valkeep verify report.json
```

Both commands print:

```text
CONFIRMED (refunded_beyond_payment): paid 5000, refunded 6000 in 2 refund(s), in minor units
```

Now repair the shop and run the same recipe again. The verdict becomes `NOT_PROVEN`:

```bash
VALKEEP_LAB_FIXED=1 docker compose -f lab/compose.yaml up --detach --wait
```

You can also open <http://127.0.0.1:8080> and find the flaw by hand. Each run of valkeep
erases the shop. Stop it with `docker compose -f lab/compose.yaml down`.

## Use it from an AI agent

valkeep is an MCP server with one tool, `check_refund_limit`. The agent sends the steps,
valkeep replays them and returns the report. It works with any client that can start an
MCP server over standard input and output:

```json
{
  "mcpServers": {
    "valkeep": {
      "command": "uv",
      "args": [
        "run", "--directory", "/path/to/valkeep",
        "valkeep", "serve", "--port", "8080", "--target", "examples/target.toml"
      ],
      "env": { "VALKEEP_LAB_LEDGER_TOKEN": "choose-any-ascii-value" }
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
- **Reports can be re-checked offline.** `valkeep verify` recomputes the verdict from the data.
- **Reports are masked by default.** Only the fields that the operator listed appear in the trace.

## Limits

- `verify` proves that the verdict follows from the recorded data, not that the data is authentic.
- One payment per run, one currency, steps in sequence, no race conditions.
- Someone else acting on the same account during a run cannot be told apart. The fresh
  account makes this unlikely, not impossible.

## Documentation

- [Architecture](docs/architecture.md)
- [Report format and decision rules](docs/proof-format.md)
- [Target and recipe format](docs/declaration-format.md)
- [Contributing](CONTRIBUTING.md) and [security policy](SECURITY.md)

## License

[Apache-2.0](LICENSE)
