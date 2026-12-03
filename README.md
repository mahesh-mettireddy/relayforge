# RelayForge

Governed AI workflows against SQL, file, REST and MCP systems. Backend (`backend/`), reasoning worker gateway
(`reasoning-worker/`), frontend (`frontend/`), deployment (`deploy/`), contracts (`contracts/`) and documentation (`docs/`).

- Architecture and requirements: `docs/`, start at `docs/TASKS.md` and `docs/DEPLOYMENT.md`.
- Operations (backup, restore, release engineering): `docs/operations/` and `docs/runbooks/`.
- Supply chain checks: `python scripts/ops/supply_chain/cli.py --help`.
- Release gate and CI scripts: `scripts/ci/`, with tests in `tests/ci/`; operations tests in `tests/operations/`.
- Third-party licences: `THIRD_PARTY_NOTICES.md`. Original project code is licensed under [Apache-2.0](LICENSE). Dependencies retain their own licences.
