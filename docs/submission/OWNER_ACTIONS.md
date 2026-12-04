# Owner action checklist for the submission

These actions need the repository owner or an authorized person. Agents cannot take them. Detailed table with
history: [../operations/OWNER_ACTIONS.md](../operations/OWNER_ACTIONS.md). State on 4 December 2026. Final candidate
SHA: see the latest comment on PR #46. `75b5f9e` was the last fully CI-verified commit when this list was written.

| # | Action | State | How |
|---|---|---|---|
| 1 | Approve and run the bounded Gemini probe | Not done. Live inference has not been executed | [GEMINI_PROBE.md](../operations/GEMINI_PROBE.md): dispatch `gemini-probe.yml` with the tip SHA, then approve `model-eval` in the run |
| 2 | Record an independent dataset reviewer (EVAL-04) | Open | Without it activation is refused with `NO_INDEPENDENT_REVIEWER`. The reviewer must not be the dataset author |
| 3 | Decide item 11a: may the `demo` profile hold scoped publisher, evaluator and activator identities | **OPEN**, no approval recorded | [demo-provisioning-decisions.md](../governance/demo-provisioning-decisions.md). Until decided, treat those identities as unapproved |
| 4 | Resolve the GitGuardian incidents for `e8db449` and `42e4c53` as false positives | Open. The check is neutral | Dashboard action, linking `docs/evidence/operational-readiness/gitguardian_investigation.md`. Rotate if the dashboard shows a hit the investigation missed |
| 5 | Temporal dependency CVE-2026-18140: accept a dated exception or wait for upstream | Open. No fixed release exists (recheck 4 December 2026) | [IMAGE_VULNERABILITY_REMEDIATION.md](../operations/IMAGE_VULNERABILITY_REMEDIATION.md). `ci-supply-chain` fails until then. Do not edit the scan threshold to hide it |
| 6 | Independent reviews of TASK-04, TASK-42 and TASK-56 (gate G2) | Not performed | Fresh-context reviewers with the `egm-review` skills, results in `docs/reviews/`. Nothing may be promoted to `main` before G2 |
| 7 | Licence discoverability | Open. Recommended, not done | GitHub shows no licence because the default branch `chore/ci-strategy` has no `LICENSE`. Open a pull request that adds only the Apache-2.0 `LICENSE` file to the default branch and merge it. Do not merge the candidate to bypass G2 or G3 |
| 8 | Confirm with the organizers that a repository whose default branch differs from the submitted branch is acceptable, and which commit to submit | Open | Rules: <https://kiroween.devpost.com/rules>. The submission needs a public repository, a licence detectable in About, and `/.kiro` |
| 9 | Record the video (under 3 minutes) and upload it | Not recorded | [VIDEO_SCRIPT.md](VIDEO_SCRIPT.md) |
| 10 | Provide a hosted URL and judge login in the private form, or state that judges run it locally | Open | [JUDGE_TESTING.md](JUDGE_TESTING.md). No hosted URL exists. The OCI route is [OCI_MOBILE_OPERATIONS.md](../runbooks/OCI_MOBILE_OPERATIONS.md) |
| 11 | Choose the category and confirm that nothing pre-existing is undisclosed | Open | [SUBMISSION_CHECKLIST.md](SUBMISSION_CHECKLIST.md) rows 1 and 8 |
| 12 | Review the two UNKNOWN licence fields (colorama, tzdata) | Open | `THIRD_PARTY_NOTICES.md` |

## Recommended repository configuration (does not bypass G2 or G3)

- Keep `integration/relayforge-candidate` as the submitted branch until G2 is met. Do not create `main` from it
  before then.
- Add the `LICENSE`-only change to the default branch (item 7). The licence endpoint then reports Apache-2.0.
- Keep `model-eval` restricted to `integration/relayforge-candidate` with a required reviewer. Consider a second
  reviewer: `prevent_self_review` is currently false, so the owner can approve their own dispatch.
- Add `.github/CODEOWNERS` coverage and branch protection for the workflows, `scripts/ci/` and the release policy
  (operations item 8) once a second maintainer exists.

## Claims the submission must not make

No live inference, no activation, no governed write execution and no production readiness, until the evidence above
exists. `tests/ci/test_submission_claims.py` guards the main phrases.
