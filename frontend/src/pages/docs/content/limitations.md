### 5. Non-goals (PRD-NG)

Everything in H§0 and H§1 that RelayForge must not become, plus the exclusions stated in H§2 to H§9 that shape scope.

| ID | Non-goal | Source |
|---|---|---|
| PRD-NG-01 | An unrestricted coding agent, a shell or filesystem agent. | H§0, H§2 ADR-03 |
| PRD-NG-02 | A fake demo dashboard, a chatbot wrapper, or a hardcoded successful run. | H§0, H§11 |
| PRD-NG-03 | A universal replacement for enterprise systems. | H§0 |
| PRD-NG-04 | A second orchestration framework (no LangGraph, CrewAI, ADK, Kafka or Redis) or a custom scheduler. Temporal is the only scheduler. | H§0, H§2 ADR-04 |
| PRD-NG-05 | Pi as an execution controller or tool-loop owner. Pi returns a structured proposal only. | H§2 ADR-03, H§5 |
| PRD-NG-06 | Agent swarms or independent delegated controllers. | H§5 |
| PRD-NG-07 | Mock behaviour, sample-data fallback or demo branches in production modules. Missing configuration fails explicitly. | H§3, H§14 |
| PRD-NG-08 | A public direct tool-execution endpoint, or arbitrary model-chosen URLs, hosts, ports, SQL strings, shell commands or file paths. | H§8, H§10 |
| PRD-NG-09 | Arbitrary code execution from a workflow editor or manifest, or runtime package installation. | H§4 RF-02, H§8 |
| PRD-NG-10 | Automatic promotion of feedback or evaluation results to production prompts, policy or activation. No retraining of models. | H§4 RF-04, RF-08, H§12 |
| PRD-NG-11 | Treating evaluation as authorization of individual actions, or activation as a replacement for action approval. | H§2 ADR-12, H§4 RF-04 |
| PRD-NG-12 | A shared privileged demo identity, default coordinator, persona headers, or model-supplied actor or tenant. | H§1, H§9 |
| PRD-NG-13 | Returning raw secrets from any UI or API. Putting credentials in model context, browser, Temporal history or traces. | H§4 RF-09, H§8 |
| PRD-NG-14 | Claims of first-of-kind, exactly-once effects, rollback of irreversible effects, tamper-proof audit, universal PII protection, or high availability from single-host Compose. | H§1, H§7, H§9, H§15 |
| PRD-NG-15 | WebSocket transport unless a bidirectional need is proven. | H§2 ADR-01 |
| PRD-NG-16 | A drag-and-drop execution editor that bypasses server validation. P0 Workflow Studio is a guided form plus graph preview. | H§11 |
| PRD-NG-17 | Employer or client code, records, credentials, runbooks or identifiers. Real secrets in the repository, `.kiro`, logs, commits or screenshots. | H§0 |
| PRD-NG-18 | Competition branding in the product or core architecture. | H§0 |
| PRD-NG-19 | Fake enabled connectors, simulated success for unimplemented endpoints, or interactive controls for unbuilt features. | H§1, H§10, H§11 |
| PRD-NG-20 | High-risk actions in the demo. | H§9 Policy |
| PRD-NG-21 | Vector search server without measured retrieval need. | H§2 ADR-11 |
| PRD-NG-22 | Kubernetes as a requirement, or paid provisioning and spending without owner approval. | H§2 ADR-10, H§15, H§16 |


_Source: docs/PRD.md._
