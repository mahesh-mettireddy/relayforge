# Owner actions

Items that need the repository owner or an authorized person. Nothing here can be done by the agents from the sandbox.

| # | Action | Why it is blocked for agents | Status |
|---|--------|------------------------------|--------|
| 1 | Approve the provider, model and allowed host for the bounded live probe, then dispatch and approve it. | Environment protection now exists (read 4 December 2026): `model-eval` has a branch policy limited to `integration/relayforge-candidate` and a required reviewer (`prevent_self_review` false). The pinned Gemini adapter is covered by a synthetic protocol test. The probe has **not** been dispatched: live credential validity, provider availability and proxy routing remain unverified. Commands, approval step and expected evidence: [GEMINI_PROBE.md](GEMINI_PROBE.md). Do not use `ci-eval.yml` for this check (its live job has no tests to run). | OPEN, owner dispatch and approval. Live inference NOT executed |
| 2 | Licence original project code under Apache-2.0. | Owner approved. The root licence and README record that decision. Third-party notices and release checks still apply. | APPROVED |
| 3 | Credential rotation: none required on the evidence in `docs/evidence/operational-readiness/gitguardian_investigation.md` (no real exposure found). Rotate immediately if GitGuardian shows a hit that does not match that table. | Needs the GitGuardian alert details and access to the real systems. | CONDITIONAL |
| 4 | Hosting: choose and provision the target (see `docs/operations/DEPLOYMENT_OPTIONS.md`). No container runtime is available in the agent sandbox, so compose, image builds and scans are verified only in GitHub Actions. | Needs an account, budget and a decision. | OPEN, blocker for deployment |
| 5 | Run the Engineering Governance Model (EGM) review. It has not been performed. | Needs the designated human reviewers. | NOT PERFORMED |
| 6 | Resolve the GitGuardian incidents for e8db449 and 42e4c53 as false positives with a link to the investigation. | Needs access to the GitGuardian dashboard. | OPEN |
| 7 | Backend owner: add the rf_backup revision from `docs/operations/BACKUP_ROLE_PROPOSAL.md` and create the role in the bootstrap. Audit finding A2 stays OPEN until then. | `backend/migrations` belongs to the Principal Crew. | OPEN |
| 8 | Add `.github/CODEOWNERS` covering `docs/evidence/release_policy.json`, `scripts/ci/`, `.github/workflows/` and `docs/operations/mandatory_suites.json`. Enable branch protection or a ruleset on `main` and `v*` tags (required review from code owners, no bypass). Optionally load the policy from a protected ref. | Repository settings and CODEOWNERS enforcement need an admin. Review issue 1: the gate reads its own policy from the commit under test. | OPEN |
| 9 | Attest the `operations-evidence` artifact (for example `actions/attest-build-provenance`) and verify the attestation in `ci-release`. Produce `release_bundle.json` from a gate-verified workflow instead of committing it. | Needs workflow design and a decision on the attestation service. Review issues 3 and 4. | OPEN |
| 10 | Set real `min_tests` floors for every `junit` stage in `docs/evidence/release_policy.json` (only `ci-fast/operations` has one, 200) after a green CI run reports the counts. | The counts come from CI runs that could not be executed in the sandbox (no container runtime, partial stack). Review issue 5. | OPEN |
| 11 | Implement the approved synthetic provisioning design below. | The supported provisioning roles cannot publish contracts or activations, and the grant API cannot bootstrap a permission its caller lacks. | APPROVED by owner for the disposable CI stack (`ci` profile). Implemented in the provisioning entry point (merged). The local demo profile (`demo`) mints the same scoped roles as an extension that the owner has not approved, see item 11a. The `dev` profile mints no scoped role (refused in code, B2-06). `ci-integration` and `ci-browser` passed on `75b5f9e` (runs 47407572763, 47407572783). Re-check on the final candidate SHA |
| 11a | Decide whether the approval of item 11 extends to the local synthetic demo profile (`demo`), its issuer and its demo workspace. | The approval text names disposable CI only. `docs/governance/demo-provisioning-decisions.md` records the extension and keeps it OPEN. | OPEN, owner decision. Until recorded, treat `demo` scoped identities as unapproved |
| 12 | Declare evaluation thresholds before a live acceptance run. | EVALUATION_SPEC OI-01 requires an owner-declared PII recall floor. OI-08 requires dataset-specific thresholds, currency tolerances and a context efficiency baseline. The zero-leakage gate still applies. | BLOCKED on approved thresholds |
| 13 | Merge a LICENSE-only pull request into the default branch `chore/ci-strategy` so GitHub detects Apache-2.0. | Changes the default branch. Recommended, not done. It does not bypass G2 or G3. | OPEN, recommended |
| 14 | Accept a dated exception for CVE-2026-18140 (`aws-smithy-json` 0.62.3 in temporalio 1.37.0) or wait for an upstream release. | No fixed release exists (rechecked 4 December 2026). The scan threshold is unchanged and `ci-supply-chain` fails. | OPEN, owner decision |
| 15 | Independent reviews of TASK-04, TASK-42 and TASK-56 (gate G2), and an independent dataset reviewer (EVAL-04). | Needs people who did not write the code or dataset. | NOT PERFORMED |

Submission-facing checklist: [../submission/OWNER_ACTIONS.md](../submission/OWNER_ACTIONS.md).

## Proposed synthetic provisioning design

Keep the existing guarded CI profile, synthetic issuer, and disposable stack. Use distinct principals for connector and draft creation, contract publication, evaluation, and activation approval. Define the minimum permissions and resource scope for each principal before extending the guarded provisioning command. Ordinary operator and reviewer grants stay as defined today. Use the authenticated connector, contract, run and activation APIs so membership, RLS, audit, revision and evidence checks execute. Revoke the disposable credentials and remove the stack at the end of the job.

Successful SQL validation also needs an approved writer to bind a READ capability to the newly registered revision before validation starts. Shadow admission needs a published revision and shadow execution still needs the worker's spec, policy, grant and READ executor bindings. Activation requires a distinct authorized approver, current dependency versions and qualifying evaluation evidence. Governed dispatch remains behind ADR-22 and TASK-41.


### Minimum authority to approve

- The publisher may publish only a reviewed synthetic draft in the disposable workspace through API-026. The draft author retains its existing integration role.
- The capability writer needs a supported application command that binds a READ descriptor to the exact registered connector revision. Scope the command to the disposable workspace, its fixture destination and a read credential reference. The registry currently has no supported writer for this operation.
- Keep the approval reviewer separate from the requester. A distinct activator may publish only after independently produced qualifying evidence and current dependency validation. No principal acquires a production write capability from the fixture lifecycle.
- Approve the scope and bootstrap authority for these principals before extending provisioning. Use short-lived identities and remove the disposable stack after execution. Keep ADR-22 and TASK-41 as-is.

| CI identity | Permission and resource boundary | Required denial test |
|---|---|---|
| Connector and draft author | Reuse `integration_engineer` in the disposable workspace. Existing `connector:write`, `connector:validate`, and `contract:write` support authoring. | Reject publication, approval decisions, and access to another workspace. |
| Publisher | Proposed `contract:publish` for one disposable contract. API-026 still requires the reviewed draft hash and revision precondition. | Reject another contract, stale draft and hash mismatch. |
| Capability writer | Proposed dedicated READ registration command for the exact connector revision. Accept the approved synthetic SQL destination and read credential reference only. No existing permission authorizes this command. | Reject a WRITE descriptor, revision mismatch, and any external destination. |
| Evaluator | Proposed `eval:read`, `eval:write`, and `eval:run` in the disposable workspace. Store only versioned synthetic datasets and real results. | Reject foreign datasets and activation publication by the evaluator. |
| Approval reviewer | Reuse `reviewer` with `approval:decide` in the disposable workspace. | Reject self-approval, stale or expired approvals, and run creation. |
| Activator | Proposed `activation:read` and `activation:publish` for the approved disposable revision and evidence. | Reject evidence authored by the activator, stale dependencies, and incomplete evidence. |

Owner decision: approved a guarded CI bootstrap for runner-created resources, a dedicated READ registration command, scoped publisher, evaluator and activator principals, and a separate approval reviewer. Bootstrap must verify the CI profile, synthetic issuer and disposable workspace before any grant. The bootstrap grant authority is never issued to a browser principal. The approval applies only to disposable CI. Production WRITE authority and ordinary role expansion remain outside the approved scope.
