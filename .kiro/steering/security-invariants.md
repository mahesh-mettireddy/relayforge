---
inclusion: always
---

# Security invariants

The runtime invariants INV-01..INV-20 in #[[file:docs/README.md]] are executable requirements.
Threats and defences: #[[file:docs/SECURITY.md]]

Never:
- commit secrets, keys, tokens or real customer data (including in `.kiro`, logs and screenshots);
- log raw prompts, PII or credentials;
- weaken, skip or delete a failing test or safety check to get a green build;
- claim exactly-once execution, HA, tamper-proof audit or complete PII protection.

On any failure: reproduce, find the root cause, fix, add a regression test, get independent review, reverify.
