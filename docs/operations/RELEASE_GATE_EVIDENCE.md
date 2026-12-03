# Release gate evidence (FEAT-002)

Status: implemented and unit tested offline. Not yet exercised on GitHub Actions. Integrated verification is PENDING until
a real run of `ci-integration` and `ci-release` on the merged commit is recorded. This change does not approve promotion
to `main`.

## Root cause of the silent integration skip

`scripts/ci/detect.sh` set `has_integration` only when the compose stack suite directory existed. `tests/integration/stack`
does not exist, so the `integration` job in `ci-integration.yml` was skipped. A skipped job is not a failed job, so the
workflow run was green while the compose stack never ran.

## Fix

| Concern | Change |
|---|---|
| Dev optimisation versus mandatory verification | `detect.sh` still reports `has_*` for jobs that may skip during development. Setting `RF_REQUIRE="has_compose has_integration"` makes it exit 1 when any named output is not true, or is unknown. |
| Mandatory gate job | `ci-integration/integration-gate` has no `if:`. It runs `detect.sh` with `RF_REQUIRE` and then `pytest tests/integration/stack --collect-only`, which exits 4 for a missing path and 5 for zero collected tests. Until the stack suite is added this job is red, which is the intended signal. |
| Jobs outside policy | Re-validated on the merged tree: eight jobs were missing (`ci-integration/{compose-config,examples,retention,context-engine,connector-validation}`, `ci-reliability/{outbox-relay,run-workflow}`, `ci-browser/shell`). All are now mandatory and non-deferrable, plus the new `ci-fast/operations` and `ci-integration/integration-gate`. Helper jobs are listed in `non_gate_jobs` with a reason. `tests/ci/test_workflow_policy.py` fails when a job is in neither list. |
| Patch application | The workflow hunks of `ci-integration.patch` were applied (`ci-fast/operations` job, `ci-release` suite proof step). The policy hunk was replaced by the extended policy. The `operations` evidence index now also records `head_sha`, `merge_sha`, `run_id`, `run_attempt`, `workflow_ref`. |
| `ci-fast` | `backend` now also runs `pytest ../tests/ci`. `tests/operations` was already run there (FEAT-001), and the docs job runs `unittest discover tests/ci`. |

## What the gate now requires (`scripts/ci/release_gate.py`, `verify_release_gate.py`)

For the candidate head SHA, each workflow in the policy must have a run that:

1. comes from `.github/workflows/<workflow>.yml` at a ref matching `trusted_refs` in the policy,
2. has `head_sha` equal to the candidate and `status` completed,
3. is the latest attempt of that run (the runs API returns the latest attempt and jobs are read with `filter=latest`; the verifier does not compare two values from the same API, which could not fail), and
4. has `success` for every stage job. Skipped, missing, neutral, cancelled and unknown conclusions fail.

Stages with a `junit` entry also need the named artifact from that same run, containing at least `min_tests` executed
tests whose classname starts with `classname_prefix`. A skipped test fails unless `allow_skips` maps its id to a
non-empty justification. DOCTYPE and ENTITY declarations are rejected. `ci-fast/operations` additionally needs
`evidence.json` whose `head_sha` equals the candidate and whose `run_attempt` equals the run attempt.

The release bundle (`docs/evidence/release_bundle.json`, or `RELEASE_BUNDLE`) must carry the same `head_sha`, sha256
image digests, an SBOM sha256, a vulnerability result with scanner name and zero critical and high findings, and a review
status `approved` for the same head SHA. No workflow produces this bundle yet, so `ci-release` fails until the supply
chain owner adds the producer. That is deliberate.

### Merge ref versus head SHA

`pull_request` runs check out `refs/pull/N/merge`, and `github.sha` is a synthetic merge commit. The Actions API lists
those runs under the PR head SHA. Evidence producers record `head_sha` (`github.event.pull_request.head.sha`, else
`github.sha`) and may record `merge_sha` for information. The gate binds to `head_sha` only. Evidence for the merge SHA,
or for any other SHA, fails. `ci-release` runs on tags and manual dispatch, where `github.sha` is the commit itself.

### Known limits

- For push runs the API reports a bare workflow path, so the ref is rebuilt from `head_branch`.
- JUnit from workflows other than `ci-fast/operations` is bound by provenance (artifact of the verified run) and not by a
  producer-written index. Extend the producer steps the same way if self-declared binding is wanted.
- The policy is read from the commit under test. Protect `docs/evidence/release_policy.json` and `scripts/ci/**` with
  CODEOWNERS (still open, from `CI_INTEGRATION_PATCH.md`).
- Action pins were not changed. SHA pins for node24-compatible releases could not be verified without network access,
  so the node20 deprecation fix is deferred and listed here: `actions/checkout`, `actions/setup-python`,
  `actions/setup-node`, `actions/upload-artifact`, `astral-sh/setup-uv`.

## Verification

- `python scripts/ci/verify_release_gate.py --self-test` (offline) and `--help`.
- `cd backend && uv run pytest ../tests/ci -q` and `../tests/operations`, run separately.
- `RF_REQUIRE="has_compose has_integration" bash scripts/ci/detect.sh` exits 1 on this tree.
- Negative cases covered in `tests/ci/test_release_evidence.py`: missing job, skipped job, zero tests, absent artifact,
  wrong commit, stale evidence-index attempt, excluded suite, failed or inconclusive result, malformed or inconsistent evidence (bad SHA, hash mismatch, DOCTYPE, UTF-16), untrusted workflow identity or ref.

## Review response changes (task-ops-wave2)

- `trusted_refs` is now `refs/heads/main` and `refs/tags/v*`. Feature branches and `refs/pull/*/merge` no longer count, so a candidate must have been built on main (or a release tag).
- `ci-release` passes the run ids that `verify_release_gate.py` validated to the suite-proof step (`RELEASE_GATE_RUN_IDS_OUT`). It no longer looks up "the latest successful ci-fast run".
- The sha256 in `evidence.json` proves internal consistency only. It is written by the same job into the same artifact, so it does not prove the evidence was not tampered with. Signing or attesting the artifact is an owner action.
- The release bundle is a committed file. It proves nothing until a gate-verified workflow produces it. Until then the gate fails at the bundle check, which is the safe default.
- `min_tests` is 200 for `ci-fast/operations` (227 tests collected today). The other suites keep 1 because their real counts were not measured here, so one passing test still satisfies them (OWNER_ACTIONS.md).
- The gate reads policy and scripts from the commit under test. It guards against accidents, not against a change that edits the gate. CODEOWNERS and a protected ref are owner actions.

## Verifier hardening (task-final-sre-wave5)

### Artifact download and archive limits

`verify_release_gate.py` downloads `archive_download_url` without auto-redirect and follows redirects by hand
(`fetch_archive`). Every hop must be https. The `Authorization` header is sent only to the original host and port, so a
redirect to the blob storage host carries no token. The body is capped at 50 MiB by `Content-Length` and again while
streaming. `read_zip_safely` validates all entries before reading and then reads each member with a bounded read:

| Limit | Value |
|---|---|
| Entries | 50 |
| Per entry decompressed | 20 MiB |
| Total decompressed | 100 MiB |
| Compression ratio per entry | 100 |
| Rejected names | absolute, `..` segment, backslash, drive letter, duplicate |
| Rejected entry types | symlink |

A violation becomes a gate finding for that stage. A network error or timeout while downloading (`OSError`, including `URLError`) is reported the same way. `ci-release` does not run a second `gh run download`: the verifier writes the operations evidence to `RELEASE_GATE_EVIDENCE_OUT` through the same bounded reader.

### Binding to the latest attempt and run

An artifact is accepted only when its name matches exactly, it is not expired, `workflow_run.id` equals the verified run,
and `created_at` is not before the run's `run_started_at` (the start of the latest attempt). Artifacts of older attempts
or older runs are rejected with a finding. The run must have `head_sha` equal to the candidate, a trusted workflow path
and ref, and status completed. Job names are matched exactly.

A partial re-run ("re-run failed jobs") cannot satisfy the gate: artifacts of jobs that did not re-run were created before the
new `run_started_at` and are rejected as older attempts. This fails closed. Re-run all jobs instead.

### Named test identities

`docs/operations/mandatory_suites.json` may list `required_identities` (`classname::name`) per suite. The verifier copies
them, and the manifest `min_tests` (the larger value wins), onto the policy stage that reads the same JUnit file. A missing,
skipped or failed identity is a finding, as are zero executed tests, fewer than `min_tests`, a manifest suite that no
stage reads, and malformed evidence (invalid XML, wrong root, DOCTYPE, UTF-16, invalid index JSON), which is now reported
as malformed instead of as a test count shortfall.

### Gate modes (`RELEASE_GATE_MODE`)

| Mode | Trusted refs | Release bundle | Meaning |
|---|---|---|---|
| `dev-integration` | `refs/heads/*`, `refs/pull/*/merge` | not required | Check a branch or PR candidate while developing. |
| `promotion` | same as above | not required | Prove a candidate before it merges to main. |
| `release` (default) | policy `trusted_refs` (main, `v*` tags) | required | Authorizes a release. |

The mandatory stages, their non-deferrability, SHA binding, JUnit, identity and attempt checks are identical in all modes.
A non-release pass prints that it does not authorize a release. Because `promotion` accepts the candidate branch, main
does not need to be green before it can receive its first candidate (no bootstrap deadlock), while `release` still
requires main or a tag. `ci-release` keeps the default.

**Non-release modes are advisory.** Policy, manifest and the verifier are read from the checked-out candidate tree, and a
candidate can lower `min_tests`, drop identities or edit the workflow that produced the JUnit. A `promotion` pass is
feedback for the author, not proof. To make it a merge gate, run it from the base branch's checkout (policy, manifest
and scripts from base) against the candidate SHA, for example from a `pull_request_target` workflow without checking out
the PR head. That is not set up here. An unknown `RELEASE_GATE_MODE` fails the job with a `ValueError`.

## Promotion checklist for the integration candidate

1. Keep PR #46 open while closing release-blocking findings. Finish the authenticated browser, protected live
   evaluation, and full-stack chaos and performance evidence. Resolve the image findings and obtain the independent
   G2 review. Record the exact candidate SHA and run attempts. Scoped reviews of individual fixes do not complete
   Rounds A, B or C.
2. Establish an approved base-side promotion gate, then have the owner verify the candidate in `promotion` mode
   and confirm the route to `main`. PR #46 currently targets `chore/ci-strategy`. Merging it would advance that branch.
3. After an authorized protected promotion, run the mandatory workflows on the resulting `main` SHA. Generate the
   release bundle through a reviewed evidence producer and require G3 in `release` mode on that exact SHA before
   publishing or deploying. The release-bundle producer still needs approval and implementation.
4. Record the last verified image digests and migration revision before deployment. Use the documented compatibility
   check and bounded worker drain for rollback. Use the restore and reconciliation procedure when database state
   requires recovery. See [Deployment runbooks](../DEPLOYMENT.md#12-runbooks).

Supply-chain CI now emits `candidate-evidence.json` in its artifact. It records the actual build SHA (the merge SHA on a pull request), local Docker image configuration IDs, SBOM hashes and measured vulnerability counts. Review status remains pending. A final release needs independently approved evidence and registry manifest digests from an approved publisher. The release workflow still needs a trusted way to retrieve that bundle outside the checkout. CODEOWNERS routes review requests when GitHub can do so. Enforcement and independent approval remain prerequisites.
