# L3 Breadth and release

Scope: ADR-22 level L3 and release verification.

References:
#[[file:docs/UI_UX_SPEC.md]]
#[[file:docs/DEPLOYMENT.md]]
#[[file:docs/TEST_STRATEGY.md]]

## Requirement 1: Menus and UI quality (UI-M01..UI-M13)

1. Every control SHALL call a real API. WHERE an endpoint is not implemented THEN the control SHALL be absent or labelled unavailable.
2. The UI SHALL show "unknown" and "no data" distinctly from zero.
3. Status SHALL NOT rely on colour alone, and the UI SHALL support reduced motion (WCAG 2.2 AA target).
4. The UI SHALL show pending until the backend confirms an approval or activation commit.

## Requirement 2: Operations and recovery (T24..T26)

1. The system SHALL record measured CPU, memory, disk and latency per CI run. Unmeasured values SHALL read `unknown`.
2. A backup and restore drill SHALL reconcile the application database against Temporal after restore (T25).

## Requirement 3: Release verification (T27, T28)

1. The release gate SHALL pass only when every required stage is VERIFIED or DEFERRED with an owner approval reference. BLOCKED, FAILED and NOT_STARTED each block the release.
2. A clean clone SHALL build, and secret, dependency and licence scans SHALL pass.
3. The release record SHALL list the limitations that remain, including no HA claim for single-host Compose.
