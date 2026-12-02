# RelayForge CI strategy

Decision: [ADR.md](ADR.md) ADR-23. GitHub Actions is a temporary test laboratory. It is not production hosting. Nothing here has run yet.

## 1. Workflows

All workflows use `ubuntu-24.04`, `permissions: contents: read` (the release workflow adds `actions: read`), `concurrency` (group per workflow, event and ref; `cancel-in-progress` only for `pull_request` runs, so push, schedule and dispatch runs are never cancelled), dependency caching, and third-party actions pinned to commit SHAs. Artifacts are kept 7 days after `scripts/ci/redact_logs.py`.

Push triggers are limited to `main`, `chore/ci-strategy` and `integration/**` (no `branches-ignore`), so a PR does not run twice. The release gate selects runs by head SHA and workflow path, and a branch with no PR (`integration/**`) or `main` (release mode) needs its own push run. `tests/ci/test_workflow_policy.py` pins the trigger table for all 14 workflows.

| Workflow | Trigger | Purpose | Secrets |
|---|---|---|---|
| `ci-fast` | PR, push to non-main | Docs checks, lint, types, import-linter, unit and architecture tests | None |
| `ci-integration` | PR, push, manual | Compose stack with PostgreSQL, Temporal, worker with Presidio, gateway, adapters, example MCP. Integration and contract tests without a provider | None. Throwaway random files |
| `ci-security` | PR, push, manual | gitleaks over full history, dependency audit, security suite (T06, T07, T08, T09, T21, T22), image content scan | None |
| `ci-browser` | PR, push, manual | Playwright against the Compose stack. Trace, screenshot and video on failure only | None |
| `ci-reliability` | Same-repo PR, nightly, manual | Worker kill, relay crash, duplicate delivery, concurrent approvals, unknown outcome, stale approval, tenant isolation under load, SSE reconnect. Measured durations | None |
| `ci-eval` | Manual, nightly, push to main. Never `pull_request` | Live-provider tests and evaluations (SPK-01, SPK-07) | `RELAYFORGE_MODEL_API_KEY` in environment `model-eval` |
| `ci-release` | Tag `v*`, manual | Requires every stage job to have succeeded on the exact commit, and traceability to contain no VERIFIED row without evidence | None (`GITHUB_TOKEN`, read) |

## 2. Status semantics

- A stage job whose inputs do not exist yet is skipped. Skipped is `NOT_STARTED`. It is never reported as passed, and `ci-release` fails on it.
- `ci-eval` without the key reports `BLOCKED`. The job summary says so.
- A requirement becomes `VERIFIED` in [REQUIREMENTS_TRACEABILITY.md](REQUIREMENTS_TRACEABILITY.md) only with a link to a run of the workflow that covers it.

## 3. Secrets

- Pull request workflows carry no secret. `pull_request_target` is not used.
- The provider key lives in the GitHub environment `model-eval` and is read only by `ci-eval`. It is written to a mode 0600 file, never to an argument, environment of a test step or log. The owner must create the environment and the secret `RELAYFORGE_MODEL_API_KEY` in the repository settings. It is never pasted into chat.
- Stack secrets are random per run (`scripts/ci/make_ci_secrets.sh`) and held in the gitignored `.ci-secrets/`.

## 4. Measurements recorded per run

Runner CPU, memory and disk (`nproc`, `free -m`, `df -h`), time to a ready stack, `docker stats` snapshot, test durations. They are written to the job summary and the evidence artifact. Unmeasured values are `unknown`.

## 5. Branches and gates

Work happens on development branches and pull requests. `main` is protected by the owner in repository settings. Required checks are the `ci-fast`, `ci-integration`, `ci-security`, `ci-browser` and `ci-reliability` jobs once they exist. No check is waived or skipped to get a green result. Pushes to other branches do not run CI until a pull request is opened (deliberate: it avoids duplicate push and `pull_request` runs). Stage workflows on `main` and `integration/**` have no `paths` filter on push, so every head SHA gets evidence for every stage; only `pull_request` runs may be path-filtered.

## 6. Failure handling

On a red run: read the failed job log and artifacts, reproduce, find the root cause, fix, add a regression test, push, and rerun the affected workflow. The GitHub CLI is installed on the development host and authenticated (keyring session, scopes repo, read:org, gist). Use `gh run list`, `gh run view <id> --log-failed` and `gh run download <id>`. If `gh` is not on PATH in a shell, add `C:\Program Files\GitHub CLI`. `scripts/ci/junit_annotations.py` also publishes test failures as annotations for unauthenticated REST reads.

## 7. Known limits

- Hosted runners have no network policy equivalent to production. Egress tests (T07, T21) verify Compose network membership and the allowlisting proxy only.
- A standard runner's memory has not been measured against this stack (SPK-08). If the stack does not fit, the smallest correction is to split services across jobs, not to remove architecture.
- Workflows that reference `deploy/compose/compose.yml`, `backend/`, `frontend/` and `tests/` cannot pass until those exist.
