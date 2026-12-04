# RelayForge

**Keep your systems. Add intelligence. Retain control.**

RelayForge connects AI workflows to the systems a business already runs: SQL databases, file drops, REST services
and MCP servers. Nothing is migrated or replaced. A workflow first runs in shadow mode next to the existing
process, its results are compared and evaluated, and only an activation backed by that evidence lets it act.
Every write to a legacy system needs an exact, independent approval, is sent once with an idempotency key, and is
verified against the target afterwards.

## What it does

| Step | What happens | Where |
|---|---|---|
| Connect | Register a connector to an existing system with read-only credentials, validate it, publish its capabilities. | Forge Registry `/connectors` |
| Describe | Define the workflow contract: inputs, outputs, budgets, model profile, policy and privacy policy. | Workflow Studio `/workflows` |
| Shadow | Run the workflow without any write. Compare its result with the existing process. | Run Explorer `/runs`, Mission Control `/runs/:id/mission` |
| Evaluate | Score the deterministic shadow path offline against labelled synthetic cases and declared thresholds. A required gate that no suite measured is unknown and never passes. | Evaluation Lab `/evaluations` |
| Activate | Bind an activation to the exact contract revision and a passing holdout evaluation on a dataset with a recorded independent review. A change to any dependency makes it stale. The demo ships no activation: its evaluation is INCONCLUSIVE and its dataset has no recorded review. | Governance Center `/governance` |
| Approve and execute | A second person approves the exact action hash; the executor re-checks authority at claim time, sends once and verifies the effect. | Approval Inbox `/approvals` |
| Inspect | Durable event timeline, context provenance and token counts, audit trail. | Context Inspector `/runs/:id/context`, Operations `/operations` |

Durable execution runs on Temporal; PostgreSQL holds all business state with row-level tenant isolation;
a Presidio-based privacy filter screens what reaches the model; the model is called only through an internal
gateway with an egress allow-list. The demo itself makes no model call (see
[KNOWN_LIMITATIONS](docs/submission/KNOWN_LIMITATIONS.md)).

## Architecture

```
browser ── Caddy (only published port) ──┬── frontend (React, static)
                                         ├── API (FastAPI) ── PostgreSQL (RLS, restricted roles)
                                         └── Dex (OIDC)          │  outbox
                                                                 ▼
                         relay ── Temporal ── worker ──┬── model gateway ── egress proxy ── model provider
                                                       └── Forge adapters ── SQL / file / REST / MCP systems
```

- Components, trust boundaries and topology: [docs/HLD.md](docs/HLD.md). Decisions: [docs/ADR.md](docs/ADR.md).
- Detailed design: [docs/LLD.md](docs/LLD.md), data model [docs/DATA_MODEL.md](docs/DATA_MODEL.md),
  API [docs/API_CONTRACTS.md](docs/API_CONTRACTS.md) and [contracts/openapi.json](contracts/openapi.json),
  security [docs/SECURITY.md](docs/SECURITY.md), agent harness [docs/AGENT_HARNESS.md](docs/AGENT_HARNESS.md).
- Deployment design: [docs/DEPLOYMENT.md](docs/DEPLOYMENT.md). Tests: [docs/TEST_STRATEGY.md](docs/TEST_STRATEGY.md).

Code: `backend/` (API, relay, worker, migrations), `reasoning-worker/` (model gateway), `frontend/`,
`deploy/` (Compose, images, Caddy, Dex, Squid), `examples/financial-reconciliation/` (synthetic legacy systems).

## Quickstart (Linux Docker host)

Requirements: Linux on x86_64 or ARM64, Docker Engine with the Compose v2 plugin, `python3` and `curl`.
For Oracle ARM64, use the [private bootstrap and mobile operations guide](docs/runbooks/OCI_MOBILE_OPERATIONS.md).

```
git clone --branch integration/relayforge-candidate https://github.com/mahesh-mettireddy/relayforge.git
cd relayforge
scripts/demo/up.sh
```

`up.sh` generates every secret and one login per demo role under `.demo/` (gitignored), builds and starts the
Compose stack with the synthetic legacy systems (a ledger database with a read-only role, a ticket REST service, an
MCP server), runs the database migrations, checks that Caddy on `127.0.0.1:8080` is the only published port, waits
for the health checks and provisions the demo workspace (starting and waiting for the shadow run when the
provisioning entry point supports it). It then prints the URL (`http://localhost:8080`) and the
users; their passwords are only in `.demo/demo-users.txt` (mode 0600). If the provisioning entry point in your
checkout reports a step as `NOT_AVAILABLE`, `up.sh` lists it and exits with code 3 while the stack keeps running.

The demo runs with the `l1-shadow` release profile. It accepts shadow and dry-run submissions and rejects
live submissions and new activation publication at the server. Existing evidence stays readable. Governed
writes remain subject to the separate ADR-22 gate.

| Command | Effect |
|---|---|
| `scripts/demo/up.sh` | Start or resume the demo. Safe to repeat: secrets, users and data are kept. |
| `scripts/demo/check.sh` | Health checks and a real login of the demo operator. |
| `scripts/demo/down.sh` | Stop the demo and keep its data. `up.sh` resumes it. |
| `scripts/demo/reset.sh --yes` | Delete the demo containers, volumes, secrets and users. |
| `docker compose --profile backup run --rm backup --quiesce-attested` | Encrypted backup of the application database to the `backup-data` volume ([runbook](docs/runbooks/BACKUP_RESTORE.md)). Run with the Compose settings in `.demo/runtime.env`. |

Settings (bind address, public URL, workspace slug) are in [deploy/demo/.env.example](deploy/demo/.env.example).
On a remote host keep the default bind address and use an SSH tunnel:
`ssh -L 8080:127.0.0.1:8080 user@host`, then open `http://localhost:8080`. Session cookies are Secure, so any
other URL must be HTTPS through a TLS proxy you operate. PostgreSQL, Temporal, Dex and the services stay on
internal networks. Runbooks: [docs/runbooks/](docs/runbooks/) (backup and restore, worker restart, reconciliation).

### Measured footprint

The current figures and their sources are in
[docs/operations/RESOURCE_MEASUREMENTS.md](docs/operations/RESOURCE_MEASUREMENTS.md). They come from CI artifacts of
commit `efbd1ef` (`ci-integration` [run 47345552151](https://github.com/mahesh-mettireddy/relayforge/actions/runs/47345552151),
`ci-oci-arm64` [run 47345552388](https://github.com/mahesh-mettireddy/relayforge/actions/runs/47345552388)) on a
GitHub-hosted runner with 4 vCPU and about 15 GiB memory, Docker 28.0.4, 13 long-running containers (profiles `app`
and `demo` with the example systems), synthetic data, no model call.

| Figure | Value |
|---|---|
| Sum of the per-container peak memory, idle | 635.8 to 637.0 MiB (largest: worker 157 to 162 MiB, PostgreSQL 120 to 122 MiB, Temporal 76 to 80 MiB) |
| Sum of the per-container peak memory, authenticated Shadow journey | 655.7 MiB (698.0 MiB on commit `d7a9c8e`, so runs differ by about 42 MiB) |
| Sum of the configured memory limits of the 13 long-running containers | 3776 MiB (the one-shot `migrate`, `temporal-schema`, `temporal-namespace` and the optional `backup` profile add 1024 MiB while they run) |
| Highest CPU peak of one container during the journey | 10.57 % of one core (gateway) |
| `docker compose up -d --wait` to healthy | 42.5 to 43.5 s with images built; image build 119.6 s |

These are measurements of one runner with one user. Plan for the configured limits (about 3.7 GiB) plus the
operating system, and measure your own host under load before relying on it.

## Development and verification

| Area | Command or workflow |
|---|---|
| Backend lint, types, architecture | `cd backend && uv sync --frozen && uv run ruff check . ../tests && uv run mypy && uv run lint-imports` |
| Backend tests | `uv run pytest ../tests/unit ../tests/architecture`; database suites need `RELAYFORGE_TEST_ADMIN_DSN` |
| Chaos and performance (T24) | `uv run pytest ../tests/chaos ../tests/performance` (real PostgreSQL and a Temporal dev server) |
| Frontend | `cd frontend && npm ci && npm run lint && npm run typecheck && npm test && npm run build` |
| CI | `.github/workflows/`: ci-fast, ci-integration, ci-security, ci-browser, ci-reliability, ci-supply-chain, ci-eval, ci-release |

## Status and limitations

Last fully CI-verified commit: `75b5f9e` (`ci-fast`, `ci-integration` including a clean-clone `demo-up`,
`ci-browser`, `ci-reliability`, `ci-security`, `ci-t06`, `ci-oci-arm64` and `spk-03-rls` succeeded). `ci-supply-chain`
fails on one HIGH CVE in the temporalio 1.37.0 wheel, for which no upstream fix exists (rechecked 4 December 2026).
Later commits change documentation, submission text and the frontend. The final candidate SHA is in the latest comment
on PR #46. This is a Shadow-tier (L1) demo. It makes no live model call, creates no activation and is not
production-ready: the independent security review (G2) and the release verification (G3) are not done.
Judges: [docs/submission/JUDGE_TESTING.md](docs/submission/JUDGE_TESTING.md). Owner actions:
[docs/submission/OWNER_ACTIONS.md](docs/submission/OWNER_ACTIONS.md).

What works, what is gated and what is still open is listed in
[docs/submission/KNOWN_LIMITATIONS.md](docs/submission/KNOWN_LIMITATIONS.md). Image vulnerability findings and their
upstream status: [docs/operations/IMAGE_VULNERABILITY_REMEDIATION.md](docs/operations/IMAGE_VULNERABILITY_REMEDIATION.md).

## Licence

Original project code is licensed under [Apache-2.0](LICENSE). Dependencies keep their own licences:
[THIRD_PARTY_NOTICES.md](THIRD_PARTY_NOTICES.md). All example data is synthetic.
