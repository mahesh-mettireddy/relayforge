# Review ledger

States: `DONE` (independent fresh-context review ran and findings are recorded), `PENDING_INDEPENDENT_REVIEW` (author-side correction applied, no independent reviewer has looked at it), `NOT_STARTED`.

The Kiro session that produced these documents has no independent subagent capability. A later session also lacked it (verified by inspecting the available tools). No review below is marked DONE unless a file in `docs/reviews/` records it. Author-side corrections never change a state to DONE.

| Item | Scope | State | Record |
|---|---|---|---|
| Round A review | A1 architecture, A2 contracts, A3 feasibility | DONE | `round-A/A1-*.md`, `A2-*.md`, `A3-*.md` |
| Round A resolution | Elephant decisions D-A01..D-A23 | DONE | `round-A/RESOLUTION.md` |
| CA-1, CA-2, CA-4 corrections | PRD, FRD, UI_UX_SPEC, SRD, TRD, HLD, DEPLOYMENT, ADR, AGENT_HARNESS, EVALUATION_SPEC, SECURITY | Applied. Verification review PENDING_INDEPENDENT_REVIEW | `round-A/CORRECTIONS-CA-*.md` |
| CA-3 corrections | LLD, DATA_MODEL, API_CONTRACTS, CONTEXT_ENGINE (field name) | Applied by the author. Verification review PENDING_INDEPENDENT_REVIEW | git history of this branch |
| A2-01 Blocker (relay cross-tenant read) | DATA-RLS-04, OBX-13, grants | Text corrected. Executable closure needs `spk-03-rls` green on the commit. See STATUS.md | `docs/evidence/status_overrides.csv` |
| Round A verification (3 fresh reviewers) | All corrected documents | NOT_STARTED. Needs an independent reviewer | none |
| Round B | Whole set | NOT_STARTED. Needs an independent reviewer | none |
| Round C | Whole set | NOT_STARTED. Needs an independent reviewer | none |
| Security-sensitive module reviews | auth, RLS, policy, approvals, executor, privacy, adapters | NOT_STARTED. Gates TASK-42 | none |

How to run a pending review: start a fresh Kiro session with the `egm-review` skill on the listed documents and save its findings under `docs/reviews/round-X/`. Review only sections changed since the last DONE review.

No official Elephant-Goldfish round beyond Round A has run. Rounds B and C stay NOT_STARTED until fresh reviewer sessions run and write their findings under `docs/reviews/`.
