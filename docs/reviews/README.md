# Elephant-Goldfish review record

Protocol source: google/elephant-goldfish-model@d306fb1 (Apache-2.0), vendored under
`.kiro/egm/upstream/`. The Lead Orchestrator session is the Elephant. Each Goldfish is a
separate sub-agent session started with a fresh context window. It receives only the
target documents, the handoff baseline, its persona file and its document standard.
It does not receive this conversation, other reviewers' reports or earlier rounds'
conclusions.

## Rounds

| Round | Focus | Reviewers | Then |
|---|---|---|---|
| A | Architecture, SOLID, component ownership, dependencies, technology compatibility, feasibility | 3 Goldfish | Elephant resolution, corrections, 3 fresh verification reviews |
| B | Agent harness, context engineering, state, concurrency, tool steering, privacy, guardrails, authorization, idempotency, recovery | 3 Goldfish | same |
| C | Frontend, accessibility, API consistency, evaluations, reliability, deployment, testing, requirement coverage | 3 Goldfish | same |

## Finding format (required)

`ID | Severity (Blocker/Major/Nit) | Document + section + lines | Failure scenario |
Technical evidence | Proposed correction | Acceptance test`

Blocker means a critical architecture or security defect. No Blocker may remain open at
the documentation gate.

## Resolution classes (from egm-resolve)

`PROPOSE FIX` (accepted and applied), `CONTEST` (Elephant disagrees, with evidence),
`ESCALATE` (needs owner decision), `DECLINE` (out of scope or already covered, with
pointer).

## Deviation from upstream

Upstream Goldfish personas are read-only and report to the orchestrator. In this harness
each reviewer is also allowed to write exactly one file: its own report under
`docs/reviews/round-<X>/`. It may not edit any other file. This avoids the Elephant
retyping reports and does not give the reviewer any other write access.
