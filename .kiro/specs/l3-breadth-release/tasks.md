# Tasks: L3 Breadth and release

Generated from `docs/TASKS.md` by `scripts/ci/sync_kiro_specs.py`. Do not edit by hand.
A box is checked only for a VERIFIED task (the status text starts with VERIFIED).
Heavy verification runs in GitHub Actions (ADR-23). Do not run the Docker stack locally.

- [ ] TASK-43 Remaining menu slices (Workflow Studio, Governance, Evaluation Lab, Operations, Settings, Agent Profiles, Documentation). Context Inspector is TASK-57 in L1
  - Depends: TASK-29, TASK-37. Exit: `ci-browser`. Status: NOT_STARTED
- [ ] TASK-44 MCP read-only capability in the demo profile
  - Depends: TASK-10, TASK-22. Exit: `ci-integration`. Status: NOT_STARTED
- [ ] TASK-45 Observability: OpenTelemetry, degraded-telemetry signal (T22)
  - Depends: TASK-20. Exit: `ci-security`. Status: IN_PROGRESS. telemetry code and tests exist and `ci-security` is green on 75b5f9e (run 47407572808); no status
- [ ] TASK-46 Retention, export, deletion jobs
  - Depends: TASK-18. Exit: `ci-integration` (T25). Status: NOT_STARTED
- [ ] TASK-47 Backup and restore drill
  - Depends: TASK-46. Exit: `ci-reliability` (T25). Status: NOT_STARTED
- [ ] TASK-48 Load and resource measurements
  - Depends: TASK-39. Exit: `ci-reliability` (T24). Status: IN_PROGRESS. T24 admission, run-throughput and stream tests green in `ci-reliability` run 47407572869 on 75b5f
- [ ] TASK-49 Clean-clone build, SBOM, licence and secret scans (T28)
  - Depends: TASK-41. Exit: `ci-security`. Status: NOT_STARTED
- [ ] TASK-50 Runbooks and deployment guide
  - Depends: TASK-47. Exit: `ci-fast` docs. Status: NOT_STARTED
- [ ] TASK-51 Final release verification (gate G3)
  - Depends: TASK-06, TASK-27, TASK-28, TASK-29, TASK-37, TASK-38, TASK-39, TASK-40, TASK-41, TASK-42, TASK-43, TASK-44, TASK-45, TASK-46, TASK-47, TASK-48, TASK-49, TASK-50, TASK-53, TASK-55, TASK-56, TASK-57. Exit: `ci-release`. Status: NOT_STARTED
- [ ] TASK-52 Demo walkthrough and honest limitations record
  - Depends: TASK-51. Exit: owner review. Status: NOT_STARTED
