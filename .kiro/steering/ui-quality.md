---
inclusion: fileMatch
fileMatchPattern: ["frontend/**/*.ts", "frontend/**/*.tsx", "frontend/**/*.css"]
---

# UI quality

Spec: #[[file:docs/UI_UX_SPEC.md]]

- Every control calls a real API. If an endpoint is not implemented, the control is absent or labelled unavailable.
- No fabricated metrics. Show "unknown" or "no data" distinctly from zero.
- Status never relies on colour alone. Target WCAG 2.2 AA and support reduced motion.
- No optimistic success for approvals or activations. Show pending until the backend commit is confirmed.
- No secrets in local storage, URLs or the network panel.
