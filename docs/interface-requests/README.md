# Interface requests

Changes that another package owns, written as exact patches. The owner reviews and applies them.

## runtime-composition.patch (SRE crew, `deploy/**`)

Owner: SRE. Apply with `git apply docs/interface-requests/runtime-composition.patch` from the repository root.

What it changes

- `deploy/docker/backend.Dockerfile` gets two targets. `api` (the last stage, so the default) is built with
  `uv sync --frozen --no-dev` and holds no Presidio, spaCy, mcp or spaCy model. `worker` adds
  `--extra worker` and installs the pinned `en_core_web_sm-3.8.0` wheel after the last sync, verified by
  SHA-256 (`1932429d...fb85`, the wheel `ci-security` privacy-canaries uses). Nothing is downloaded at runtime.
- `deploy/compose/compose.yml`: the `api`, `relay` and `migrate` services build `target: api`, the `worker`
  service builds `target: worker`. Before this, `relayforge-worker` was built from the same Dockerfile as
  `relayforge-api`, so the worker image had no spaCy and failed closed with
  `PrivacyFilterError: spaCy unavailable: ModuleNotFoundError`.

Why

- Worker fails closed by design (DEPLOYMENT section 7, D-A05). The image, not the code, was wrong.
- The api image must not contain the worker stack. `tests/unit/entrypoints` proves the api and relay import sets.

Checks to run after applying (Docker was not available where this was written, so the build steps were
reproduced with `uv` into two environments and their import sets compared: api has no presidio_analyzer, spacy,
mcp or en_core_web_sm; worker has all four and `PresidioPrivacyFilter.create()` succeeds; a wrong SHA-256 is rejected)

    docker build -f deploy/docker/backend.Dockerfile --target api -t relayforge-api .
    docker build -f deploy/docker/backend.Dockerfile --target worker -t relayforge-worker .
    docker run --rm relayforge-api python -c "import importlib.util as u; assert not any(u.find_spec(m) for m in ('presidio_analyzer','spacy','mcp','en_core_web_sm'))"
    docker run --rm relayforge-worker python -c "from relayforge.infrastructure.privacy.presidio_filter import PresidioPrivacyFilter as P; P.create()"

Not in the patch, for the owner to decide

- Secret files. `scripts/ci/make_ci_secrets.sh` uses `umask 077`. The services run as uid 10001, and file based
  Compose secrets keep the host mode, so a job that does not `chmod -R a+rX .ci-secrets` (as ci-integration,
  ci-security and ci-browser do) makes `api`, `relay` and `worker` fail with a named, unreadable file. The
  footprint workflow must do the same.
- `rf_admin` is the bootstrap superuser of the postgres container. Services refuse any role that is a superuser or
  has BYPASSRLS (`assert_least_privilege_role`), so they cannot be pointed at it by mistake.
- `worker` mounts `pg_grader`. Nothing in the worker process reads it, and `check_config.py` allows it, so it is left.
