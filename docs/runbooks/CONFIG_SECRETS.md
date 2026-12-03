# Configuration and secrets (DEPLOYMENT 4.2, DEP-RB-06, T28)

Part of the [runbook index](README.md). Written from `docs/DEPLOYMENT.md` and read-only checks of `deploy/`. Placeholders in angle brackets are filled from the deployment, never from this document.

## Preconditions

- A directory outside the repository, readable only by the deploying user, one file per secret.
- The secret names in `deploy/compose/compose.yml`: `pg_admin`, `pg_api`, `pg_worker`, `pg_relay`, `pg_grader`, `pg_temporal`, `pg_temporal_schema`, `gateway_hs256`, `session_signing`, `dex_config`.

## Commands

```
umask 077
mkdir -p "$HOME/relayforge-secrets"
for n in pg_admin pg_api pg_worker pg_relay pg_grader pg_temporal pg_temporal_schema gateway_hs256 session_signing; do
  head -c 32 /dev/urandom | base64 | tr -d '\n=+/' > "$HOME/relayforge-secrets/$n"
done
export SECRETS_DIR="$HOME/relayforge-secrets"
```
Render `dex_config.yaml` from `deploy/dex/config.yaml.example` into the same directory, see [OIDC_DEX.md](OIDC_DEX.md). Names and placeholders for environment variables are in `.env.example`. Do not print or paste secret values.

## Expected

- One non-empty file per secret name, mode 600. Nothing under the repository changed (`git status` is clean).

## Verification

- `ls -l "$SECRETS_DIR"` shows only the expected names and modes. Do not `cat` any file.
- `python scripts/ci/redact_logs.py` is the log scrubber used by CI. Run service logs through it before attaching them to a ticket.
- The history scan runs in CI (`.gitleaks.toml`). Run `gitleaks` locally if it is installed.

## Recovery

- If a value was printed or committed, treat it as leaked: follow [SECRET_ROTATION.md](SECRET_ROTATION.md) and [INCIDENT_RESPONSE.md](INCIDENT_RESPONSE.md).

## Known limitations

- `scripts/ci/make_ci_secrets.sh` writes CI-only values into the gitignored `.ci-secrets`. It is not a production secret process.
- `MODEL_PROVIDER_KEY_FILE` is deliberately unset in the compose file, see [MODEL_PROVIDER.md](MODEL_PROVIDER.md).
- A vault-backed `SecretResolver` is LATER (DEPLOYMENT 4.2).

## Exercised

NO. Not run against a live stack. Commands and file references were checked statically by `scripts/ops/check_runbooks.py` (paths exist, compose services and profiles exist in `deploy/compose/compose.yml`). No Docker was available.
