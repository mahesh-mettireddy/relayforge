# RelayForge

**An AI operations console for verifying new workflows against the systems you already run.**

RelayForge connects workflows to SQL databases, file drops, REST services, and MCP servers. A workflow starts in Shadow mode, reads the same inputs as an existing process, and records where the two results agree or differ. Operators can inspect the run, trace its inputs, and review evaluation evidence before any workflow can be authorized to act.

## What the demo shows

The built-in financial reconciliation demo compares a settlement file with a synthetic legacy ledger. In the verified demo run, **197 of 200 records agreed**. The legacy process marked three records as matched because it ignored currency. RelayForge identified all three discrepancies. The run completed with zero writes.

| Screen | What to inspect |
| --- | --- |
| Overview | Workspace status and the guided reconciliation journey |
| Forge Registry | Validated connectors and their capability scopes. The `legacy-ledger` SQL connector exposes a read-only capability. |
| Workflow Studio | The published reconciliation contract and its immutable revision |
| Run Explorer | Completed run status, the agreement breakdown, and legacy and candidate results side by side |
| Mission Control | Execution snapshot, connection state, and events received by the console |
| Context Inspector | Input provenance and explicit reporting of unknown token usage |
| Evaluation Lab and Governance | The **INCONCLUSIVE** evaluation, missing evidence, and the closed activation and write gates |

## Architecture

```mermaid
flowchart LR
    Browser[Operator browser] --> Caddy[Caddy ingress]
    Caddy --> React[React console]
    Caddy --> API[FastAPI]
    Caddy --> Dex[Dex OIDC]
    API --> DB[(PostgreSQL with row-level security)]
    DB -->|Transactional outbox| Relay[Outbox relay]
    Relay --> Temporal[Temporal]
    Temporal --> Worker[Workflow worker]
    Worker -->|Scoped reads| Adapters[Forge adapters]
    Adapters --> Sources[SQL, files, REST, MCP]
    Worker -->|Filtered context| Gateway[Internal model gateway]
    Gateway --> Proxy[Egress proxy]
    Proxy --> Provider[Optional model provider]
```

- **Ingress and identity.** Caddy serves the React console and routes API and sign-in traffic to FastAPI and Dex. By default, the demo publishes only `127.0.0.1:8080`.
- **Execution and evidence.** PostgreSQL stores workspace state and run evidence under row-level tenant isolation. A transactional outbox hands work to Temporal through the relay. Workers use scoped Forge adapters to reach source systems.
- **Model boundary.** A Presidio-based filter screens model context. Model traffic goes through a separate gateway and an egress allow-list. The reconciliation demo uses deterministic logic and makes zero live model calls.
- **Governed execution.** The architecture binds activation to a specific workflow revision and passing holdout evidence from an independently reviewed dataset. The governed write path requires independent approval of the exact action, rechecks authority at execution, and records verification against the target. The L1 demo keeps this path closed.

## Run the local demo

Use a Linux x86-64 or ARM64 host with Docker Engine, Compose v2, Python 3, and curl. Allow around 4 GiB of RAM and 20 GiB of disk. The first build takes several minutes.

```bash
git clone --branch frontend/enterprise-console-polish https://github.com/mahesh-mettireddy/relayforge.git
cd relayforge
scripts/demo/up.sh
scripts/demo/check.sh
```

Open [http://localhost:8080](http://localhost:8080) on the machine running the demo. Use the `operator` entry from your install’s `.demo/demo-users.txt`, then select **Explore Financial Reconciliation** on Overview. The generated credentials belong to your local install.

To inspect the ledger, open **Forge Registry → SQL → legacy-ledger**. In **Run Explorer**, open **Shadow comparison**. In **Evaluation Lab**, choose **Runs → Open report** to see the evaluation and the activation gate. [Full local walkthrough](docs/submission/JUDGE_TESTING.md)

Run `scripts/demo/down.sh` to stop the stack and preserve its data. `scripts/demo/up.sh` resumes it. For a remote Linux host, forward the loopback port through a private tunnel.

## Release scope

The local demo uses the `l1-shadow` profile and synthetic data. Its offline evaluation remains **INCONCLUSIVE** because seven required external gates have no attached measurements. The demo dataset has no recorded independent review, activation publication is disabled in L1, and ADR-22 keeps governed writes closed.

This build is intended for private demonstration. The independent security review and production release verification remain open, including an unresolved supply-chain finding in the API and worker images. [Known limitations](docs/submission/KNOWN_LIMITATIONS.md) · [Image remediation status](docs/operations/IMAGE_VULNERABILITY_REMEDIATION.md)

## Repository guide

| Path | Contents |
| --- | --- |
| [`frontend/`](frontend/) | React and TypeScript operations console |
| [`backend/`](backend/) | FastAPI service, relay, Temporal worker, and migrations |
| [`reasoning-worker/`](reasoning-worker/) | Internal model gateway |
| [`deploy/`](deploy/) | Docker Compose, ingress, identity, and network configuration |
| [`examples/financial-reconciliation/`](examples/financial-reconciliation/) | Synthetic source systems and the independent legacy baseline |
| [`evals/`](evals/) | Reconciliation datasets and evaluation thresholds |

[System design](docs/HLD.md) · [Architecture decisions](docs/ADR.md) · [OpenAPI contract](contracts/openapi.json) · [Security model](docs/SECURITY.md) · [Test strategy](docs/TEST_STRATEGY.md) · [Runbooks](docs/runbooks/) · [Measured resource footprint](docs/operations/RESOURCE_MEASUREMENTS.md)

## License

RelayForge is licensed under [Apache-2.0](LICENSE). Dependencies retain their own licenses as listed in the [third-party notices](THIRD_PARTY_NOTICES.md).
