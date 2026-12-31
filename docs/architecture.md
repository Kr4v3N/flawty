# Architecture

One trial, from start to verdict:

1. Check that the service is the test shop, then reset it.
2. Create an account and log in.
3. Read the ledger, replay the steps, then read the ledger twice.
4. Compute the verdict and build the report.

| Module | Role | Side effects |
|---|---|---|
| `model` | Ledger entries, snapshots, evidence | none |
| `oracle` | Turns evidence into a verdict | none |
| `guard` | The only HTTP client, limited to `127.0.0.1` | network |
| `declaration` | Describes the target: setup, login, ledger | none |
| `session` | Creates the account and logs in | through `guard` |
| `template` | Fills `${name}` references | none |
| `replay` | Runs the recipe steps | through `guard` |
| `ledger` | Reads the ledger and builds a snapshot | through `guard` |
| `runner` | Runs one trial from start to verdict | through the modules above |
| `report` | Builds and verifies reports | none |
| `server`, `cli` | Entry points | MCP, terminal, files |

Rules:

- `model` and `oracle` are pure.
- Only `guard` opens connections.
- The recipe comes from an untrusted caller. The declaration, the port and the
  ledger credential come from the operator and never through MCP.
