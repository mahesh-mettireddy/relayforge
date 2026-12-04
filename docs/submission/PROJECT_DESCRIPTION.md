# RelayForge: project description

Text for the submission form. Product facts only; what is gated or open is in
[KNOWN_LIMITATIONS.md](KNOWN_LIMITATIONS.md).

## Tagline

Keep your systems. Add intelligence. Retain control.

## The problem

Most business work still runs on systems that were never built for AI: a ledger in a SQL database, a nightly CSV
drop, a ticketing REST service. Teams that want AI assistance face two bad options. They can replace or wrap those
systems, which is slow and risky, or let a model act on them directly, which nobody responsible for the data will
accept. They need a way to add AI to the systems they keep, prove it works on their own data first, and stay in
control of every change it makes.

## What RelayForge does

RelayForge is a self-hosted integration platform that puts AI workflows on top of existing systems without
changing them.

- **Connect what exists.** Forge adapters for SQL, files, REST and MCP use the credentials the owner approves,
  read-only unless a write capability is registered. A connector is validated before it can be used.
- **Shadow first.** A new workflow runs next to the existing process and writes nothing. A deterministic
  comparison (decimal arithmetic) reports where its result and the existing process agree and where they differ.
- **Activate on evidence.** An activation is bound to the exact contract revision and to a holdout evaluation
  that passed declared thresholds, on a dataset with a recorded independent review. When the prompt, model
  profile, policy or a connector revision changes, it is stale. In this release the demo shows the refusal, not
  an activation: the demo evaluation is INCONCLUSIVE and the committed dataset has no recorded review.
- **Govern every write.** A second person approves the exact action (its canonical hash). At claim time the executor
  re-checks the approval, activation, policy revision, connector revision, budget and tenant state, sends the
  write once with an idempotency key, and verifies it at the target. An unknown outcome is reconciled, never
  resent.
- **Survive failure.** Runs are Temporal workflows over PostgreSQL state. A killed worker or relay resumes
  without a duplicate step, charge or write.
- **Keep data where it belongs.** Every table is tenant-scoped with row-level security and restricted database
  roles. A privacy filter screens model input and output, and the model is reached only through an internal
  gateway behind an egress allow-list.

## The demonstration scenario

A synthetic financial reconciliation (`examples/financial-reconciliation`): a settlement ledger in PostgreSQL
behind a read-only view, settlement files, a ticket REST service for exceptions and an MCP server with a reference
rate tool. RelayForge reads the ledger and the settlement files and compares its classification with the existing
baseline script, which ignores currency, so the comparison shows where the two disagree. Opening an exception
ticket is the governed write; in this release that write capability stays behind the registration gate (ADR-22).
All identifiers and amounts are generated.

The demo makes no live model call and shows no AI response. Its shadow run and evaluation are deterministic.
The evaluation measures the deterministic comparison against independent expected results on a small synthetic
dataset. It does not measure model answer quality.

## How it is built

Python 3.12 (FastAPI, Temporal Python SDK, psycopg 3, Alembic, Presidio and spaCy), TypeScript (React frontend,
Node model gateway), PostgreSQL 16, Temporal, Dex for OIDC, Caddy, Squid, Docker Compose, GitHub Actions. Hexagonal
architecture with import-linter contracts; an OpenAPI contract drives the generated frontend client.

## Measured, with conditions

| Figure | Value | Conditions |
|---|---|---|
| Run admission latency, `POST /v1/runs` to durable commit | p50 9.1 ms, p95 11.3 ms (60 samples, concurrency 1); p95 81.9 ms at 10, 185.3 ms at 25 (100 samples each) | Warm; API in its own process with production pool settings, client on the same host; one workspace with 1 to 262 runs; local PostgreSQL 16.2; Intel Xeon Platinum 8488C, 8 vCPU, 31 GB; no model call. The SRD target is p95 at most 200 ms. |
| Accepted workflows | 100 of 100 admitted, started once and completed; 18.1 completed per second after admission | Same host; real relay and Temporal dev server; one worker; planner replaced by a scripted test double, so no inference is included |
| SSE time to first event | p50 15.3 ms, p95 23.5 ms (30 samples) | Same host; replay of a committed event |
| Idle memory of the full demo stack | 635.8 to 637.0 MiB summed peak; 655.7 MiB during an authenticated Shadow journey | GitHub-hosted runner, 4 vCPU, about 15 GiB, 13 long-running containers, commit `efbd1ef`, CI runs 47345552151 and 47345552388 (docs/operations/RESOURCE_MEASUREMENTS.md) |

The first three rows come from `tests/performance` on 3 December 2026 (commit `0c28d9a`). They are measurements of
one host, not a capacity claim. Model latency and provider throttling were not measured.
