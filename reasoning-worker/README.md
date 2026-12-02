# RelayForge Pi gateway (reasoning-worker)

The gateway accepts one sanitized context envelope from the trusted worker and returns one structured proposal or
one typed failure (API-G-02, `contracts/openapi-gateway.json`). It proposes only. It has no tools, no connectors, no
database access and no enterprise credentials (ADR-03, INV-01).

## Provider adapter

The adapter (`src/provider.ts`) uses the lower-level model API of
[`@earendil-works/pi-ai`](https://www.npmjs.com/package/@earendil-works/pi-ai), pinned exactly at `1.7.0`.

- No tool definitions are sent. A provider answer that contains a tool call is `MODEL_OUTPUT_INVALID`.
- Library retries are off (`maxRetries: 0`). A retry is a workflow decision that reserves its own budget (D-A10).
- Usage is copied from the provider response. A count the provider did not report stays `UNKNOWN`. The gateway
  never estimates tokens. Cost is always `UNKNOWN` because the provider response carries no price.
- The model output is parsed strictly (`src/proposal.ts`): one JSON object, unknown fields rejected, identity
  fields bound from the request, capability id and version checked against the allowed set. Nothing is repaired.
  The backend parses the proposal again (`domain/proposal.py`) and is the authority.

Failure codes returned with HTTP 200 and `status: FAILED`:

| Code | Meaning |
| --- | --- |
| `MODEL_UNAVAILABLE` | No provider credential, or the configured provider and model are not in the catalog on the permitted host. |
| `PROVIDER_ERROR` | The provider answered with an error, or egress was refused. |
| `MODEL_TIMEOUT` | The provider did not answer within the request deadline. |
| `MODEL_RATE_LIMITED` | The provider rate limited the call. |
| `MODEL_OUTPUT_INVALID` | The answer is not a valid proposal (schema violation). |

`CONTEXT_BUDGET_EXCEEDED` is decided by the worker before a call. The gateway never makes a call that the worker
did not reserve budget for.

## Configuration

| Variable | Required | Notes |
| --- | --- | --- |
| `GATEWAY_TOKEN_SECRET_FILE` | yes | HS256 signing secret, 32 bytes or more (SEC-91). |
| `GATEWAY_TOKEN_SECRET_PREVIOUS_FILE` | no | Previous secret during rotation. |
| `GATEWAY_ALLOWED_SUBJECTS` | yes | Comma separated worker service identities. |
| `MODEL_PROVIDER_KEY_FILE` | no | Provider credential file. Absent means every request is `MODEL_UNAVAILABLE`. |
| `MODEL_PROVIDER`, `MODEL_ID` | with a key | Taken from the model profile. |
| `MODEL_ALLOWED_HOST` | with a key | The only host the in-process egress guard lets the adapter call. |
| `HTTPS_PROXY`, `NODE_USE_ENV_PROXY=1` | with a key | The egress proxy. Node.js uses `HTTPS_PROXY` for `fetch` only with `NODE_USE_ENV_PROXY=1`, and only from Node 22.21.0 (or 24.5.0). On an older runtime the gateway refuses to start with a key, because the proxy would be bypassed silently. |

The key is read from a file and is never part of the settings object, a log line or a response.

## Replay cache limits (SEC-91)

Each accepted service token id (`jti`) is remembered until the token expires (at most 60 s), so a captured token
cannot be replayed.

- Expired entries are removed before a request is refused for capacity, also when tokens with different
  lifetimes arrive out of expiry order.
- An unexpired id is never evicted. When `GATEWAY_REPLAY_CACHE_CAPACITY` unexpired ids are held, a new token is
  refused with HTTP 503 `OVERLOADED` and `retry-after`. The server-side reason is `REPLAY_CACHE_FULL`, distinct
  from a replay (401).
- The cache is per process and per replica. It is not shared. With N gateway replicas behind a load balancer, one
  token can be accepted once by each replica within its 60 s lifetime. The token is still bound to the audience,
  the operation and an allowed worker subject, and the transport is the internal network only. A deployment that
  needs single-use across replicas must add a shared store or route by token id. This is a documented
  limitation, not handled in code.

## Checks

```sh
npm ci
npm run typecheck
CI=1 npm test        # `npm test` without CI starts vitest in watch mode
npm run build
npm audit --omit=dev
```

`test/wire-server.ts` is a local HTTP server that speaks the provider wire format. It exists in test code only
and is not part of the build. Tests with it prove the adapter's protocol handling, not a live provider.
Live provider verification runs only in the trusted `ci-eval` workflow with the `model-eval` environment.
