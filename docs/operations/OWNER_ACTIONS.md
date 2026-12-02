# Owner actions

Items that need the repository owner or an authorized person. Nothing here can be done by the agents from the sandbox.

| # | Action | Why it is blocked for agents | Status |
|---|--------|------------------------------|--------|
| 1 | Set `RELAYFORGE_MODEL_API_KEY` in the target environment (GitHub Actions secret or deployment secret store, never in the repository). | The gateway used by the agents cannot create secrets or variables. Without the key, model-backed paths run only against stubs. | OPEN |
| 2 | Choose the licence. Suggestion: Apache-2.0 (patent grant, permissive, common for infrastructure). Add `LICENSE`, set the package metadata, and update the third-party notice. | A licence is a legal decision. The agents were told not to change the licence. | OPEN, decision needed |
| 3 | Credential rotation: none required on the evidence in `docs/evidence/operational-readiness/gitguardian_investigation.md` (no real exposure found). Rotate immediately if GitGuardian shows a hit that does not match that table. | Needs the GitGuardian alert details and access to the real systems. | CONDITIONAL |
| 4 | Hosting: choose and provision the target (see `docs/operations/DEPLOYMENT_OPTIONS.md`). No container runtime is available in the agent sandbox, so compose, image builds and scans are verified only in GitHub Actions. | Needs an account, budget and a decision. | OPEN, blocker for deployment |
| 5 | Run the Engineering Governance Model (EGM) review. It has not been performed. | Needs the designated human reviewers. | NOT PERFORMED |
| 6 | Resolve the GitGuardian incidents for e8db449 and 42e4c53 as false positives with a link to the investigation. | Needs access to the GitGuardian dashboard. | OPEN |
| 7 | Backend owner: add the rf_backup revision from `docs/operations/BACKUP_ROLE_PROPOSAL.md` and create the role in the bootstrap. Audit finding A2 stays OPEN until then. | `backend/migrations` belongs to the Principal Crew. | OPEN |
