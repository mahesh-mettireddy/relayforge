---
inclusion: always
---

# RelayForge product scope

RelayForge is a self-hostable platform that lets enterprises run governed, bounded AI
workflows against existing SQL, file, REST and MCP systems. It is not an unrestricted
coding agent, a chatbot wrapper or a replacement for enterprise systems.

Source of truth: #[[file:docs/handoff/RelayForge_Kiro_Handoff.md]]
Document map and shared IDs: #[[file:docs/README.md]]

Rules:
- Do not silently reduce a MUST, weaken a permission or substitute mock behaviour in production code.
- Do not add a second orchestration framework, Kafka, Redis or Kubernetes.
- Release ladder: L1 Shadow, L2 Governed write, L3 Breadth. The write capability stays unregistered until its gate tests are VERIFIED (see docs/PRD.md).
- Mark a requirement VERIFIED only with a linked test result. Otherwise use NOT_STARTED, IN_PROGRESS, FAILED, BLOCKED or DEFERRED.
- No employer code, records or identifiers. Example data is synthetic and lives under `examples/`.
