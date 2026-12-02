# Operational readiness baseline

Recorded on branch `feat/operational-readiness` at 7ef4090 (Python 3.11.15, Amazon Linux 2023, Kiro Cloud sandbox, no Docker).

## Existing checks

| Command | Result |
|---|---|
| `python -m pytest tests/ci -q` | 41 passed, 20 subtests passed in 0.18s |
| `python scripts/ci/check_docs.py` | 0 finding(s) |

## PostgreSQL binaries

| Attempt | Result |
|---|---|
| `which psql pg_dump pg_ctl initdb` | none on PATH, `/usr/lib/postgresql` absent |
| `apt-get` | not present (Amazon Linux 2023) |
| `dnf install postgresql-server` | failed: `/var/log/dnf.log` is on a read-only filesystem |
| `pip download postgresql-wheel` | no matching distribution |
| `pip install pgserver` into a venv at `/projects/sandbox/.pgenv/v` (outside the repository) | succeeded. Bundled binaries: `psql`, `pg_dump`, `pg_restore`, `initdb`, `pg_ctl`, `postgres`, `pg_basebackup`, all PostgreSQL 16.2 (`pg_dump --version`, `psql --version`, `initdb --version`) |

Binary directory: `/projects/sandbox/.pgenv/v/lib/python3.11/site-packages/pgserver/pginstall/bin`. Add it to PATH to run PostgreSQL-backed checks. Writes under `/tmp` and `$HOME` are read-only or not persistent in this sandbox, so the venv lives in the workspace and is not committed.
Not yet done: starting a server with `initdb` and `pg_ctl`, and running a drill. Server start is not verified by this baseline.

## Ownership check for README, LICENSE, NOTICE

- `git ls-files` lists no root `README.md`, `LICENSE` or `NOTICE`. `git log -- README.md LICENSE NOTICE` is empty.
- `gh api repos/mahesh-mettireddy/relayforge/pulls/N/files` for PRs #25, #24, #22, #20 and #18 (all open) lists no file of these names. #24 touches `docs/evidence`, which is a different path from this work's `docs/evidence/operational-readiness/` and is not a conflict on file names.

## Dependency status

TASK-46, 47, 48, 49, 50 and 56 are NOT_STARTED in `docs/TASKS.md`. TASK-04 is BLOCKED. See `docs/operations/GSD_PLAN.md`.
