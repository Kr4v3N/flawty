# Architecture

Interfaces are provisional until the first end-to-end `CONFIRMED`.

| Module | Role | Side effects |
|---|---|---|
| `model` | Ledger entries, snapshots, evidence | none |
| `oracle` | Turns evidence into a verdict | none |
| `guard` | The only HTTP client, limited to `127.0.0.1` | network |
| `declaration` | Describes the target: setup, login, ledger | none |
| `session` | Creates the account and logs in | through `guard` |
| `replay` | Runs the recipe steps | through `guard` |
| `ledger` | Reads the ledger and builds a snapshot | through `guard` |
| `runner` | Runs one trial from start to verdict | through the modules above |
| `report` | Writes and verifies reports | files |
| `server`, `cli` | Entry points | MCP, terminal |

Rules:

- `model` and `oracle` are pure.
- Only `guard` opens connections.
- The recipe comes from an untrusted caller. The declaration, the port and the
  ledger credential come from the operator and never through MCP.
