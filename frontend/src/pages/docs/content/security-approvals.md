### 5. Identity

| ID | Requirement | Source (H§) | Verification | Owner role | INV | Tier |
|---|---|---|---|---|---|---|
| SEC-01 | API bearer tokens MUST be validated for signature, issuer, audience, expiration, not-before when present, and an allowed algorithm list. `none` and unlisted algorithms MUST be rejected. Signing key rotation MUST be supported through key-set refresh with bounded cache time and a refresh limit. | H§9 identity | T22 | Security | INV-04 | L1 |
| SEC-02 | The production profile MUST require a configured identity provider and MUST fail startup, not fall back, when it is missing. | H§9 identity, H§15 | T02, T26 | Backend | INV-20 | L1 |
| SEC-03 | The browser session MUST be same-origin, backed by a verified identity, with cookies marked Secure, HttpOnly and SameSite, with idle and absolute lifetimes, server-side invalidation on logout and revocation. | H§9 | T22 | Backend | INV-04 | L1 |
| SEC-04 | State-changing browser requests MUST carry CSRF protection and pass Origin or Referer checks. Bearer-token API calls without cookies are exempt from CSRF but MUST still be authenticated. | H§9 | T22 | Backend | INV-04 | L1 |
| SEC-05 | CORS MUST allow only configured origins and MUST NOT use a wildcard with credentials. | H§9 | T22 | Backend | INV-04 | L1 |
| SEC-06 | Demo accounts MUST be demo-profile only, created through environment or admin setup outside source code, with separate operator and reviewer credentials. There MUST NOT be a hardcoded, default or shared privileged identity, root token or persona header. | H§1, H§9 | T02, T09, T26 | Security | INV-20 | L1 |
| SEC-07 | No shared root token, provider key or bearer token MUST reach frontend code, localStorage or URLs. SSE for browsers MUST use the session cookie, not a token in the URL. | H§9, H§10 | T22, T27 | Security | INV-11 | L1 |
| SEC-08 | Service accounts MUST be scoped to tenant, resource and action, and MUST be rotatable and revocable. | H§9 | T22, T28 | Security | INV-04 | L1 |
| SEC-09 | Session and grant revocation MUST be enforced before each sensitive read and before dispatch. | H§9 | T09, T14, T17 | Backend | INV-04 | L1 |
| SEC-10 | The API MUST return 401, 403 or a scoped 404 to avoid resource discovery, with sanitized error codes only. Attempted privileged changes MUST be audited without leaking data. | H§9, H§10 | T06, T22 | Backend | INV-18 | L1 |
| SEC-90 | Dev and demo MUST use the Dex OIDC provider with static users whose bcrypt hashes come from an environment-provided config file created by an admin script, with separate operator, reviewer and admin accounts and no default password in the repository. The backend MUST validate ID tokens through JWKS (issuer, audience, expiry, algorithm allowlist) and issue a same-origin HttpOnly session cookie with a CSRF token. Production MUST configure an OIDC provider. | H§9, D-A08, ADR-19 | T09, T22, T26 | Security | INV-04, INV-20 | L1 |

Notes: the browser session store, lifetimes and token formats are not specified in the handoff. The
choices (server-side session table or signed cookie) are for HLD and DATA_MODEL. See Open issues.

Identity specifics (D-A08, ADR-19). Dev and demo use the Dex OIDC provider (Apache-2.0) with static
users. Their bcrypt hashes come from a config file provided through the environment and created by an
admin script. Operator, reviewer and admin are separate accounts. No default password is committed.
Production configures any OIDC provider. The backend validates ID tokens through JWKS with issuer,
audience, expiry and an algorithm allowlist (SEC-01), and issues a same-origin HttpOnly session cookie
with a CSRF token (SEC-03, SEC-04). The browser reaches Dex only through the reverse proxy. Static users
mean there is no self-registration, password reset or lockout in the demo. It is not a user-management
product.

### 6. Authorization model

Roles from H§1: integration engineer, workflow owner, operator, independent reviewer, security
administrator, auditor, platform operator, service account. Roles are configurable. Permissions are
scoped to tenant, resource and action. A role never replaces a resource check (H§1).

Decision inputs for every request: authenticated principal, tenant (from identity and permitted
workspace), role, grants for the resource and action, resource state, and for dispatch the full policy
inputs in section 7. Result: allow, deny or approval required.

| ID | Requirement | Source (H§) | Verification | Owner role | INV | Tier |
|---|---|---|---|---|---|---|
| SEC-11 | Authorization MUST be role plus tenant, resource and action grants. Role membership alone MUST NOT allow access to a resource. | H§1, H§9 | T06, T09 | Backend | INV-04, INV-18 | L1 |
| SEC-12 | The tenant MUST come from authenticated identity and permitted workspace. A tenant ID in a request body MUST NOT be trusted. | H§7, H§10 | T06 | Backend | INV-18 | L1 |
| SEC-13 | Every ID-bearing route, including SSE, artifacts and exports, MUST authorize that object explicitly. | H§9 | T06, T20 | Backend | INV-18 | L1 |
| SEC-14 | Protected tables MUST use RLS with an application role that is not owner and has no bypass. FORCE RLS where appropriate. Tenant context MUST be transaction-local through the pool and reset. Composite tenant foreign keys MUST be used. Migration, application and backup roles MUST be separate. | H§7 | T06, T26 | Backend | INV-18 | L1 |
| SEC-15 | Authorization MUST be rechecked immediately before dispatch against current membership, grants, policy, activation, approval and resource version. | H§7, H§9 | T09, T14, T17 | Backend | INV-04 | L2 |
| SEC-16 | Each SSE stream MUST be authenticated, recheck membership and revocation periodically, and close on expiry. | H§10 | T20 | Backend | INV-18 | L1 |
| SEC-17 | Approval, activation, evaluation and operational health endpoints MUST each have distinct capabilities. Detailed health MUST be restricted. | H§9, H§10 | T06, T22 | Security | INV-04 | L2 |
| SEC-18 | Search and the command palette MUST list only resources the principal may access in the current tenant. | H§11 | T06, T27 | Frontend | INV-18 | L3 |

### 7. Policy semantics

Policy is deterministic code evaluated by the server (INV-04). The model has no write path to it.

- Default deny. Anything not explicitly allowed is denied. Unknown capability, unconfigured capability,
  unknown data class and unapproved external provider are denied (H§4 RF-01, H§9).
- Hard deny wins over allow and over approval. An approver cannot override a hard deny (H§9).
- Inputs (H§9): membership, action, resource, purpose, capability version, allowed destination, data
  classification, risk, budgets, activation, approval.
- Output: allow, deny or approval required, with rule IDs and policy version. Both are recorded.
- Policy revisions are immutable. Each update records an audit diff and bumps the revocation epoch.
  Approvals and activations carry the epoch they were made under.
- No LLM-generated policy is applied automatically. A model may propose text for human review. A human
  with the policy capability applies it through the versioned admin API.
- Activation allows a bounded workflow with a specific capability set. It does not allow unrestricted
  tool execution and it does not replace approval of an individual action (H§4 RF-04, H§9).
- High-risk actions are not supported in the demo (H§9).
- Governance preview shows what policy would do. It is not an authorization (H§11).

| ID | Requirement | Source (H§) | Verification | Owner role | INV | Tier |
|---|---|---|---|---|---|---|
| SEC-19 | Policy MUST default to deny. | H§9 | T07, T09 | Security | INV-04 | L1 |
| SEC-20 | A hard deny MUST win over allow and approval, and approvers MUST NOT be able to override it. | H§9 | T09 | Security | INV-04 | L2 |
| SEC-21 | Policy evaluation MUST cover membership, action, resource, purpose, capability version, destination, data classification, risk, budgets, activation and approval. | H§9 | T09, T17 | Security | INV-04 | L1 |
| SEC-22 | Policy updates MUST create an immutable revision, an audit diff and a revocation epoch increment. | H§9 | T17 | Security | INV-04, INV-15 | L1 |
| SEC-23 | LLM-authored policy MUST NOT auto-apply. Model output MUST NOT change policy. | H§5, H§9 | T04, T07 | Security | INV-01, INV-04 | L1 |
| SEC-24 | Activation MUST allow only the scoped workflow and capability set, and MUST NOT replace per-action approval. | H§4, H§9, H§12 | T09, T17 | Security | INV-15 | L2 |
| SEC-25 | A policy preview MUST NOT authorize anything. | H§11 | T27 | Frontend | INV-04 | L3 |

### 8. Approval security

| ID | Requirement | Source (H§) | Verification | Owner role | INV | Tier |
|---|---|---|---|---|---|---|
| SEC-26 | An approval MUST bind a canonical action hash computed by deterministic canonical serialization with explicit types over the exact operation, destination, normalized material arguments, tenant, resource versions and expiry. | H§7, H§9 | T09 | Security | INV-09 | L2 |
| SEC-27 | Maker and checker MUST be separate for consequential demo writes. Self-approval MUST be rejected. The reviewer MUST be independent of the requester. | H§1, H§9 | T09 | Security | INV-09 | L2 |
| SEC-28 | The reviewer MUST see all material fields through an authorized view. Redaction MUST NOT hide what is being approved. If a material field cannot be safely shown, the request MUST be rejected. | H§9 | T09, T27 | Security | INV-09 | L2 |
| SEC-29 | Approval decisions MUST carry an expected revision. Consumption and revocation MUST be atomic. Stale, expired, revoked and replayed approvals MUST NOT dispatch. | H§7, H§9 | T09, T10 | Backend | INV-09, INV-10 | L2 |
| SEC-30 | Dispatch MUST recompute the action hash and compare it to the approved hash and current resource versions. | H§7 | T09 | Backend | INV-10 | L2 |
| SEC-31 | An approval MUST bind secret references, not secret values. | H§9 | T09, T22 | Security | INV-11 | L2 |
| SEC-32 | A reconciliation action MUST NOT assert success without evidence. Manual attestation MUST be recorded separately from a verified receipt. | H§9 | T12 | Backend | INV-12 | L2 |

Reuse of a consumed approval is allowed only for a fresh retry of the same logical action when the
exact action, dependencies and validity still hold (H§7). Otherwise a new approval is required.

Note on scope: H§9 requires maker and checker "for consequential demo writes". This document applies
the same default to any consequential write and treats relaxation as a policy decision that needs an
ADR (see Open issues).

### 12. Browser security

| ID | Requirement | Source (H§) | Verification | Owner role | INV | Tier |
|---|---|---|---|---|---|---|
| SEC-55 | The console MUST be served with a strict Content-Security-Policy that disallows inline script and `eval`, restricts script, style, connect, image and frame sources to the same origin or explicit allowlist, and reports violations. | H§9 | T22, T27 | Frontend | INV-04 | L1 |
| SEC-56 | The console MUST forbid framing by other origins through CSP `frame-ancestors` and `X-Frame-Options`. | H§9 | T22 | Frontend | INV-04 | L1 |
| SEC-57 | Production MUST use TLS and send HSTS. HTTP MUST redirect to HTTPS. | H§9 | T22, T26 | Backend | INV-11 | L1 |
| SEC-58 | Output MUST be escaped. Raw HTML MUST NOT be rendered. Markdown MUST be sanitized. | H§9 | T22, T27 | Frontend | INV-04 | L1 |
| SEC-59 | The console MUST send `X-Content-Type-Options: nosniff`, a restrictive `Referrer-Policy`, a restrictive `Permissions-Policy`, and `Cache-Control: no-store` on authenticated and sensitive responses. No secrets MUST be in JS bundles, localStorage or sessionStorage. | H§9, H§11 | T22, T27 | Frontend | INV-11 | L1 |
| SEC-60 | Artifact download MUST authorize per request, use a safe content type and disposition, enforce size limits, and MUST NOT expose storage URLs. | H§10, H§13 | T06, T22 | Backend | INV-18 | L1 |
| SEC-97 | The reverse proxy (Caddy) MUST terminate TLS, send HSTS and the CSP headers, and have response buffering off for SSE. | H§9, H§10, D-A09 | T22, T20, T26 | Backend | INV-11 | L1 |


_Source: docs/SECURITY.md._
