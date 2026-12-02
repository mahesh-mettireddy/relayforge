# Tasks: L1 Shadow workflow

Task IDs match `docs/TASKS.md`. Dependencies and exit workflows are defined there. Heavy verification runs in GitHub Actions (ADR-23). Do not run the Docker stack locally.

- [ ] TASK-01 Finish CA-3 corrections and keep `scripts/ci/check_docs.py` clean
- [ ] TASK-02 SPK-03 RLS and relay isolation (`spikes/spk03-rls`, workflow `spk-03-rls`)
- [ ] TASK-14 Backend scaffold with import-linter contracts
- [ ] TASK-15 Gateway scaffold
- [ ] TASK-16 Compose skeleton with internal networks and egress proxy
- [ ] TASK-17 Domain model and ports
- [ ] TASK-18 Migrations, roles, grants and RLS from DATA_MODEL
- [ ] TASK-19 Identity (Dex, JWKS, session, CSRF)
- [ ] TASK-20 API: admission, idempotency, runs, commands, SSE
- [ ] TASK-21 Outbox relay and reconciliation workflows
- [ ] TASK-22 Forge registry and read adapters, SecretResolver
- [ ] TASK-23 Connector validation workflow
- [ ] TASK-24 Privacy filter and canary suite
- [ ] TASK-25 Context engine and planner activity
- [ ] TASK-26 Pi gateway proposal path
- [ ] TASK-27 `compute.match_records` and the shadow workflow
- [ ] TASK-28 Evidence engine
- [ ] TASK-29 Frontend shell and read views
- [ ] TASK-30 Example environment

Checkpoint: a Connect, Validate, Shadow run with zero writes is demonstrable and `ci-integration`, `ci-security` are green on the same commit.
