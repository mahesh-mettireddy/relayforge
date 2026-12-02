# Supply chain tooling evidence (TASK-49)

Status: tools implemented and run locally where possible. Integrated verification is PENDING: no image was built
(no Docker in this environment) and nothing ran on GitHub Actions.

Commit used for runs: `af127be` plus the uncommitted FEAT-003 files. Commands run from the repository root.

| Check | Command | Real result |
|---|---|---|
| Lockfile consistency | `python scripts/ops/supply_chain/cli.py lockfiles` | PASS for backend (`uv.lock`), frontend and reasoning-worker (`package-lock.json`). Bundled optional wasm packages without an integrity hash are skipped (`inBundle`). |
| Fixture exclusion | `... cli.py fixtures` | PASS: `.dockerignore` excludes tests, evals, examples, docs, spikes, scripts, `.env`. Image content scan (`check_image_contents.py`) not run: needs Docker. |
| Config validation | `... cli.py config` | PASS: compose images are pinned, `.env.example` holds placeholders only. |
| Secret scan | `... cli.py secrets` with gitleaks 8.30.1 (SHA-256 checked, same pin as ci-security) | gitleaks over full history of 71 commits: exit 0, no leaks. Config review: default rules on, one path-scoped allowlist for `tests/fixtures/service_token_vectors.json`, fixture is valid JSON with no PEM private key. Report only, config not modified. |
| Backend vulnerability scan | `... cli.py vuln` with pip-audit 2.7.3 on `uv export --frozen --extra worker --no-emit-project` (includes dev group) | 0 vulnerabilities. |
| Frontend vulnerability scan | `npm audit --json` (all severities, dev included) | 0 vulnerabilities. |
| Gateway vulnerability scan | `npm audit --json` in `reasoning-worker` | 6 vulnerabilities, all in dev dependencies (vitest, @vitest/mocker, vite, vite-node, esbuild, tinypool; tinypool is rated critical). `npm audit --omit=dev` reports 0, which is what `ci-security` checks. Fixing needs `vitest@5` (breaking), a lockfile change owned by another session. Not ignored or suppressed. The `vuln` command exits 1 because of these. |
| trivy, grype, syft image SBOMs | not installed, no Docker | SKIPPED_NO_TOOL. Commands are built and tested (`syft_command`, `trivy_command`, `grype_command`) but never ran. |
| SBOM from lockfiles | `... cli.py sbom --out DIR` | CycloneDX 1.5 JSON written: backend 82 components, frontend 431, reasoning-worker 94. These are lockfile SBOMs, not image SBOMs. |
| Licence inventory | `... cli.py notices --write THIRD_PARTY_NOTICES.md`, Python licences read from a `uv sync --frozen --extra worker` environment outside the repo | 606 packages. 2 UNKNOWN (pypi colorama and tzdata, not installed on Linux so no metadata). 21 copyleft-flagged entries (MPL-2.0: axe-core, lightningcss, certifi, hypothesis, pathspec; LGPL-3.0: psycopg, psycopg-binary), needing owner review for distribution. |
| Clean-clone build | `clean_clone.verify('.', HEAD, [check_docs.py, pytest tests/ci])` | No failures at `af127be`. |
| Release gate review | `... cli.py gate-review` | 8 findings, listed with analysis in `docs/operations/CI_INTEGRATION_PATCH.md`. |
| Gate extension and tools tests | `python -m pytest tests/operations tests/ci -q` | See the feature record for the final count. |

## Not verified

- Image SBOMs, trivy and grype scans, image content scan: need Docker and tools not present.
- `ci-integration.patch` applies with `git apply --check`, but the added `operations` job and release step have not run on GitHub Actions.
- LICENSE: none created. Choosing a licence is the owner's decision.
