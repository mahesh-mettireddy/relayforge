# Round B resolution: runtime and privacy

Branch `work/w4-privacy-runtime`, merged with `origin/integration/relayforge-candidate` (efbd1ef). Classification values: FIXED (fixed on this branch), ALREADY_FIXED (the candidate fixed it differently and its fix is kept).

| Finding | Subject | Class | Fix | Tests |
|---|---|---|---|---|
| B2-01 | `exact_fields` exempts declared scalar leaves only | FIXED | 9915e49 | tests/unit/worker/test_shadow_privacy.py |
| B2-02 | Bounded envelopes | FIXED | 9915e49 | tests/unit/worker/test_shadow_privacy.py |
| B2-03 | CSV header is scanned | FIXED | 9915e49 | tests/unit/worker/test_shadow_privacy.py |
| B2-04 | Approved privacy rule gate | FIXED | 9915e49 | tests/unit/worker/test_shadow_privacy.py |
| B1-01 | Reject mixed deterministic contracts | FIXED | 9915e49 | tests/unit/worker/test_deterministic_plan.py |
| B1-05 | Deterministic contract validation | FIXED | 9915e49 | tests/unit/worker/test_deterministic_plan.py |
| B2-05 | `RELAYFORGE_ENV` fails closed unless dev, ci or demo | FIXED | f27a9b8 | tests/unit/provisioning/test_roles_and_guard.py, tests/security/provisioning/test_provisioning_db.py |
| B2-07 | Demo steps run as `rf_api` | FIXED | f27a9b8, merge commit (see below) | tests/security/provisioning/test_scoped_roles_db.py, tests/integration/journey/test_demo_workspace.py |
| B1-02 | Bounded step retry | FIXED | 7019769 | tests/unit/worker/test_deterministic_faults.py |
| B1-03 | Idempotent explanation | FIXED | 7019769 | tests/unit/context/test_shadow_explain_gateway.py |
| B1-04 | Per-read TOOL_CALLS | FIXED | 7019769 | tests/unit/worker/test_deterministic_faults.py |
| B1-06 | Derived classification floor | FIXED | 7019769, 3406d21 | tests/unit/worker/test_shadow_privacy.py |
| B1-07 | Skipped explanation on failure | FIXED | 7019769 | tests/integration/journey/test_deterministic_shadow_journey.py |
| B1-08 | FILE limit probe | FIXED | 7019769 | tests/unit/worker/test_validation_file_limit.py |

Docs: SECURITY.md exact_fields clause and ADR-29 amendment (493d18a).

## Merge notes

- Conflict in `backend/src/relayforge/entrypoints/provisioning.py`: kept the rf_api `PgDemoSteps` (B2-07) and passed the candidate's `release_profile` and `gemini_advisory` arguments to it.
- `RELAYFORGE_ENV` coverage: `scripts/demo/up.sh` (demo) and `scripts/ci/provision_ci_identity.py` (ci) set it, and `examples/compose.demo.yml` sets `demo`. No other path runs provisioning.
- The CI provisioning wrapper in `scripts/ci/provision_ci_identity.py` now also exports `RELAYFORGE_API_DSN` from the `pg_api` secret, which the demo-workspace path needs after B2-07.
