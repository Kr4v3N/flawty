# Contributing

Thanks for your interest in flawty.

## Setup

You need Python 3.11 or later, [uv](https://docs.astral.sh/uv/) and `make`.

```bash
make install
make check
```

`make check` runs the linter, the type checker and the tests. CI runs the same
three on Python 3.11 and 3.12.

## How to work on a change

1. Open or pick an issue. For a new rule, open an issue first, so that we agree on
   what counts as a proof.
2. Write a test that fails for the right reason, then the code that makes it pass.
3. Keep one topic per pull request, and say what you tested.

## Design rules

- `model` and `oracle` stay pure: no network, no files, no clock.
- Every network request goes through `guard`. No other module opens a connection.
- When the data does not support a verdict, the answer is `INCONCLUSIVE`. Never guess.
- Changes to `guard` or `oracle` need a maintainer review and tests for the refused cases.

See [docs/architecture.md](docs/architecture.md) for the module boundaries.
