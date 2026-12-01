---
inclusion: auto
name: testing-and-evidence
description: Test isolation, acceptance scenarios T01-T28 and evidence rules. Use when writing or running tests, reporting results or updating traceability.
---

# Testing and evidence

Strategy and oracles: #[[file:docs/TEST_STRATEGY.md]]

- Fixtures live only under `tests/fixtures` and `examples/`. Fakes are injected through ports in test code only.
- QA expectations come from approved requirements, not from observed implementation behaviour.
- Report passed, failed and skipped separately. A skipped live-provider test is not a pass.
- Record actual commands and output for every measurement. Unmeasured values are written as unknown.
- Update #[[file:docs/REQUIREMENTS_TRACEABILITY.md]] when a requirement changes status.
