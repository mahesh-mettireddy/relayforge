# deploy

Compose skeleton (TASK-16). Run from the repository root:

```
bash scripts/ci/make_ci_secrets.sh          # throwaway secrets in .ci-secrets (gitignored)
chmod -R a+rX .ci-secrets                    # containers run as non-root uids
docker compose -f deploy/compose/compose.yml --profile test up --build --wait
```

- Networks, egress proxy, secrets and health follow `docs/DEPLOYMENT.md` sections 2 to 7.
- Secrets are file-backed from `SECRETS_DIR` (default `.ci-secrets`). Nothing secret is committed. `deploy/dex/config.yaml.example` is a template only.
- The `app` profile (api, relay, worker, migrate) builds from `deploy/docker/backend.Dockerfile` but is excluded from dev, test and demo until the backend entry points exist (TASK-19 to TASK-21). Dex needs a rendered `dex_config.yaml` in `SECRETS_DIR`. `make_ci_secrets.sh` writes a CI-only one (mockCallback connector, one static client with a random secret, no users).
- Memory and CPU limits are provisional until TASK-13 measures them.
- `deploy/compose/check_config.py` asserts network and secret invariants on `docker compose config --format json`.
