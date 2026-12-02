### 1. Problem

Enterprises run business workflows on SQL and stored procedures, batch files, REST APIs and ticketing systems. These have different data formats, privacy obligations and operational controls. A language model cannot be trusted to operate them directly. Adoption needs repeatable onboarding, measurable outcomes and predictable failure behaviour (H§1 Problem).

### 2. Pitch

Integrate. Validate. Execute. Prove. RelayForge lets an enterprise introduce governed AI into existing legacy and modern workflows without replacing the core systems (H§1 Pitch). A customer:

1. registers scoped capabilities (connectors),
2. describes a business contract (a versioned workflow definition with assertions),
3. runs bounded AI workflows,
4. compares outcomes with independent assertions and a baseline workflow,
5. activates specific actions only with current, validated evidence.

The platform provides human supervision, durable execution, verifiable receipts, privacy controls, context efficiency and operational visibility.

RelayForge is open source, browser-first, API-first and self-hostable (H§0).

### 7. Primary demonstration scenario

Independent financial settlement reconciliation (H§1 Primary demonstration). "Real" means a real component or integration running in the deployed stack. "Synthetic" means generated example data that is labelled as synthetic.

| Step | Tier | What happens | Real | Synthetic |
|---|---|---|---|---|
| 1 | L1 | Integration engineer registers a file connector, a PostgreSQL SQL connector and a REST ticket connector (secret references only), then validates each. Nothing is enabled. | Connector registration, validation tests, health, UI-M04. | Example database and ticket service content. |
| 2 | L1 | Workflow owner drafts and publishes a contract revision with business invariants, budgets and approval policy. | Schema validation, immutable revision, UI-M03. | Contract content is an example. |
| 3 | L1 | Shadow run. The baseline is the customer's existing process. In the example it is a script under `examples/financial-reconciliation/baseline/` whose output file RelayForge reads through the file adapter. RelayForge never runs the baseline script. The baseline output and the AI-assisted candidate use the same immutable input snapshot. The settlement file is read by the file adapter and an approved SQL query reads operational records. The built-in deterministic capability `compute.match_records` (keyed join, exact decimal comparison with a declared tolerance and currency check, and unmatched, missing and duplicate counts) produces the candidate result. The model does no arithmetic. Pi explains the verified results and proposes the next approved capability. Results are compared with expected outcomes authored independently under `evals/` (D-A13). | File and SQL reads, `compute.match_records` decimal arithmetic, Pi call, comparison, zero writes. | Settlement records, customer identifiers and the baseline output file (labelled synthetic). Optional public SEC fails-to-deliver files are aggregate securities data, not customer transaction ground truth. |
| 4 | L1 | Blocked unauthorized access is shown: an out-of-scope capability or cross-tenant request is denied. | Policy denial, audit event. | The attempted request is scripted. |
| 5 | L2 | Activator publishes a scoped, expiring activation for the ticket-creation capability based on current evidence. | Activation manifest, expiry. | Evidence derived from synthetic data. |
| 6 | L2 | Live run: the reviewer sees the exact sanitized exception-ticket payload and approves. The run pauses and resumes. | Approval binding, durable wait. | Reviewer, operator and admin accounts are separate demo accounts in the Dex identity provider. An admin script creates them from an env-provided config file outside the code, with no default passwords in the repository (H§9, D-A08). |
| 7 | L2 | Executor creates a ticket through a real API against an authorized isolated ticket service, then verifies the receipt through a separately approved read capability with its own read-only credential (D-A21). | Real REST call, receipt verification. | The ticket service is a separate example service, never in production images. |
| 8 | L2 | Worker restart during the run. The run resumes. | Real process termination and Temporal resume. | None. |
| 9 | L2 | An updated source value (for example amount revision 7 to 8) invalidates the pending approval. A fresh review is required. | CAS, invalidation. | Values are synthetic. |
| 10 | L2 | A connector contract change invalidates the activation. The next dispatch is blocked. | Manifest hash change, block. | Change is scripted. |
| 11 | L1 | Browser disconnect and reconnect. The UI resynchronizes from snapshot and events. | SSE replay or resnapshot. | None. |
| 12 | L1 | Evaluation report is shown with measured numbers, sample count and caveats. | Evaluation Lab, UI-M10. | Dataset is synthetic or public and labelled. |

Example data is not a core runtime dependency. Actual employer or client systems are never used (H§1).


_Source: docs/PRD.md._
