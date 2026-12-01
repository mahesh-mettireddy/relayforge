# RelayForge UI/UX Specification

| Field | Value |
|---|---|
| Status | Draft for EGM review |
| Source of truth | [handoff/RelayForge_Kiro_Handoff.md](handoff/RelayForge_Kiro_Handoff.md), SHA-256 `785D17F0926BC66D470D9FAE3B4794B3696A919D5CD645C4D98410913E24C7EB` (as recorded in [README.md](README.md)) |
| Owns IDs | `UI-nn` (menus `UI-M01`..`UI-M13` are fixed in README.md) |
| Handoff sources | H§11 (primary), H§10 (endpoints, events), H§1, H§2 ADR-01, H§9 (browser security), H§15 (targets) |
| Cites, does not define | INV, T01..T28, ADR, SPK, API, ERR, SEC, RF, PRD |

Nothing in this document has been built or measured. Colour values, thresholds and budgets are candidates or targets until verified by T27 and T20.

Requirement row format: `ID | Requirement (MUST/SHOULD) | Source H§ | Verification (T-ids) | Owner role | Tier`. Owner roles are the H§16 Crew roles with the same codes as FRD.md: FE (frontend and UX engineer), RUNTIME, SECENG, QA-SRE, ARCH. Tier is L1 Shadow, L2 Governed write, L3 Breadth, P1 or P2 (PRD.md section 9.0, D-A15). A menu or control whose tier is above the declared release level is absent or labelled unavailable (UI-03).

## 1. Design principles

Design ambition: a professional, interactive enterprise developer product, not a generic chatbot. References for clarity, graph interaction, trace inspection and metrics are Linear, n8n, LangSmith and Vercel. No brands or assets are copied (H§11).

| ID | Requirement (MUST/SHOULD) | Source H§ | Verification (T-ids) | Owner role | Tier |
|---|---|---|---|---|---|
| UI-01 | Every screen MUST render data from the real API. No hardcoded successful run, no sample-data fallback, no fake badges. | H§11, INV-20 | T27, T02 | FE | L1 |
| UI-02 | The UI MUST be a projection of server state and MUST NOT be authority. Browser state is a cache. | H§7, H§10 | T20 | FE | L1 |
| UI-03 | A control for a feature or endpoint that is not implemented MUST be absent or visibly labelled "Unavailable" and disabled. It MUST NOT simulate success. | H§10, H§11 | T27 | FE | L1 |
| UI-04 | Status MUST NOT rely on colour alone. Every status carries a text label and an icon or shape. | H§11 | T27 | FE | L1 |
| UI-05 | The UI MUST NOT show success before a committed backend response. It MUST show pending versus applied. | H§11 | T20 | FE | L1 |
| UI-06 | The default landing MUST be the working Overview, not a marketing page. No decorative metrics and no unnecessary animation. | H§11 | T27 | FE | L1 |
| UI-07 | No secret MUST appear in network responses, local storage, session storage, URLs or screenshots. | H§9, H§11 | T27, T22 | FE | L1 |
| UI-08 | "No data" and "zero" MUST be displayed differently. Unknown cost or usage MUST be displayed as unknown, never as zero. Metrics MUST show timestamp, window and sample size. | H§11, H§13 | T27, T24 | FE | L1 |
| UI-146 | While the write capability is unregistered (release level L1), the UI MUST NOT show enabled controls for activation, live runs, approval decisions or reconcile actions. Each MUST be absent or labelled "Unavailable in this release". | H§10, H§11, D-A15 | T27, T16 | FE | L1 |

## 2. Design tokens

Tokens are original semantic tokens implemented as CSS variables through Tailwind. Components reference roles, not raw colours. Hex values are candidates. Contrast is verified in T27 with an automated checker and a manual pass. No ratio is claimed in this document.

### 2.1 Colour roles

| Role token | Light (candidate) | Dark (candidate) | Use |
|---|---|---|---|
| `bg-canvas` | `#F6F6F8` | `#0F1013` | Page background (graphite) |
| `bg-surface` | `#FFFFFF` | `#16171B` | Cards, panels |
| `bg-raised` | `#FFFFFF` | `#1D1E23` | Popovers, dialogs |
| `border-default` | `#D5D7DE` | `#2B2D35` | Dividers, outlines |
| `text-primary` | `#14151A` | `#ECEDF1` | Body and headings |
| `text-muted` | `#4A4E5A` | `#A4A8B4` | Secondary text |
| `focus-ring` | `#6D28D9` | `#A78BFA` | Keyboard focus (violet), restrained use |
| `status-success` | `#047857` | `#34D399` | Verified success (emerald) |
| `status-waiting` | `#B45309` | `#FBBF24` | Waiting, pending, awaiting approval (amber) |
| `status-danger` | `#B91C1C` | `#F87171` | Denial and error (red) |
| `status-neutral` | `#4A4E5A` | `#A4A8B4` | Queued, cancelled, unknown |

### 2.2 Status encoding (never colour only)

Icon names are candidates from Lucide and MUST be confirmed against the installed package version.

| Meaning | Colour role | Icon (candidate) | Text label | Shape cue on graph node |
|---|---|---|---|---|
| Verified success | success | circle-check | "Verified" | Solid border, check mark |
| Running, executing | neutral | loader | "Running" | Solid border, animated only if motion allowed |
| Waiting for approval | waiting | clock or hand | "Awaiting approval" | Double border, extra emphasis |
| Proposed, not yet authorized | neutral | circle-dashed | "Proposed" | Dashed border |
| Authorized, not yet dispatched | neutral | shield-check | "Authorized" | Solid thin border |
| Dispatched, not yet verified | waiting | send | "Dispatched, unverified" | Solid border, half-filled marker |
| Outcome unknown, needs reconciliation | waiting | triangle-alert | "Outcome unknown" | Dotted thick border, warning marker |
| Denied or failed | danger | circle-x | "Denied" or "Failed" | Solid border, cross |
| Paused | neutral | pause | "Paused" | Solid border, pause bars |
| Cancelled, expired | neutral | ban | "Cancelled" or "Expired" | Strikethrough label |
| Stale | waiting | history | "Stale" plus timestamp | Faded content, label |

### 2.3 Typography, spacing, motion

| ID | Requirement (MUST/SHOULD) | Source H§ | Verification (T-ids) | Owner role | Tier |
|---|---|---|---|---|---|
| UI-09 | The UI MUST define semantic tokens for colour, spacing, radius, typography and motion, and MUST ship light and dark themes from the same tokens. | H§11 | T27 | FE | L1 |
| UI-10 | Text and meaningful non-text UI MUST meet the WCAG 2.2 AA contrast thresholds (4.5:1 normal text, 3:1 large text and UI components) in both themes. This is a target, not a certification. | H§11 | T27 | FE | L1 |
| UI-11 | Colour roles MUST be as in section 2.1 (graphite base, violet focus, emerald success, amber waiting, red denial and error). Violet MUST be limited to focus and selection and MUST NOT mean status. | H§11 | T27 | FE | L1 |
| UI-12 | Status MUST use the encoding table in section 2.2 for every status shown in lists, graph, inspector, badges and toasts. | H§11 | T27 | FE | L1 |
| UI-13 | Typography SHOULD use a system sans-serif stack for UI text and a monospace stack for identifiers, hashes, amounts and payloads. Amounts MUST use tabular numerals and MUST show the currency and exact decimal from the API without rounding in the UI. Font size MUST be at least 14 px for body and MUST scale with browser zoom to 200% without loss of content. | H§11, H§6 | T27 | FE | L1 |
| UI-14 | Spacing SHOULD use a 4 px base scale. Targets MUST be at least 24 by 24 CSS px (WCAG 2.2 target size minimum). | H§11 | T27 | FE | L1 |
| UI-15 | Motion MUST be limited to transitions and status changes (panel open, node state change, toast). Motion MUST be short and MUST NOT run on a token stream. | H§11 | T27 | FE | L1 |
| UI-16 | The UI MUST honour `prefers-reduced-motion`. With reduced motion, transitions are instant, no pulsing or animated edges, and the graph defaults to the list view. | H§11 | T27 | FE | L1 |
| UI-17 | The theme preference MUST be stored locally only (no server, no secret). It MUST default to the system preference. | H§11 | T27 | FE | L1 |
| UI-18 | Focus MUST be visible on every interactive element using `focus-ring`, and MUST NOT be obscured by sticky bars (WCAG 2.2 Focus Not Obscured). | H§11 | T27 | FE | L1 |

## 3. Component inventory

Stack is fixed by ADR-01: React, TypeScript, Vite, Tailwind, shadcn/ui on Radix, React Flow, TanStack Query and Table, Recharts, Motion and Lucide. REST and SSE only.

| Component area | Library | Use |
|---|---|---|
| Primitives (dialog, popover, tabs, menu, tooltip, toast, select, checkbox, switch) | shadcn/ui on Radix | Focus trap, ARIA roles and keyboard handling come from Radix. Custom wrappers MUST NOT remove them. |
| Graph canvas | React Flow | Mission Control graph, Workflow Studio preview. Read-only except for selection, pan and zoom. |
| Server cache | TanStack Query | Keyed by tenant, identity and scope. |
| Tables | TanStack Table | Server-side sorting, filtering and cursor pagination. Virtualized when large. |
| Charts | Recharts | Operations and Overview. Each chart has a data table alternative. |
| Motion | Motion | Transitions only, gated by reduced-motion. |
| Icons | Lucide | Always paired with a label or an accessible name. |
| Command palette | Radix-based dialog with a list pattern | Ctrl/Cmd+K. |
| Code view | Plain read-only text viewer | YAML or JSON view in Studio. No raw HTML. Markdown is sanitized. |

| ID | Requirement (MUST/SHOULD) | Source H§ | Verification (T-ids) | Owner role | Tier |
|---|---|---|---|---|---|
| UI-19 | The UI MUST use the ADR-01 stack and MUST NOT add a WebSocket transport. | H§2 | T27 | FE | L1 |
| UI-20 | Route-based code splitting MUST be used. Graph and chart modules MUST be lazy loaded. | H§2, H§11 | T27 | FE | L1 |
| UI-21 | The UI MUST NOT render raw HTML. Markdown MUST be sanitized. Output MUST be escaped. A strict CSP is expected from the host and MUST NOT be weakened by inline scripts. | H§9 | T22, T27 | FE | L1 |
| UI-22 | The UI MUST use the generated OpenAPI client and types for every call. Hand-written duplicate DTOs MUST NOT be added without a reason. | H§3, H§10 | T27 | FE | L1 |
| UI-23 | Icons MUST have a visible text label or an accessible name. Icon-only buttons MUST have a tooltip and `aria-label`. | H§11 | T27 | FE | L1 |
| UI-24 | Every chart MUST have a table or text alternative and MUST show the time window and sample size. | H§11 | T27 | FE | L1 |

## 4. Application shell

Layout: top bar, collapsible left sidebar, main content with breadcrumbs and page title, optional right inspector.

```text
+--------------------------------------------------------------------------------+
| [=] RelayForge | Workspace: [Acme-demo v] | Search / Ctrl+K | * Connected | (U)  |
+-----------+--------------------------------------------------------------------+
| Overview  | Breadcrumbs: Runs / run-7f3a / Mission Control        [Actions v]    |
| Mission.. | Page title                                                         |
| Workflows |--------------------------------------------------------------------|
| Registry  |                                                                    |
| Agents    |                       page content                                 |
| Governance|                                                                    |
| Approvals |                                                                    |
| Runs      |                                                                    |
| Context   |                                                                    |
| Eval Lab  |                                                                    |
| Operations|                                                                    |
| -------   |                                                                    |
| Active    |                                                                    |
| run: ...  |                                                                    |
| Docs      |                                                                    |
| Settings  |                                                                    |
+-----------+--------------------------------------------------------------------+
```

| ID | Requirement (MUST/SHOULD) | Source H§ | Verification (T-ids) | Owner role | Tier |
|---|---|---|---|---|---|
| UI-25 | The top bar MUST show the brand, the workspace switcher, the command palette trigger, search, backend connection status and the user or account menu. | H§11 | T27 | FE | L1 |
| UI-26 | The workspace switcher MUST list only workspaces returned by `GET /v1/workspaces`. A switch MUST run the purge sequence in UI-57. | H§10, H§11 | T20, T06 | FE | L1 |
| UI-27 | The command palette (Ctrl/Cmd+K) MUST search only authorized resources and navigation targets for the current tenant. It MUST NOT search raw data across tenants and MUST NOT call any endpoint that is not in H§10. Search of resources MUST use the list endpoints the user is already authorized to call. | H§11, H§10 | T06, T27 | FE | L3 |
| UI-28 | The connection status MUST show one of: Connected, Reconnecting, Offline, Stale, with text and icon, and the time of the last event or response. | H§11 | T20, T27 | FE | L1 |
| UI-29 | The left sidebar MUST be collapsible, list the 13 menus in README order (Documentation and Settings in the lower group), show the active run status, and show only menus the user may access or label the rest as not permitted. | H§11 | T27 | FE | L1 |
| UI-30 | Each page MUST show breadcrumbs, a page title and context-sensitive actions. Actions the user cannot perform MUST be disabled with an explanation of why, or absent when the capability does not exist. | H§11 | T27 | FE | L1 |
| UI-31 | The shell MUST provide these keyboard shortcuts, all listed in a `?` help dialog: Ctrl/Cmd+K palette; `?` help; `[` toggle sidebar; `g` then a letter to go to a menu (o Overview, r Runs, a Approvals). Single-character shortcuts MUST be disabled inside text fields and MUST be turnable off or remappable (WCAG 2.1.4). | H§11 | T27 | FE | L3 |
| UI-32 | Below 768 px the sidebar MUST become a drawer, tables MUST become stacked cards, the Mission Control graph MUST be replaced by the list view, and the inspector MUST become a full-screen sheet. | H§11 | T27 | FE | L3 |
| UI-33 | At 1440 px the large graph views MUST use split panes with a resizable inspector. The resize handle MUST be keyboard operable. | H§11 | T27 | FE | L3 |
| UI-34 | The sidebar MUST show the status of the active run when there is one and link to its Mission Control page. | H§11 | T27 | FE | L3 |
| UI-35 | Logout MUST abort the SSE stream, clear query caches and in-memory state, and show the signed-out screen. The identity API surface for logout is not listed in H§10 (see OI-UI-02). | H§11 | T20 | FE | L1 |

## 5. Cross-cutting state behaviour

Every page and every data panel MUST implement these states. Menu sections only list state details that differ.

| State | Trigger | Display | Controls |
|---|---|---|---|
| Loading | Request in flight | Skeleton matching the final layout, `aria-busy="true"`, no spinner-only content | Mutating controls disabled |
| Empty | Successful response with zero items | Short explanation, the reason when known (for example "No runs in this window"), and the permitted next action if one exists. Zero MUST be shown as 0 when it is a measurement. | Create action only if authorized and implemented |
| Error | 5xx or network failure after retries | Plain message, `request_id` when present, retry button, no stack trace or provider payload | Retry |
| 403 | HTTP 403 | "You do not have permission to view or change this." No data about the resource. | None |
| 404 | HTTP 404 (scoped 404 can also mean not authorized) | "Not found." Same wording for missing and not authorized. | Link back to list |
| Offline | Browser offline or API unreachable | Banner with last successful update time. Cached content labelled stale. | All mutations disabled |
| Reconnecting | SSE dropped, retry in progress | Banner "Reconnecting", last applied event sequence and time. Live indicators frozen and labelled. | Mutations that depend on live state disabled |
| Stale | Data older than its freshness threshold, or server watermark ahead of the view | "Stale" label with the data timestamp and a refresh action. | Approvals and activations disabled until refreshed |
| Concurrent update 409/412 | Compare-and-swap conflict | Dialog explaining that the item changed, shows the new server version, refetches, discards the user's pending confirmation and requires fresh review before retry. | Retry only after refetch |
| Rate limited 429 / unavailable 503 | Backpressure | Message with the retry-after time when supplied | Retry after the time |
| Session expired 401 | Expired or revoked identity | Sign-in prompt. State purge as in UI-57. | Sign in |

| ID | Requirement (MUST/SHOULD) | Source H§ | Verification (T-ids) | Owner role | Tier |
|---|---|---|---|---|---|
| UI-36 | Each page MUST implement the loading, empty, error, 403, 404, offline, reconnecting, stale and concurrent-update states in section 5, with realistic copy. | H§11 | T27, T20 | FE | L1 |
| UI-37 | A 403 and a scoped 404 MUST NOT reveal whether a resource exists. | H§9 | T06, T27 | FE | L1 |
| UI-38 | Error displays MUST show `request_id` when present and MUST NOT show stack traces, provider payloads or secrets. | H§10 | T22, T27 | FE | L1 |
| UI-39 | On 409 or 412 the UI MUST refetch, update the panel, drop any pending confirmation and require a fresh review. | H§11 | T09, T20 | FE | L1 |
| UI-40 | On 429 or 503 the UI MUST show the retry advice from the response and MUST NOT retry automatically in a tight loop. Automatic retries for reads MUST use backoff with jitter and a cap. | H§7, H§10 | T19, T27 | FE | L1 |
| UI-41 | Lists MUST use cursor pagination with server-side filtering and sorting. | H§10, H§11 | T27 | FE | L1 |
| UI-42 | Each timestamp MUST show the zone as UTC or as the user's local zone with a UTC tooltip. | H§10 | T27 | FE | L3 |

## 6. Client data contract

### 6.1 Event reducer (UI-43 to UI-48)

The reducer is a typed pure function from (state, event) to state. Rules:

1. The state holds `tenant_id`, `run_id`, `last_sequence`, `control_revision`, a bounded out-of-order buffer, the projection and a connection status.
2. Apply an event only if its `tenant_id` context and `run_id` match the current view and `sequence > last_sequence`.
3. Duplicates (`sequence <= last_sequence`) are dropped. `event_id` is also checked.
4. If `sequence == last_sequence + 1`, apply and advance. If `sequence > last_sequence + 1`, a gap exists. Buffer boundedly while waiting for the missing events. If the buffer limit or a time limit is reached, request an authoritative snapshot (`GET /v1/runs/{id}`) and resume at the snapshot's `last_sequence` watermark.
5. At a retention boundary (the server cannot replay from `Last-Event-ID`), resnapshot and resume.
6. A snapshot with `control_revision` newer than the view invalidates dependent queries and any open action confirmation.
7. Updates are batched (for example one render per animation frame) so the graph layout is not recomputed per token or per event.
8. The reducer never invents state. It never marks an action verified from a proposed or dispatched event.

```mermaid
stateDiagram-v2
  [*] --> Snapshotting: open run
  Snapshotting --> Live: snapshot ok, subscribe after last_sequence
  Live --> Live: event sequence = last+1, apply
  Live --> Live: duplicate, drop
  Live --> Buffering: gap detected
  Buffering --> Live: missing events arrive
  Buffering --> Snapshotting: buffer or time limit
  Live --> Reconnecting: stream error or close
  Reconnecting --> Live: replay from Last-Event-ID ok
  Reconnecting --> Snapshotting: replay unavailable
  Live --> Purged: logout or tenant switch
  Purged --> [*]
```

### 6.2 Query cache keying, URL state, pending versus applied

| ID | Requirement (MUST/SHOULD) | Source H§ | Verification (T-ids) | Owner role | Tier |
|---|---|---|---|---|---|
| UI-43 | The reducer MUST apply only events for the current tenant and run with a sequence greater than the last applied sequence. | H§11 | T20 | FE | L1 |
| UI-44 | On a sequence gap the reducer MUST buffer boundedly or request an authoritative snapshot, then resume at the snapshot watermark. | H§11, H§10 | T20 | FE | L1 |
| UI-45 | After a stream disconnect the client MUST reconnect using `Last-Event-ID`. If replay is unavailable it MUST resnapshot. Reconnect MUST use backoff with jitter. | H§10 | T20 | FE | L1 |
| UI-46 | The reducer MUST drop duplicate and out-of-order events and MUST NOT apply them twice. | H§10 | T20 | FE | L1 |
| UI-47 | A stream that closes because of expired auth or revoked membership MUST end in the 401 or 403 state, not in a retry loop. | H§10 | T20, T22 | FE | L1 |
| UI-48 | Event handling MUST be batched. The graph layout MUST NOT be recomputed for every event or every token. | H§11 | T27 | FE | L1 |
| UI-49 | Every TanStack Query key MUST include the tenant ID, the principal ID and the scope parameters, for example `["tenant", tenantId, "principal", principalId, "runs", filters]`. A key MUST NOT contain tokens or sensitive field values. | H§11 | T06, T20 | FE | L1 |
| UI-50 | Queries MUST be cancellable. A navigation or tenant change MUST cancel in-flight queries. Stale privileged data MUST NOT be reused after a scope change. | H§11 | T06, T20 | FE | L1 |
| UI-51 | URL state MAY hold filters, sort, pagination cursor, selected run ID, selected node ID and active tab. URLs MUST NOT hold secrets, tokens, payload content, amounts tied to a person, or any sensitive field. | H§11 | T27, T22 | FE | L1 |
| UI-52 | A page refresh MUST restore the run view from the URL by loading a fresh snapshot. | H§11 | T20, T27 | FE | L1 |
| UI-53 | A mutation response MUST be shown as "Accepted, pending" until a committed state confirms it. Display states are: Sending, Accepted (pending), Applied, Conflict, Rejected, Failed. | H§5, H§11 | T14, T20 | FE | L1 |
| UI-54 | Approval, rejection, revocation and activation MUST NOT use optimistic UI. The approved state appears only after the committed decision is read back. | H§11 | T09, T20 | FE | L2 |
| UI-55 | A steering command MUST show in the "pending commands" list until the projection shows it applied. Delivery acknowledgement and application acknowledgement MUST be shown separately when the API exposes both. | H§7, H§5 | T14, T20 | FE | L2 |
| UI-56 | A changed snapshot revision MUST invalidate cached queries and any confirmation dialogue for the stale revision. | H§11 | T20 | FE | L1 |
| UI-57 | On logout or workspace switch the client MUST, in order: abort SSE, cancel queries, clear query caches, clear the graph, selected evidence, pending actions and drafts held in memory, then load data for the new scope. | H§11 | T06, T20 | FE | L1 |
| UI-58 | The UI MUST NOT write tokens, secrets, run payloads or tenant data to local storage or session storage. | H§11 | T27, T22 | FE | L1 |

## 7. Mission Control (UI-M02) design, shared definitions

This section defines the signature workspace. Section 8.2 gives the menu entry.

### 7.1 Wireframe (desktop, 1440 px)

```text
+-----------------------------------------------------------------------------------------+
| Runs / run-7f3a / Mission Control      Status: [Awaiting approval]  rev 41  seq 318      |
|   Last event 12:04:09 UTC   [Connected]            [Pause] [Cancel] [Replan] [Clarify]   |
+-----------------+-----------------+-----------------------------------------------------+
| Execution       | Privacy         | Policy                                              |
| step 4 of 6     | 3 fields masked | 1 rule evaluated, approval required                 |
| 2 pending cmds  | filter: ok      | policy v12, epoch 9                                  |
+-----------------+-----------------+-----------------------------------------------------+
| GRAPH CANVAS (about 60%)                          | ACTION INSPECTOR (about 40%)        |
|   (plan)->(context)->(policy)->(tool: read)       |  Node: approval  [Awaiting approval]|
|                              \->(approval)*       |  Action ID, hash, destination       |
|                                   \->(verify)     |  Dependencies, versions, expiry     |
|   zoom + - fit   [Graph | List]                   |  Timestamps                         |
|                                                   |  [Open review drawer]               |
+---------------------------------------------------+-------------------------------------+
| TIMELINE WATERFALL (from persisted events)        | [Timeline | Sanitized evidence]     |
| plan  ===                                         |                                     |
| ctx      ====                                     |                                     |
| tool         ======                               |                                     |
| appr                 ........ (waiting)           |                                     |
+-----------------------------------------------------------------------------------------+
```

The three compact cards show actual values from the run projection, never placeholders. A card whose value is not available shows "Unavailable".

### 7.2 Graph node types

| Node type | Meaning | Source of truth | Key fields shown |
|---|---|---|---|
| Plan | A plan revision and its steps | Persisted plan revisions and steps | Plan revision, step count |
| Context | A context assembly for a step | Persisted context metadata (`GET /v1/runs/{id}/context`) | Token estimate versus actual, budget, version vector |
| Policy | A deterministic policy evaluation | Persisted evaluation result | Outcome (allow, deny, approval), rule IDs, policy version |
| Tool (action) | A capability call (read or write) | Persisted actions and attempts (`GET /v1/runs/{id}/actions`) | Capability and version, action status, attempt count, receipt reference |
| Approval | A pending or decided approval | Approval projection | Status, expiry, reviewer, bound action hash |
| Verification | Independent verification | Persisted verification result | Verified success, no effect, unknown, discrepancy |

| ID | Requirement (MUST/SHOULD) | Source H§ | Verification (T-ids) | Owner role | Tier |
|---|---|---|---|---|---|
| UI-59 | The graph MUST be derived from persisted steps, attempts and events. It MUST NOT use a model-generated diagram. | H§11 | T20, T27 | FE | L1 |
| UI-60 | The graph and the timeline MUST be alternate projections of the same events and MUST NOT be separate sources of truth. | H§11 | T20 | FE | L1 |
| UI-61 | A proposed, an authorized, a dispatched and a verified action MUST look different (section 2.2). A proposed action MUST NOT look completed. | H§11 | T27 | FE | L1 |
| UI-62 | A pending approval node MUST be visually distinct and MUST open the exact review drawer. Actions the user cannot take MUST be disabled and say why. | H§11 | T09, T27 | FE | L2 |
| UI-63 | A node selection MUST open a type-specific inspector with details, dependencies and timestamps. Selection MUST be keyboard operable and MUST be reflected in the URL (node ID only). | H§11 | T27 | FE | L1 |
| UI-64 | The graph MUST support zoom, pan and fit-to-view with keyboard and visible controls. | H§11 | T27 | FE | L1 |
| UI-65 | A disconnected UI MUST display the last event time and a stale warning. All data MUST be timestamped. | H§11 | T20 | FE | L1 |
| UI-66 | The graph MUST apply a node cap with virtualization or pagination. The cap MUST be set from measurement (see OI-UI-05). | H§11 | T27 | FE | L3 |
| UI-67 | A list alternative of the same data (ordered by sequence, with the same status encoding) MUST be available and MUST be the default for reduced motion, widths under 768 px and when assistive technology is detected through user choice. A visible toggle MUST exist at every width. | H§11 | T27 | FE | L1 |
| UI-68 | Screen-reader announcements MUST use a polite live region for status changes (for example run status, approval needed, outcome unknown). The token stream MUST NOT be announced. Announcements MUST be rate-limited. | H§11 | T27 | FE | L3 |
| UI-69 | Mission Control MUST NOT include a drag-and-drop execution editor or any control that bypasses server validation. | H§11 | T27 | FE | L1 |
| UI-70 | The steering controls (pause, resume, cancel, replan, clarify, and revise goal, revoke capability, adjust budget when implemented) MUST each send `POST /v1/runs/{id}/commands` with the expected control revision and a new command ID (or `POST /v1/runs/{id}/cancel` for cancel). Revoke capability applies to this run only, and the control says so (D-A20). | H§5, H§10 | T14, T20 | FE | L2 |
| UI-71 | A paused or cancel-requested run with an unresolved uncertain outcome MUST show the unresolved action and its reconciliation status. | H§7 | T14, T12 | FE | L2 |

## 8. Menu specifications

For every menu: purpose, layout, components, data sources, interactions with API calls, states beyond section 5, keyboard and screen-reader behaviour, P0 minimum slice versus later breadth, and test plan. The rule that unimplemented controls are absent or labelled unavailable (UI-03) applies to all.

Where the handoff gives no endpoint for something the menu needs, the spec lists it as "No endpoint in H§10" and the P0 behaviour is "absent or unavailable" (OI-UI-01).

Menu tiers (D-A15). The tier is the level at which the P0 minimum slice of the menu is built. The controls named in the last column come later than the menu. The tiers match PRD REL-P0-12, REL-P0-12a and REL-P0-12b.

| Menu | Tier of the minimum slice | Controls with a later tier |
|---|---|---|
| UI-M01 Overview | L1 | None |
| UI-M02 Mission Control | L1 | Steering, review drawer and reconcile are L2 |
| UI-M03 Workflow Studio | L1 | Live run start is L2 |
| UI-M04 Forge Registry | L1 | MCP card is L3 and conditional on SPK-05 |
| UI-M05 Agent Profiles | L3 | Fallback editor is P1 |
| UI-M06 Governance Center | L2 | Outcome preview is P1 |
| UI-M07 Approval Inbox | L2 | None |
| UI-M08 Run Explorer | L1 | Reconcile is L2, audit export is L3 |
| UI-M09 Context Inspector | L3 | None |
| UI-M10 Evaluation Lab | L1 | Activation panel is L2, feedback is L3 |
| UI-M11 Operations | L3 | None |
| UI-M12 Documentation | L3 | None |
| UI-M13 Settings | L3 | Logout and identity display are L1 (UI-35) |

Common keyboard and screen-reader rules for all menus: a skip link to main content; landmark roles (banner, navigation, main, complementary); one `h1` per page; table headers associated; dialogs trap and restore focus; live region for async results; no information only on hover.

### 8.1 UI-M01 Overview (`/`)

**Purpose.** Runtime health, active, queued and recent runs, pending approvals, connector health, measured latency, cost and token summaries, quick start and readiness warnings. Drill into real runs.

**Layout.** Row of summary tiles (health, active runs, queued, pending approvals, connector health). Below: recent runs table, pending approvals list, measured latency, cost and token charts with tables. Quick start panel shown when the workspace has no connectors, no contract or no run.

**Components.** Cards, TanStack Table, Recharts, status badges.

**Data sources.**

| Panel | Endpoint |
|---|---|
| Runtime and connector health, latency, cost, tokens | `GET /v1/operations` |
| Active, queued and recent runs | `GET /v1/runs` (filtered by status and time, cursor) |
| Pending approvals | `GET /v1/approvals` (pending filter) |
| Connector health and validation | `GET /v1/connectors` |

**Interactions.**

| Control | API call |
|---|---|
| Refresh | Refetch the queries above |
| Run row click | Navigate to `/runs/:id`, `GET /v1/runs/{id}` |
| Approval row click | Navigate to `/approvals`, `GET /v1/approvals/{id}` |
| Quick start step | Navigate to the target menu, no direct mutation |

**States beyond section 5.** "No data" (no runs in window) differs from "0" (a measured zero). Every metric shows window, timestamp and sample size. Unknown metrics show "Unknown". Readiness warnings are derived from API fields only. No tenant-wide event stream exists (OI-UI-03), so Overview polls with a documented interval and shows the age of the data.

**Keyboard and screen reader.** Tiles are focusable links with an accessible name including the value and unit. Charts have a table alternative.

**P0 minimum slice.** Health tiles from `/v1/operations`, recent runs table, pending approvals list, quick start. **Later.** Cost and token trends, saved views.

| ID | Requirement (MUST/SHOULD) | Source H§ | Verification (T-ids) | Owner role | Tier |
|---|---|---|---|---|---|
| UI-72 | Overview MUST show runtime health, active, queued and recent runs, pending approvals and connector health from the listed endpoints, each with timestamp, window and sample size. | H§11 | T27, T24 | FE | L1 |
| UI-73 | Overview MUST distinguish no data from zero. | H§11 | T27 | FE | L1 |
| UI-74 | Overview MUST show quick start and readiness warnings only from actual API state (for example "no validated connector"). | H§11 | T27 | FE | L1 |
| UI-75 | Overview MUST poll rather than assume a live stream, and MUST show the data age. | H§10 | T20, T27 | FE | L1 |

### 8.2 UI-M02 Mission Control (`/runs/:id/mission`)

**Purpose.** Live, supervised view of one run. Section 7 defines the wireframe, node types and reducer.

**Layout.** Section 7.1.

**Components.** React Flow canvas, list alternative, inspector, TanStack Table for evidence, timeline waterfall (Recharts or custom SVG), review drawer.

**Data sources.**

| Panel | Endpoint |
|---|---|
| Run snapshot, revision, watermark, pending commands | `GET /v1/runs/{id}` |
| Live events | `GET /v1/runs/{id}/events` (SSE, `Last-Event-ID`) |
| Actions, attempts, receipts | `GET /v1/runs/{id}/actions` |
| Context metadata | `GET /v1/runs/{id}/context` |
| Artifacts | `GET /v1/runs/{id}/artifacts`, `GET /v1/artifacts/{id}` |
| Approval review | `GET /v1/approvals/{id}` |

**Interactions.**

| Control | API call |
|---|---|
| Pause, Resume | `POST /v1/runs/{id}/commands` (`pause`, `resume`) |
| Cancel | `POST /v1/runs/{id}/cancel` (same handler as commands) |
| Replan, Clarify (text input), Revise goal | `POST /v1/runs/{id}/commands` (`replan`, `clarify`, `revise_goal`) |
| Revoke capability, Adjust budget | `POST /v1/runs/{id}/commands` (`revoke_capability`, `adjust_budget`) |
| Open review drawer | `GET /v1/approvals/{id}` |
| Approve, Reject | `POST /v1/approvals/{id}/decision` (expected revision, reason). Shown only to an authorized independent reviewer. |
| Reconcile uncertain action | `POST /v1/actions/{id}/reconcile` (authorized) |
| Open artifact | `GET /v1/artifacts/{id}` |

**States beyond section 5.** Pending commands list. Disconnected: last event and stale warning. Terminal runs: controls removed. Unresolved uncertain outcome visible when paused or cancel-requested. Concurrent-update on a command or decision: UI-39.

**Keyboard and screen reader.** Graph nodes are reachable by Tab and arrow keys, Enter selects, Escape closes the inspector and restores focus to the node. The list view has the same information. Status changes use a polite live region.

**P0 minimum slice.** Run snapshot, SSE with reducer, graph (derived) with the six node types, list alternative, inspector, steering for pause, resume, cancel, clarify, review drawer, reconcile action, evidence tab. **Later.** Timeline zoom, replan diff, saved layouts.

| ID | Requirement (MUST/SHOULD) | Source H§ | Verification (T-ids) | Owner role | Tier |
|---|---|---|---|---|---|
| UI-76 | Mission Control MUST render the wireframe regions of section 7.1 using actual projection values. | H§11 | T27 | FE | L1 |
| UI-77 | Each steering control MUST call the endpoint listed above and MUST show pending then applied (UI-53, UI-55). | H§5, H§10 | T14, T20 | FE | L2 |
| UI-78 | The approve and reject controls MUST be visible only to a user the API reports as an authorized independent reviewer. A requester MUST see a disabled control with the reason (maker/checker). | H§9, H§11 | T09 | FE | L2 |
| UI-79 | The review drawer MUST show the exact material fields, destination, risk, resource versions, expiry and evidence from `GET /v1/approvals/{id}`. | H§4 RF-06, H§11 | T09, T27 | FE | L2 |
| UI-80 | Page refresh MUST restore the run view (UI-52). | H§11 | T20 | FE | L1 |

### 8.3 UI-M03 Workflow Studio (`/workflows`, `/workflows/:id`)

**Purpose.** List and search contracts. Edit drafts. Validate, preview, compare and publish revisions. Start a shadow, live or dry run only when eligible.

**Layout.** List page (search, status filter, table). Detail page: left form sections (goal, input and output schemas, capabilities, dependencies, budgets, assertions, approval and activation requirements), right graph preview, tabs for YAML/JSON view, validation results and revisions diff.

**Components.** TanStack Table, form controls, React Flow preview (read-only), diff viewer, text viewer.

**Data sources.**

| Panel | Endpoint |
|---|---|
| Contracts list | `GET /v1/contracts` |
| Revisions and diff inputs | `GET /v1/contracts/{id}/revisions` |
| Allowed capabilities and validation state | `GET /v1/capabilities` |
| Model and prompt profiles | `GET /v1/model-profiles`, `GET /v1/prompt-versions` |
| Activations (eligibility) | `GET /v1/activations` |

**Interactions.**

| Control | API call |
|---|---|
| New draft, Save draft | `POST /v1/contracts` (draft, expected revision when updating) |
| Validate | Server validation (the draft endpoint's validation result). No separate validate endpoint is listed in H§10 (OI-UI-01). |
| Publish | `POST /v1/contracts/{id}/publish` with the exact draft revision |
| Compare revisions | `GET /v1/contracts/{id}/revisions` then client-side diff |
| Start shadow, live or dry run | `POST /v1/runs` with `mode`, only when eligible |

**States beyond section 5.** Draft versus published are visually distinct. Concurrent edit 409 or 412 shows the newer draft. Server validation is authoritative. Field errors link to the field. Run start buttons are disabled with a reason when the revision is not eligible (for example no valid activation for live).

**Keyboard and screen reader.** Forms use labels and error association (`aria-describedby`). The graph preview has a list equivalent of the DAG. The diff is available as text.

**P0 minimum slice.** Contract list, guided form, graph preview, JSON view, server validation messages, revision list with diff, publish, start run. **Later.** Richer authoring, schema helpers, inline suggestion. A drag-and-drop programming IDE is a non-goal (PRD-NG-16).

| ID | Requirement (MUST/SHOULD) | Source H§ | Verification (T-ids) | Owner role | Tier |
|---|---|---|---|---|---|
| UI-81 | Studio MUST separate editable drafts from immutable published revisions in layout and label. | H§11 | T27 | FE | L1 |
| UI-82 | Studio MUST show server validation results and MUST NOT treat client-side checks as authoritative. | H§11 | T27 | FE | L1 |
| UI-83 | Studio MUST NOT offer arbitrary code or unsafe URL entry. | H§4 RF-02, H§11 | T21, T27 | FE | L1 |
| UI-84 | Publish MUST send the exact draft revision. A 409 or 412 MUST trigger UI-39. | H§10 | T10, T20 | FE | L1 |
| UI-85 | The shadow, live and dry run buttons MUST appear enabled only when the server reports the revision eligible, and MUST otherwise be disabled with the reason. | H§11 | T16, T27 | FE | L1 |
| UI-86 | The graph preview MUST be a read-only preview with a list alternative. | H§11 | T27 | FE | L1 |

### 8.4 UI-M04 Forge Registry (`/connectors`)

**Purpose.** Show connector status, protocol, revision, capabilities, scopes, health and validation evidence. Add and configure a connector with secret references, validate, view evidence and revoke.

**Layout.** Cards or table with filter. Detail panel with tabs: Overview, Capabilities, Validation evidence, Revisions, Health. Add and configure form in a dialog or page.

**Components.** TanStack Table, status badges (lifecycle and health shown separately), form, dialog.

**Data sources.**

| Panel | Endpoint |
|---|---|
| List and detail | `GET /v1/connectors`, `GET /v1/connectors/{id}` |
| Capabilities | `GET /v1/capabilities` |
| Validation evidence | The validation report referenced from the connector detail |

**Interactions.**

| Control | API call |
|---|---|
| Add connector | `POST /v1/connectors` (secret reference field only) |
| Edit configuration | `POST /v1/connectors/{id}/revisions` (new revision) |
| Validate | `POST /v1/connectors/{id}/validate` (202, shows "Validation accepted", then polls the status) |
| Revoke | No endpoint listed in H§10 (OI-UI-01). Absent or labelled unavailable in P0. |
| Enable capability | No endpoint listed. Absent or unavailable. |

**States beyond section 5.** Lifecycle (DISCONNECTED..STALE) and health (healthy, degraded, unavailable, unknown) are separate badges with a tooltip "Health is not proof of semantic readiness". Validation shows pass, fail and "not tested" items. MCP: if the integration is not available, no enabled MCP card appears and a "Not available in this release" row may be shown.

**Keyboard and screen reader.** Cards are in a list with headings. Secret reference input is a plain text field labelled "Secret reference (name only)" and never shows a value. A paste of something that looks like a secret value triggers a warning from the server's 422.

**P0 minimum slice.** List, detail, add with secret reference, new revision, validate, evidence view, health and lifecycle badges. **Later.** Revoke and enable flows once endpoints exist, connector marketplace (P2).

| ID | Requirement (MUST/SHOULD) | Source H§ | Verification (T-ids) | Owner role | Tier |
|---|---|---|---|---|---|
| UI-87 | The form MUST accept a secret reference only. The UI MUST NOT display, store or log secret values, and credentials MUST NOT be returned by any call it displays. | H§11, H§8 | T22, T27 | FE | L1 |
| UI-88 | A newly registered connector MUST NOT be shown as enabled. Lifecycle and health MUST be separate indicators. | H§8, H§11 | T27 | FE | L1 |
| UI-89 | Validate MUST show "accepted" on 202 and then the observed result, never completed success from the 202 alone. | H§10 | T27 | FE | L1 |
| UI-90 | Validation evidence MUST list what was tested, the result and what was not tested. | H§12 | T27, T21 | FE | L1 |
| UI-91 | Unsafe configuration MUST be rejected by the server and the UI MUST show the field errors. | H§11 | T21, T27 | FE | L1 |
| UI-92 | If the MCP spike did not succeed, the UI MUST NOT show an enabled MCP connector. | H§1 | T21 | FE | L3 |

### 8.5 UI-M05 Agent Profiles (`/agents`)

**Purpose.** Versioned model profiles and prompt registry, provider capability flags, reasoning budget, temperature and output cap, fallback configuration and compatibility test status.

**Layout.** Two tabs: Model profiles, Prompt versions. Detail with version history and compatibility status.

**Components.** TanStack Table, version timeline, form.

**Data sources.**

| Panel | Endpoint |
|---|---|
| Model profiles | `GET /v1/model-profiles` |
| Prompt versions | `GET /v1/prompt-versions` |

**Interactions.**

| Control | API call |
|---|---|
| New profile or new version | `POST /v1/model-profiles` or `POST /v1/prompt-versions` (creates a new immutable version) |
| Compatibility test | No endpoint listed in H§10 (OI-UI-01). Display the status carried by the profile, and the control is absent or unavailable. |

**States beyond section 5.** Fallback is shown as an explicit compatible profile with its activation status. The UI never switches provider silently. Metadata is safe only.

**Keyboard and screen reader.** Version history is a list with status text. Diff between versions is available as text.

**P0 minimum slice.** List and inspect profiles and prompts, create new versions, show pinned fields (provider and model ID, capabilities, region, context limit, temperature, output cap, cost metadata). **Later.** Fallback editor, compatibility test runner (P1 model fallback).

| ID | Requirement (MUST/SHOULD) | Source H§ | Verification (T-ids) | Owner role | Tier |
|---|---|---|---|---|---|
| UI-93 | An edit MUST create a new version. The UI MUST NOT offer in-place edit of a published version. | H§11, H§6 | T27 | FE | L3 |
| UI-94 | The UI MUST NOT collect raw provider keys unless an authorized secure setup flow exists. P0 uses secret references only. | H§11 | T22 | FE | L3 |
| UI-95 | A fallback MUST be displayed as an explicit profile with its activation state, and the UI MUST NOT imply an automatic switch. | H§6, H§12 | T17, T27 | FE | P1 |

### 8.6 UI-M06 Governance Center (`/governance`)

**Purpose.** Policy rules and revision diffs, permitted resources, role grants, privacy classifications and recognizer settings, outcome preview, and activation and revocation controls.

**Layout.** Tabs: Policies, Grants and memberships, Privacy, Activations. Policy revision list with diff pane.

**Components.** TanStack Table, diff viewer, form, dialog with confirmation.

**Data sources.**

| Panel | Endpoint |
|---|---|
| Policies | `GET /v1/policies` |
| Privacy | `GET /v1/privacy-policies` |
| Memberships and grants | `GET /v1/memberships`, `GET /v1/grants` |
| Activations | `GET /v1/activations` |

**Interactions.**

| Control | API call |
|---|---|
| New policy revision | `POST /v1/policies` (immutable revision) |
| New privacy revision | `POST /v1/privacy-policies` |
| Add membership | `POST /v1/memberships` |
| Revoke or change role | `PATCH /v1/memberships/{id}` with expected revision |
| Add grant | `POST /v1/grants` |
| Publish activation | `POST /v1/activations` |
| Revoke activation | `POST /v1/activations/{id}/revoke` (confirmation required) |
| Outcome preview (allow, deny, approval) | No endpoint listed in H§10 (OI-UI-01). Absent or unavailable in P0. When built, it MUST be labelled "Preview, not authorization". |

**States beyond section 5.** Revision diffs show the author and revocation epoch change. The UI states that hard deny always wins. Administrative authorization is required, otherwise the tab is 403.

**Keyboard and screen reader.** Diff lines carry text markers (added, removed), not colour only. Confirmation dialogs trap focus and name the action and target.

**P0 minimum slice.** View policies and revisions with diff, view grants and memberships, view privacy settings, publish and revoke activations. **Later.** Policy authoring UI beyond a structured form, preview.

| ID | Requirement (MUST/SHOULD) | Source H§ | Verification (T-ids) | Owner role | Tier |
|---|---|---|---|---|---|
| UI-96 | The UI MUST show policy revision diffs with text markers and MUST state that hard deny wins over allow and approval. | H§9, H§11 | T27 | FE | L2 |
| UI-97 | Activation and revocation MUST require confirmation, MUST show the evidence and manifest fingerprints, and MUST NOT be optimistic. | H§12, H§11 | T17, T20 | FE | L2 |
| UI-98 | Destructive and privileged changes MUST show a confirmation naming the target and effect. | H§11 | T27 | FE | L2 |
| UI-99 | An outcome preview, when it exists, MUST be labelled as a preview and not as authorization. | H§11 | T27 | FE | P1 |

### 8.7 UI-M07 Approval Inbox (`/approvals`)

**Purpose.** Review the exact action and approve, reject or revoke with a reason.

**Layout.** Filter bar (pending, decided, expired), list on the left, review panel on the right (a full-screen sheet on mobile).

**Components.** TanStack Table, review panel, confirm dialog, status badges.

**Data sources.** `GET /v1/approvals` (filter, cursor), `GET /v1/approvals/{id}` (exact review payload), `GET /v1/runs/{id}` for run context.

**Interactions.**

| Control | API call |
|---|---|
| Open an item | `GET /v1/approvals/{id}` |
| Approve or Reject | `POST /v1/approvals/{id}/decision` with expected revision, decision, reason and the exact bound action |
| Revoke | `POST /v1/approvals/{id}/revoke` |

**Review panel content.** Exact action, destination, sanitized reviewable fields, risk, resource versions, expiry, evidence and reason field. The panel shows the canonical action hash. If a field cannot be shown safely, the panel says so and the approve control is absent.

**States beyond section 5.** Stale decision on 409 or 412: panel updates to the new version, a banner names what changed, the reason text is kept but the confirmation is cleared. Expired approvals show "Expired" and offer no decision. A requester sees the item as read-only with the maker/checker reason.

**Keyboard and screen reader.** The list is a table with row selection. Opening the panel moves focus to its heading. The confirm dialog traps focus and restores it. Decision outcome is announced in a live region only after commit.

**P0 minimum slice.** Filters, list, review panel, approve, reject, revoke, conflict handling. **Later.** Bulk views, notifications.

| ID | Requirement (MUST/SHOULD) | Source H§ | Verification (T-ids) | Owner role | Tier |
|---|---|---|---|---|---|
| UI-100 | The panel MUST show exact operation, destination, risk, material fields (redacted but reviewable), versions, actor, expiry and evidence. | H§4 RF-06, H§11 | T09, T27 | FE | L2 |
| UI-101 | Approve, reject and revoke MUST ask for confirmation and a reason, and MUST send the expected revision. | H§10, H§11 | T09 | FE | L2 |
| UI-102 | The UI MUST NOT display "approved" until the committed decision is read back (UI-54). | H§11 | T09, T20 | FE | L2 |
| UI-103 | On 409 or 412 the panel MUST refetch, show what changed and require a fresh review. | H§11 | T09, T20 | FE | L2 |
| UI-104 | A user who is the requester MUST see the item without decision controls and with the reason. | H§9 | T09 | FE | L2 |
| UI-105 | Expired, rejected, revoked and consumed approvals MUST show a distinct state with text, and MUST NOT offer a decision. | H§7 | T09 | FE | L2 |

### 8.8 UI-M08 Run Explorer (`/runs`, `/runs/:id`)

**Purpose.** Search and filter runs. Inspect timeline, action attempts, verified receipts, errors, retries, uncertain outcomes and reconciliation. Access safe evidence and artifacts. Export scoped audit.

**Layout.** List page: filters (status, time range, contract), table, cursor pagination. Detail page: header with status and revision, tabs Timeline, Actions and attempts, Receipts, Errors, Artifacts. Link to Mission Control and Context Inspector.

**Components.** TanStack Table, timeline, status badges, artifact list.

**Data sources.**

| Panel | Endpoint |
|---|---|
| List | `GET /v1/runs` (filters server-side) |
| Detail | `GET /v1/runs/{id}` |
| Timeline events | `GET /v1/runs/{id}/events` (replay) |
| Actions, attempts, receipts | `GET /v1/runs/{id}/actions` |
| Artifacts | `GET /v1/runs/{id}/artifacts`, `GET /v1/artifacts/{id}` |
| Audit | `GET /v1/audit` |

**Interactions.**

| Control | API call |
|---|---|
| Apply filter | `GET /v1/runs` with filter parameters (names not fixed, OI-UI-04) |
| Open run | `GET /v1/runs/{id}` |
| Reconcile | `POST /v1/actions/{id}/reconcile` |
| Export scoped audit | `POST /v1/audit/exports` (202, then status shown as pending until ready) |
| Download artifact | `GET /v1/artifacts/{id}` |

**States beyond section 5.** Uncertain outcomes are shown with the unknown icon and the reconciliation actions. Attempts show retries and the reused idempotency key reference (not the key value if sensitive). No raw PII and no hidden reasoning.

**Keyboard and screen reader.** Sortable column headers announce sort state. The timeline is a list with times.

**P0 minimum slice.** List with filters and pagination, detail with timeline, actions, receipts, artifacts, reconcile, audit export request. **Later.** Saved filters, comparisons between runs.

| ID | Requirement (MUST/SHOULD) | Source H§ | Verification (T-ids) | Owner role | Tier |
|---|---|---|---|---|---|
| UI-106 | Filtering and sorting MUST be server-side with cursor pagination. | H§11 | T27 | FE | L1 |
| UI-107 | Run detail MUST show timeline, action attempts, verified receipts, errors, retries, uncertain outcomes and reconciliation actions. | H§11 | T12, T27 | FE | L2 |
| UI-108 | The UI MUST distinguish a verified receipt from a manual attestation. A run with an attested outcome MUST NOT be shown as Completed or Verified (D-A23). | H§9 | T12, T27 | FE | L2 |
| UI-109 | Artifact access MUST go through `GET /v1/artifacts/{id}` and the UI MUST NOT render a raw storage URL. | H§13, H§10 | T06, T22 | FE | L1 |
| UI-110 | Audit export MUST show pending and ready states and MUST NOT show success on the 202 alone. | H§10 | T20, T27 | FE | L3 |

### 8.9 UI-M09 Context Inspector (`/runs/:id/context`)

**Purpose.** Explain what context the run used, in metadata only: composition, input and output tokens (estimated versus actual), budget, reduction versus a measured baseline, selected tools, current fact revisions and provenance, compaction and invalidation details.

**Layout.** Budget bar (instructions, task and state, tool schemas, evidence, history, reserved output), token table per model call, facts table with revisions, invalidation log.

**Components.** TanStack Table, Recharts stacked bar with table alternative.

**Data sources.** `GET /v1/runs/{id}/context` (sanitized projected metadata only), `GET /v1/runs/{id}`.

**Interactions.** Select a model call or step (client-side). No mutation.

**States beyond section 5.** Unknown cost or token usage is displayed as unknown (never zero). A reduction versus baseline is shown only when the baseline was measured, with its definition. Raw prompt is not shown by default. If the endpoint returns no baseline, the reduction is "Not measured".

**Keyboard and screen reader.** Chart data in a table. Provenance links open the authorized artifact page.

**P0 minimum slice.** Budget composition, estimated versus actual tokens, current fact revisions with provenance, invalidation entries. **Later.** Baseline comparison charts, compaction diff.

| ID | Requirement (MUST/SHOULD) | Source H§ | Verification (T-ids) | Owner role | Tier |
|---|---|---|---|---|---|
| UI-111 | The page MUST show only sanitized metadata. It MUST NOT show the raw prompt by default. | H§11, H§13 | T08, T18 | FE | L3 |
| UI-112 | Estimated and actual tokens MUST be shown separately. Unknown values MUST be shown as unknown. | H§6, H§11 | T18, T24 | FE | L3 |
| UI-113 | Reduction versus baseline MUST be displayed only when measured, together with the baseline definition. | H§11, H§12 | T18 | FE | L3 |
| UI-114 | Fact revisions MUST show provenance and superseded status, and invalidation reasons. | H§6, H§11 | T10, T18 | FE | L3 |

### 8.10 UI-M10 Evaluation Lab (`/evaluations`)

**Purpose.** Datasets and versions, offline and shadow runs, baseline versus candidate business outcomes, deterministic graders, pass, fail and inconclusive cases, failure diff, activation manifest and approve or revalidate actions, reviewed feedback.

**Layout.** Tabs: Datasets, Runs, Report, Feedback. The report shows the summary (counts, denominators), case table, failure diff and the activation manifest panel.

**Components.** TanStack Table, diff view, Recharts with table alternative, dialog.

**Data sources.**

| Panel | Endpoint |
|---|---|
| Datasets | `GET /v1/eval-datasets` |
| Run report | `GET /v1/eval-runs/{id}` |
| Activations | `GET /v1/activations` |
| Feedback | `GET /v1/feedback` |

**Interactions.**

| Control | API call |
|---|---|
| Create dataset version | `POST /v1/eval-datasets` |
| Start evaluation | `POST /v1/eval-runs` (202) |
| Publish activation from a report | `POST /v1/activations` (confirmation, not optimistic) |
| Revoke activation | `POST /v1/activations/{id}/revoke` |
| Review feedback | `POST /v1/feedback/{id}/review` |
| Submit feedback | `POST /v1/feedback` |
| List eval runs | No list endpoint in H§10 (OI-UI-01). Runs are reached from the dataset or a stored ID. |

**States beyond section 5.** INCONCLUSIVE is a first-class result distinct from pass and fail. Reports show sample count, configuration hash, baseline quality caveats and "what was not tested". Stale evidence blocks the activation action, shows the stale reason and a revalidation path.

**Keyboard and screen reader.** Case table with sort and filter. The result icon has text. Manifest hash fields are monospace with copy buttons that have names.

**P0 minimum slice.** Dataset list, start run, report with case table, activation panel, feedback review. **Later.** Replay UI (P1), judge calibration views.

| ID | Requirement (MUST/SHOULD) | Source H§ | Verification (T-ids) | Owner role | Tier |
|---|---|---|---|---|---|
| UI-115 | The report MUST show real measurements with sample count, denominator, configuration hash and baseline caveats. | H§11, H§12 | T23, T27 | FE | L1 |
| UI-116 | PASS, FAIL and INCONCLUSIVE MUST be visually and textually distinct. | H§12 | T23, T27 | FE | L1 |
| UI-117 | The activation action MUST be disabled with a reason when evidence is stale, incomplete or has a critical failed or unknown check. | H§12 | T17, T23 | FE | L2 |
| UI-118 | Feedback MUST NOT enter a dataset until reviewed and sanitized. The UI MUST NOT offer retraining or prompt-change actions. | H§4 RF-08 | T23 | FE | L3 |
| UI-119 | The Evaluation Lab MUST NOT expose holdout data to ordinary run contexts or editors. | H§12 | T23 | FE | L1 |

### 8.11 UI-M11 Operations (`/operations`)

**Purpose.** Health, queues, rates, throughput, p50 and p95, errors, token and cost trends, circuit states, resource limits and recovery status, incident and runbook links.

**Layout.** Health grid, charts (rates, latency percentiles, errors, tokens and cost), circuit breaker table, recovery status list, links.

**Components.** Recharts with table alternatives, status badges, TanStack Table.

**Data sources.** `GET /v1/operations` (measured metrics and health), `GET /health/ready` (readiness, no secrets), `GET /v1/audit` for incident context where authorized.

**Interactions.** Time-window selector (client parameter on `GET /v1/operations`, parameter name not fixed, OI-UI-04). Refresh. No mutations.

**States beyond section 5.** Missing metrics are "Unknown" or "Unavailable". No invented SLOs and no uptime claim. Every chart shows window, sample size and the measurement environment when provided. Sensitive host information is not shown publicly. Incident and runbook links go to Documentation (UI-M12) pages.

**Keyboard and screen reader.** Chart alternatives as tables. Status text for circuits.

**P0 minimum slice.** Health and readiness, error rates, p50 and p95 where measured, queue depth, circuit states, recovery status. **Later.** Token and cost trends beyond what the API provides, alerts.

| ID | Requirement (MUST/SHOULD) | Source H§ | Verification (T-ids) | Owner role | Tier |
|---|---|---|---|---|---|
| UI-120 | Metrics MUST show window, sample size and timestamp, and MUST show unknown or unavailable explicitly. | H§11, H§13 | T24, T27 | FE | L3 |
| UI-121 | The page MUST NOT display an SLO, availability percentage or capacity claim that the API does not supply as a measurement. | H§11, H§15 | T24, T27 | FE | L3 |
| UI-122 | The page MUST NOT show sensitive host or deployment details beyond what the authorized operations endpoint returns. | H§11 | T22 | FE | L3 |

### 8.12 UI-M12 Documentation (`/docs`)

**Purpose.** Quickstart, API and OpenAPI reference, connector onboarding, workflow lifecycle, architecture, limitations, troubleshooting and learning path.

**Layout.** Left table of contents, article area, search over docs titles (client-side over the static docs index).

**Components.** Sanitized markdown renderer, code blocks, link list.

**Data sources.** Static docs shipped with the frontend. The OpenAPI reference is the generated spec file. No tenant data. No API call is required.

**Interactions.** Navigate, search the static index, copy code blocks. No mutation.

**States beyond section 5.** Static content loads from the build. A missing page shows 404. Content states known limitations and unimplemented features in prose, not as interactive controls.

**Keyboard and screen reader.** Heading hierarchy, landmark navigation, skip link, code blocks focusable for scrolling.

**P0 minimum slice.** Quickstart, API reference, connector onboarding, lifecycle, architecture summary, limitations, troubleshooting. **Later.** Learning path expansion.

| ID | Requirement (MUST/SHOULD) | Source H§ | Verification (T-ids) | Owner role | Tier |
|---|---|---|---|---|---|
| UI-123 | Docs MUST be public-safe static content and MUST NOT contain secrets, employer data or deployment-private configuration. | H§11 | T28, T27 | FE | L3 |
| UI-124 | Docs MUST describe limitations and unimplemented features in text. Future features MUST NOT appear as interactive controls. | H§11 | T27 | FE | L3 |
| UI-125 | Markdown MUST be sanitized. | H§9 | T22 | FE | L3 |

### 8.13 UI-M13 Settings (`/settings`)

**Purpose.** Workspace membership (authorized admin), preferences, identity and logout, configured retention and quotas, audit export controls.

**Layout.** Tabs: Profile and preferences, Members, Retention and quotas, Audit export.

**Components.** Forms, TanStack Table, dialogs.

**Data sources.**

| Panel | Endpoint |
|---|---|
| Identity | `GET /v1/me` |
| Workspaces | `GET /v1/workspaces` |
| Members | `GET /v1/memberships`, `GET /v1/grants` |
| Retention and quotas | `GET /v1/workspace-settings` |
| Audit export | `POST /v1/audit/exports` |

**Interactions.**

| Control | API call |
|---|---|
| Theme preference | Local only, no API |
| Add or revoke member | `POST /v1/memberships`, `PATCH /v1/memberships/{id}` |
| Change retention or quota | `PATCH /v1/workspace-settings` with expected revision (If-Match or field) |
| Request audit export | `POST /v1/audit/exports` (202) |
| Logout | Client purge (UI-35). The server logout endpoint is not listed in H§10 (OI-UI-02). |

**States beyond section 5.** Members and retention tabs are shown only to authorized admins. Changes are versioned and audited. Destructive actions require confirmation. A 409 or 412 on settings triggers UI-39.

**Keyboard and screen reader.** Form labels, error association, confirmation dialogs with focus management.

**P0 minimum slice.** Identity, theme, members list and revoke, retention and quota view and edit, audit export request. **Later.** SSO and SCIM lifecycle (P2).

| ID | Requirement (MUST/SHOULD) | Source H§ | Verification (T-ids) | Owner role | Tier |
|---|---|---|---|---|---|
| UI-126 | Admin tabs MUST be absent or disabled for users without the grant, with the reason. | H§11 | T06, T27 | FE | L3 |
| UI-127 | Retention, quota and membership changes MUST send the expected revision, be shown as pending until committed, and MUST NOT be optimistic. | H§10, H§11 | T20, T27 | FE | L3 |
| UI-128 | Preferences stored locally MUST NOT contain secrets or tenant data. | H§11 | T22, T27 | FE | L3 |
| UI-129 | A destructive action MUST require a confirmation dialog naming the target and effect. | H§11 | T27 | FE | L3 |

## 9. Accessibility targets

WCAG 2.2 AA is the target. This document does not claim certification. Automated checks find only part of the issues, so the plan includes manual keyboard and screen reader passes.

| ID | Requirement (MUST/SHOULD) | Source H§ | Verification (T-ids) | Owner role | Tier |
|---|---|---|---|---|---|
| UI-130 | All functionality MUST be operable by keyboard with a logical focus order, visible focus, and focus restoration after dialogs and drawers close. | H§11 | T27 | FE | L1 |
| UI-131 | Dialogs MUST trap focus, have an accessible name and close on Escape. | H§11 | T27 | FE | L1 |
| UI-132 | Form controls MUST have programmatic labels. Errors MUST be associated with fields and announced. | H§11 | T27 | FE | L1 |
| UI-133 | The graph MUST have an accessible list alternative with identical information (UI-67). | H§11 | T27 | FE | L1 |
| UI-134 | Status changes MUST be announced through polite live regions with rate limiting. The token stream MUST NOT be announced. | H§11 | T27 | FE | L3 |
| UI-135 | The UI MUST support 200% zoom and text spacing without loss of content, and MUST reflow at 360 px without horizontal scrolling of page content (data tables may scroll within a labelled region). | H§11 | T27 | FE | L3 |
| UI-136 | The UI MUST not use a time limit that cannot be extended. Session expiry MUST warn where the API provides a time. | H§11 | T27, T22 | FE | L3 |

## 10. Responsive behaviour and performance

| Breakpoint | Layout |
|---|---|
| 360 px (mobile) | Single column, drawer sidebar, stacked cards, list view for the graph, full-screen inspector |
| 768 px (tablet) | Collapsed sidebar rail, single main pane, inspector as an overlay panel |
| 1440 px (desktop) | Sidebar, main content and resizable inspector split panes |

Performance budgets are targets from H§15, not benchmarks. They are measured under documented conditions in T27 and T24 with hardware, cold and warm cache, and sample count.

| ID | Requirement (MUST/SHOULD) | Source H§ | Verification (T-ids) | Owner role | Tier |
|---|---|---|---|---|---|
| UI-137 | Layouts MUST be verified at 360, 768 and 1440 px. | H§11 | T27 | FE | L3 |
| UI-138 | The initial compressed JavaScript SHOULD be at most 300 KB where feasible, with the graph and chart modules lazy loaded. | H§15 | T27 | FE | L3 |
| UI-139 | LCP SHOULD be at most 2.5 s and INP SHOULD be at most 200 ms under the documented test conditions. Results MUST be reported as measured, including misses. | H§15 | T27, T24 | FE | L3 |
| UI-140 | The graph MUST remain interactive at the node cap set from measurement (OI-UI-05). Graph updates MUST be batched. | H§11 | T27 | FE | L3 |

## 11. Verification plan (Playwright and screenshots)

Playwright tests run against the real API and a real, isolated test stack. They do not use mocked responses for success paths. Fixture data is created through the public API or from `tests/fixtures`, with synthetic labelled data. Screenshots are compared per menu at 360, 768 and 1440 px in light and dark themes, with timestamps and IDs masked. Axe or an equivalent scan runs on each route, followed by a manual keyboard pass for the flows below. A skipped test is reported as skipped, not as passed (H§14). A flow for a menu or control above the declared release level runs only when that tier is built.

| Menu | Playwright flows | Screenshot states | Test IDs |
|---|---|---|---|
| UI-M01 Overview | Load with data; load empty tenant (quick start); API 503 error state; drill into a run | Populated, empty, error, offline | T27, T24 |
| UI-M02 Mission Control | Open a run; graph and list parity; refresh restores run; disconnect and reconnect with replay; forced gap resnapshot; duplicate and out-of-order events; expired auth; pause and cancel pending versus applied; pending approval node and review drawer; tenant switch purge | Live, reconnecting, stale, awaiting approval, outcome unknown, mobile list | T20, T27, T14, T09 |
| UI-M03 Workflow Studio | Create draft; server validation error; publish; concurrent edit 409 or 412; compare revisions; run buttons disabled when ineligible | Draft, published, validation errors, conflict | T27, T10, T21 |
| UI-M04 Forge Registry | Add connector with secret reference; secret value rejected; validate 202 then result; separate lifecycle and health badges; absent revoke or enable control | List, detail, validation fail, unavailable control | T27, T21, T22 |
| UI-M05 Agent Profiles | List and inspect; create new version; no in-place edit | List, detail, version history | T27 |
| UI-M06 Governance Center | Policy diff; hard deny statement; grant list; publish and revoke activation with confirmation; 403 for non-admin | Diff, confirm dialog, 403 | T27, T17, T06 |
| UI-M07 Approval Inbox | Approve by an independent reviewer; requester has no controls; stale decision 409 or 412 refetch; expired approval; no optimistic success; focus restoration | Pending, conflict, expired, requester read-only | T09, T20, T27 |
| UI-M08 Run Explorer | Filter and paginate; open run; reconcile an unknown outcome; artifact download through the API; audit export pending then ready | List, detail, unknown outcome | T27, T12, T20 |
| UI-M09 Context Inspector | Budget composition; unknown shown as unknown; no raw prompt | Populated, unknown values | T18, T27 |
| UI-M10 Evaluation Lab | Start run; INCONCLUSIVE case; stale evidence blocks activation; feedback review | Report, inconclusive, stale | T23, T27, T17 |
| UI-M11 Operations | Health and charts with table alternatives; missing metrics shown as unknown | Populated, unknown, error | T24, T27 |
| UI-M12 Documentation | Navigate pages; search; no secrets in content | Article, 404 | T27, T28 |
| UI-M13 Settings | Member revoke; quota change with revision conflict; audit export 202; logout purge; no secret in storage | Members, conflict, signed-out | T27, T20, T22 |

| ID | Requirement (MUST/SHOULD) | Source H§ | Verification (T-ids) | Owner role | Tier |
|---|---|---|---|---|---|
| UI-141 | A Playwright suite MUST cover the flows above against the real API. | H§11, H§14 | T27, T20 | QA-SRE | L3 |
| UI-142 | A screenshot comparison MUST cover each menu at 360, 768 and 1440 px in light and dark themes. | H§11 | T27 | QA-SRE | L3 |
| UI-143 | A browser test MUST assert that no secret, token or tenant data is in local storage, session storage, URLs or network responses. | H§11 | T27, T22 | QA-SRE | L1 |
| UI-144 | A browser test MUST cover SSE refresh, disconnect, gap, duplicate, out-of-order and expired auth, and MUST assert that no optimistic approval success is shown. | H§14 | T20 | QA-SRE | L2 |
| UI-145 | A browser test MUST assert that a tenant switch purges caches, graph, evidence and pending actions before new data loads. | H§11 | T20, T06 | QA-SRE | L1 |

## 12. Open issues for review

Blocks = the first release level the issue blocks. The dated decision register is in TASKS.md (D-A16). No Round A decision closes an item in this list. D-A08 narrows OI-UI-02.

| ID | H§ reference | Issue | Blocks |
|---|---|---|---|
| OI-UI-01 | H§10 vs H§11 | H§11 menus need actions that have no H§10 endpoint: connector revoke and capability enable (Forge Registry), model compatibility test (Agent Profiles), policy outcome preview (Governance), explicit contract validate call (Studio), eval run list (Evaluation Lab), run steps list for graph derivation (only `/actions` is listed). H§10 says the UI action must then be absent or unavailable. This spec follows that, but the owner should confirm whether the endpoints will be added for P0. | L3 |
| OI-UI-02 | H§10, H§9 | D-A08 fixes the session model (same-origin HttpOnly cookie with a CSRF token). No endpoint is listed for logout, workspace selection after `GET /v1/workspaces`, or CSRF token retrieval, so the UI behaviour for each is still unspecified. | L1 |
| OI-UI-03 | H§10 | SSE exists per run only. There is no tenant-wide stream. Overview and Approval Inbox therefore poll. The polling interval is not specified and would need measurement. | L3 |
| OI-UI-04 | H§10, H§11 | Filter and sort query parameter names for runs, approvals, audit and the operations time window are not specified. | L3 |
| OI-UI-05 | H§11 | The handoff requires a graph cap but gives no number. This spec leaves the cap to measurement in T27. | L3 |
| OI-UI-06 | H§11 vs H§10 | H§11 shows "search" in the top bar. No search endpoint is defined. This spec limits search and the palette to navigation plus existing list endpoints (UI-27). | L3 |
| OI-UI-07 | H§11 vs H§5 | H§11 lists "pause/resume/cancel/replan and safe clarification" for Mission Control. H§5 adds `revise_goal`, `revoke_capability` and `adjust_budget`. This spec exposes them where implemented, which makes P0 coverage of these three commands a decision for the owner. | L2 |
| OI-UI-08 | H§11 | "Active run status" in the sidebar has no defined source when several runs are active. This spec shows the most recently opened or started run of the current user (not defined in the handoff). | L3 |
| OI-UI-09 | H§11 vs H§9 | H§11 says Documentation is "public safe static docs". H§9 says production requires configured IdP. Whether `/docs` is reachable before sign-in is not stated. | L3 |
| OI-UI-10 | H§1 vs H§11 | Whether the review drawer for an approval can be started from Mission Control for a user who is both an operator and a reviewer on different runs depends on the maker/checker rule (H§9) applied per action. The API must expose "can decide" per approval. | L2 |
| OI-UI-11 | H§4 RF-06 | H§4 says "UI exposes uncertain outcome and reconciliation actions". The roles allowed to reconcile are not defined (PRD OI-PRD-03). | L2 |

## 13. Cross-references

- [README.md](README.md): UI-M01..UI-M13 menu IDs and routes, INV-01..INV-20.
- [PRD.md](PRD.md): PRD-G-10 (UI goal), PRD-NG-16 (no drag-and-drop execution editor), PRD-NG-19 (no fake controls), section 9.0 (release ladder and tiers).
- [FRD.md](FRD.md): RF-05 (runs, events), RF-06 (approvals), RF-04 (activation), RF-08 (evaluation), RF-09 (administration).
- API_CONTRACTS.md: endpoint shapes, error codes, 409 versus 412 rule, event schema.
- SECURITY.md: CSP, CSRF, cookie and session rules, permission matrix.
- LLD.md and AGENT_HARNESS.md: run and action state machines, steering semantics.
- CONTEXT_ENGINE.md: context metadata fields shown in UI-M09.
- EVALUATION_SPEC.md: report fields shown in UI-M10.
- SRD.md: performance and observability targets.
- TEST_STRATEGY.md: T20, T27 and the other test IDs cited here.
- ADR.md: ADR-01 (frontend stack).
