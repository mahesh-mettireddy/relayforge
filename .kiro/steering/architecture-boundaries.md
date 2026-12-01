---
inclusion: always
---

# Architecture boundaries

Hexagonal layout. Allowed import direction: `entrypoints` > (`api`, `worker`) > (`infrastructure`, `forge`) > `application` > `domain`.

- `domain` is pure Python. No FastAPI, Temporal, SQLAlchemy or SDK imports.
- Temporal owns control flow. PostgreSQL owns business state. The browser is a cache.
- Pi (Node gateway) returns a structured proposal only. It never executes tools and holds no connector credentials.
- The API process never runs adapters, Presidio or model calls, and holds no connector credentials.
- Workflow code is deterministic. All I/O, time and randomness belong in activities.
- Production code contains no demo branches or sample-data fallbacks. Missing configuration fails explicitly.

Details: #[[file:docs/HLD.md]] and #[[file:docs/LLD.md]]
