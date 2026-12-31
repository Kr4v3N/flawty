# valkeep

> A verifier that turns a suspected payment-logic flaw into evidence anyone can
> re-check, with no AI in the verdict.

**Status: early design. There is no code yet: this page describes the planned
v0.5, which targets a local test shop only.**

---

## The problem

AI pentest agents are good at *finding* suspected business-logic flaws, and bad
at *proving* them. A model can report "I refunded more than I paid" because a
page showed a success message, and be wrong. The claim rests on the model's
judgement, so it can be a false positive.

## What valkeep will do

valkeep is the **prover**, not the finder. It is a passive verifier that an
agent (or a human) calls once a candidate flaw exists. It proves a single,
universal rule of value conservation:

> **A payment must never be refunded beyond its amount.**

If that rule is broken, money was created from nothing.

valkeep decides with **no AI in the trust chain**:

1. It receives a recipe of HTTP steps.
2. It replays them itself against the target and reads the account ledger
   (paid, refunded) with its own eyes, before and after.
3. A pure function returns the verdict.
4. The output is a report whose verdict anyone can recompute offline. This shows
   that the verdict follows from the recorded data, not that the data is genuine.

## Verdicts

- `CONFIRMED`: positive proof that the rule was broken.
- `NOT_PROVEN`: no proof found. **Not** a certificate that the target is safe.
- `INCONCLUSIVE`: the conditions for a sound verdict were not met (unhandled
  anti-replay token, multiple currencies, concurrent change, ...).

valkeep never claims a target is "safe", and never refutes.

## Scope

- **No source code access needed**, but per-target configuration is required (where to
  read the ledger, how to authenticate, currency, unit). Not "plug an AI and go".
- Integrates as an **MCP server**, so any MCP-capable agent can call it.
- Amounts are integer minor units, a single declared currency.

## Non-goals (for now)

- Not a scanner and not a crawler.
- Does not drive the AI; it is called by one.
- One rule only, hardcoded. No generic invariant engine yet.
- No cross-account, non-monetary, or multi-currency reasoning yet.

## Safety

valkeep replays actions that move money. By design, v0.5 will refuse any target
that is not a local loopback address. Use it only against systems you
own or are authorized to test.

## License

[Apache-2.0](LICENSE).
