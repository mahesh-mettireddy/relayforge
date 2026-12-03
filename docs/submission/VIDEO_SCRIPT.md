# Demo video narration script

Target length 2:50; the official rules ask for less than three minutes. The script is a plan. Record a segment only
when its condition holds on the recorded install, and replace or drop it otherwise. Never show a gated feature as
working, never show `.demo/demo-users.txt` or any password, use no third-party music or trademarks, and cut idle
waits without changing what the screen reports.

| Time | Screen | Narration | Record only if |
|---|---|---|---|
| 0:00-0:15 | A ledger table, a folder of settlement CSV files, a ticket list. Title: "Keep your systems. Add intelligence. Retain control." | "Finance teams reconcile settlements across systems that were never built for AI. RelayForge adds AI to those systems without replacing them, and without giving up control of a single write." | always |
| 0:15-0:35 | Terminal: `scripts/demo/up.sh` (edited down), the final lines with the URL and the user list. Browser: Dex sign-in, then Overview. | "One command starts the platform and synthetic copies of the legacy systems on a single Docker host. Secrets are generated per install, and the only open port is the web entry point on localhost." | always |
| 0:35-1:00 | Forge Registry: register the ledger connector with its read-only credential, run validation, show the result and capabilities. | "We connect the existing ledger through a read-only role that can see one approved view. RelayForge validates the connection before any workflow may use it." | the connector steps of [DEMO_WALKTHROUGH.md](DEMO_WALKTHROUGH.md) step 2 work |
| 1:00-1:30 | Workflow Studio: the published contract. Start a shadow run. Mission Control: the live timeline. Context Inspector: provenance and token counts. | "A new workflow runs in shadow mode first. It reads the same records as today's process and writes nothing. Every step is durable, and we can see exactly what reached the model and why." | a model key is configured and the shadow run completes |
| 1:30-1:50 | Evaluation Lab: a completed evaluation against its thresholds. Governance Center: the activation bound to it; then a policy change turns it stale. | "Only evidence turns a workflow on. The activation is bound to the exact contract revision and its evaluation. Change the policy and the activation goes stale on its own." | an evaluation and an activation exist |
| 1:50-2:15 | Approval Inbox: the exact action, destination and evidence; the reviewer approves. Run page: attempt, receipt, verification. | "A write needs a second person, who approves this exact action and nothing else. RelayForge re-checks every authority at the moment of sending, sends once, and verifies the result in the ticket system." | the write gate is open for the demo deployment. Otherwise replace with the next row |
| 1:50-2:15 (alternative) | Terminal: `uv run pytest ../tests/chaos -q -s` output, the SIGKILL recovery line and the pass summary. | "Writes are gated in this release. The safety guarantees are tested against the real ticket service: we kill the worker at every boundary and check that no ticket is ever created twice." | always (it is a real test run; say that it is a test) |
| 2:15-2:35 | Terminal: `scripts/demo/down.sh`, then `scripts/demo/up.sh`; the browser shows the same workspace and history. | "Stop it, start it again: the same install comes back with its data, and an interrupted run continues from its last durable step." | always for down and up; mention run resumption only if a run was active |
| 2:35-2:50 | Editor: `.kiro/specs/` (three tiers), `.kiro/steering/`, `.kiro/hooks/relayforge-quality-gates.json`. | "We built it with Kiro: one handoff became specs per release tier, steering that keeps every agent inside the architecture and security rules, and hooks that run the relevant tests on every save." | always |

Before publishing: watch the cut end to end, confirm every number on screen came from the recorded install, and
check the length is under three minutes.
