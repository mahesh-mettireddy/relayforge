# Competition-specific material

Kept apart from the product documentation on purpose (`docs/PRD.md` section 11: the product, its README and architecture carry no competition branding). Nothing in `docs/` outside this folder depends on this file.

Sources: `docs/handoff/RelayForge_Kiro_Handoff.md` section H§18 and the PRD separation table.

## Rules to apply

- Judge credentials go only in the private submission form. Never in the repository, logs or screenshots.
- Re-read the official rules immediately before submission. Eligibility and prizes are not claimed in advance.
- A live URL is expected. If none can be provided, report the blocker and do not present a fake URL ([DEPLOYMENT_OPTIONS.md](../DEPLOYMENT_OPTIONS.md) conclusion).
- Kiro specs, hooks and steering shown must be the actual ones. No artificial usage claims.

## Demo script skeleton (source: H§18, suggested only)

| Segment | Content | Ready? |
|---|---|---|
| Opening | Live Mission Control and the business problem | Not ready: no API or UI backend ([DEMO_CHECKLIST.md](../DEMO_CHECKLIST.md)) |
| Connector validation | Versioned contract | Not ready |
| Shadow | Deterministic evidence and PII protection | Not ready (privacy filter exists as a library) |
| Activation | Evidence-bound activation and exact approval | Not ready end to end |
| Execute and verify | Receipt, restart or stale approval | Not ready |
| Inspection | Trace and context inspector | Not ready |
| Kiro evidence | Specs, hooks, steering | Actual files in `.kiro/` only |

Edit out idle waits, use no hardcoded metrics and no false timings. Verify the public URL from another browser and account before submission.
