# Submission checklist

Requirements from the official Kiroween 2026 rules at <https://kiroween.devpost.com/rules>, read on 3 December 2026,
and from [the handoff, section 18](../handoff/RelayForge_Kiro_Handoff.md). Re-read the official rules immediately
before submitting; they decide, not this file. Nothing below has been submitted. Items marked "Owner" need an
action by the entrant that no agent may take.

Dates in the official rules: submission period 30 October 2026, 9:00 am Pacific Time, to 4 December 2026,
2:00 pm Pacific Time. Late submissions are not accepted.

| # | Requirement (official rules) | State | Evidence or action |
|---|---|---|---|
| 1 | Project built using Kiro, newly created during the submission period; pre-existing work disclosed | Evidence in repo | `.kiro/`, [KIRO_USAGE.md](KIRO_USAGE.md); first commit dated 2 December 2026. Owner: confirm nothing pre-existing beyond the vendored, licensed protocol in `.kiro/egm/upstream/` (Apache-2.0) and standard dependencies. |
| 2 | URL to the functional application; judge login and instructions in the submission form | Open, Owner | Native ARM64 CI verified the private L1 demo. The OCI host and public HTTPS URL remain unverified. Follow the [OCI operations guide](../runbooks/OCI_MOBILE_OPERATIONS.md) and open public ingress only after the security gate passes. Judge credentials go only into the private form. |
| 3 | Text description of features and functionality | Drafted | [PROJECT_DESCRIPTION.md](PROJECT_DESCRIPTION.md) |
| 3a | Judge testing instructions and owner actions | Drafted | [JUDGE_TESTING.md](JUDGE_TESTING.md), [OWNER_ACTIONS.md](OWNER_ACTIONS.md) |
| 4 | Demonstration video under three minutes, public on YouTube, showing the project running, no unlicensed music or trademarks | Not recorded | [VIDEO_SCRIPT.md](VIDEO_SCRIPT.md). Owner: record, upload, add the link. |
| 5 | Public GitHub repository with all source, assets and instructions needed to run it | Candidate public | Provide the exact public candidate commit as the source link if the organizers accept a commit permalink. Promotion still requires G2. |
| 6 | Open source licence file, detectable in the repository's About section | File present, detection open | The candidate contains Apache License 2.0. GitHub's repository license endpoint returned 404 on 4 December 2026 and the API reports license none, because the default branch `chore/ci-strategy` has no `LICENSE` (it exists on the candidate). Recommended: merge a LICENSE-only pull request into the default branch ([OWNER_ACTIONS.md](OWNER_ACTIONS.md) item 7), which does not touch G2 or G3. Ask the organizers whether the exact candidate license permalink qualifies. If About detection is mandatory, this item remains open until an authorized default-branch change. |
| 7 | `/.kiro` directory at the repository root, not gitignored | Done | `.kiro/specs`, `.kiro/steering`, `.kiro/hooks`; `.gitignore` has no `.kiro` entry. |
| 8 | Category and bonus category identified | Owner | The handoff names the Frankenstein category. Owner: choose on the form. |
| 9 | Write-up of how Kiro was used | Drafted | [KIRO_USAGE.md](KIRO_USAGE.md) |
| 10 | Project installs and runs consistently, and functions as shown in the video and description | Partly | Verified pieces and gaps: [KNOWN_LIMITATIONS.md](KNOWN_LIMITATIONS.md). The `demo-up` CI job is the clean-checkout check. Show only what works. |
| 11 | Third-party SDKs, APIs and data used under their terms | Evidence in repo | [THIRD_PARTY_NOTICES.md](../../THIRD_PARTY_NOTICES.md) (two UNKNOWN licence fields to review); all example data synthetic. |
| 12 | Bonus prizes (blog, social post, Kiro Crew app) have their own conditions | Not pursued | No post or blog exists. Do not claim a bonus without its artifact. |

Repository hygiene before submitting:

- `gitleaks git .` clean on the default branch; no credential in `.kiro`, logs or screenshots.
- `scripts/demo/reset.sh --yes` then `scripts/demo/up.sh` on a clean clone, and `scripts/demo/check.sh` passes.
- The README carries no competition branding (PRD section 11); competition material stays in `docs/submission/`
  and `docs/operations/competition/`.
