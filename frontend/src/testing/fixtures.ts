// DEV AND TEST ONLY. Synthetic values for unit tests. Production code must never import this
// module: ESLint (no-restricted-imports), src/testing/boundary.test.ts and scripts/check-dist.mjs enforce it.
export const FIXTURE_MARKER = "RF_TEST_FIXTURE_DO_NOT_SHIP";

export const syntheticScope = { tenantId: "tenant-synthetic", principalId: "principal-synthetic" } as const;

export const syntheticProblemBody = {
  code: "RATE_LIMITED",
  message: "internal detail that must not be shown",
  request_id: "req-synthetic-0001",
  retryable: true,
} as const;
