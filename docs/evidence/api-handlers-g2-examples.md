# Real responses of the second handler group

Each body below was returned by the real ASGI application over HTTP against PostgreSQL by
`tests/integration/api/test_*.py` and validated against its schema in `contracts/openapi.json`. The data is
synthetic. Regenerate them with `RF_EXAMPLE_DIR=<dir> pytest tests/integration/api`.

## A. Model profiles and prompt versions

### API-031 `POST /v1/model-profiles` (201)

```json
{
  "allowed_destination_class": "CONFIDENTIAL",
  "author": "32b3141c-c80d-4f21-afed-686530f02863",
  "capabilities": {
    "cached_tokens": true,
    "structured_output": true
  },
  "context_limit_tokens": 200000,
  "cost": {
    "currency": "USD",
    "input_per_mtok": "3",
    "output_per_mtok": "15",
    "state": "KNOWN"
  },
  "created_at": "2026-12-02T18:16:57.320861Z",
  "fallback_profile_id": null,
  "fingerprint": "cd3f76e81207aca64639c1e516db72a6b003d0f7740ac7652ea5d920576ec668",
  "id": "975e53a3-3b88-4897-9321-556bba358b4f",
  "lifecycle": "APPROVED",
  "max_output_tokens": 8192,
  "model_id": "claude-sonnet-test",
  "name": "planner-0b7ef69c",
  "provider": "anthropic",
  "region": "eu",
  "secret_ref": {
    "provider": "env",
    "ref": "MODEL_PLANNER_KEY"
  },
  "temperature": "0.2",
  "tokenizer_strategy": "estimate-v1",
  "version_no": 1
}
```

### API-033 `POST /v1/prompt-versions` (201)

```json
{
  "author": "2f60b5f0-0d42-457f-8557-e14585fa93a2",
  "created_at": "2026-12-02T18:16:57.601878Z",
  "fingerprint": "35c96e0d224a8ea7e5e0086e8df471cba38c622af4faf6972fd95fd0e72a995e",
  "id": "1ba2c153-5a69-4dcd-9384-c380c7150594",
  "lifecycle": "APPROVED",
  "name": "reconcile-prompt",
  "template_ref": "246fceb1-3447-4488-adfe-f15fd61426c7",
  "variables_schema": {
    "properties": {
      "period": {
        "type": "string"
      }
    },
    "type": "object"
  },
  "version_no": 1
}
```

## B. Run reads and reconciliation

### API-046 `GET /v1/runs/{id}/actions` (200)

```json
{
  "items": [
    {
      "attempts": [
        {
          "attempt_no": 1,
          "error_code": null,
          "finished_at": null,
          "retryable": null,
          "started_at": "2026-12-02T18:16:57.978482Z",
          "state": "CLAIMED"
        }
      ],
      "canonical_hash": "e996d519eaeea0d2e9e96919de1cb76aa0b3999e40d6c3c237c741ecca5a5041",
      "capability": {
        "id": "f5683e3b-4bea-44ef-884b-3438ae056067",
        "key": "orders.update",
        "version": 1
      },
      "created_at": "2026-12-02T18:16:57.978763Z",
      "desired_outcome": "update",
      "destination": "orders.update",
      "effect_class": "WRITE",
      "id": "caf419d4-1ed5-45c4-8ce4-aa58cad12fa8",
      "receipt": {
        "attested": false,
        "external_reference": null,
        "verification_state": "PENDING",
        "verified_at": null
      },
      "resolution_basis": null,
      "resource_versions": [],
      "revision": 1,
      "risk_class": "HIGH",
      "run_id": "f823b65a-6b11-4d6e-bce2-e77be01b6b91",
      "status": "AWAITING_APPROVAL",
      "status_reason": null,
      "step_id": "fb17c616-4d89-421c-bab7-343f69b6a739",
      "updated_at": "2026-12-02T18:16:57.978763Z"
    }
  ],
  "next_cursor": null
}
```

### API-047 `GET /v1/runs/{id}/context` (200, one envelope)

```json
{
  "envelopes": [
    {
      "budget": {
        "context_limit": 200000,
        "granted": {
          "evidence": 80000,
          "history": 10000
        },
        "output_reserve": 8192,
        "safety_margin": 2000,
        "working_input_limit": 189808
      },
      "composition": [
        {
          "estimated_tokens": 400,
          "item_count": 3,
          "kind": "TRUSTED_INSTRUCTIONS"
        },
        {
          "estimated_tokens": 120,
          "item_count": 1,
          "kind": "TASK_STATE"
        },
        {
          "estimated_tokens": 900,
          "item_count": 2,
          "kind": "EVIDENCE"
        }
      ],
      "created_at": "2026-12-02T18:16:58.187972Z",
      "dependency_revisions": [
        {
          "dep_id": "b1f7541e-48f3-4de4-9620-1a0bc8e719c8",
          "dep_type": "ENTITY",
          "revision_no": 3
        },
        {
          "dep_id": "5100be2e-aa50-4f1b-901c-585b03b1000c",
          "dep_type": "GOAL",
          "revision_no": 1
        }
      ],
      "dependency_vector_hash": "d677c3bbeb0ef3a99f6514fe579896845711ab0ec0516603274d4afa434b6c1a",
      "destination_class": "CONFIDENTIAL",
      "envelope_hash": "9b40e380330d3e90395e0ed81f2860720e9719bb71fa045a9a32a50c7b80e7fe",
      "envelope_id": "f70e50e1-d47d-4a55-86c1-b6bfa8009bf1",
      "estimated_input_tokens": 1420,
      "estimator": "estimate-v1",
      "fact_revisions": [
        {
          "entity_id": "b1f7541e-48f3-4de4-9620-1a0bc8e719c8",
          "provenance_ref": "C1",
          "revision_no": 3
        }
      ],
      "input_tokens": {
        "state": "ESTIMATED",
        "value": 1420
      },
      "invalidated_at": null,
      "invalidation_reason": null,
      "model_calls": [
        {
          "failure_code": null,
          "finished_at": "2026-12-02T18:16:58.194826Z",
          "id": "4abf2506-7e0b-4490-a38e-291481dc0336",
          "model_profile_id": "f31944d7-3d52-45e3-842a-c29cacaf45f7",
          "outcome": "PROPOSAL",
          "reserved_tokens": 9612,
          "started_at": "2026-12-02T18:16:58.194826Z",
          "usage": {
            "cost": {
              "amount": null,
              "currency": null,
              "state": "UNKNOWN"
            },
            "input_tokens": {
              "state": "ACTUAL",
              "value": 1388
            },
            "latency_ms": 840,
            "output_tokens": {
              "state": "UNKNOWN",
              "value": null
            }
          }
        }
      ],
      "notes": [
        {
          "code": "evidence_truncated",
          "detail": "shown 2 of 5; reason token_budget",
          "kind": "COMPACTION"
        },
        {
          "code": "fts",
          "detail": "result results; shown 2 of 5",
          "kind": "RETRIEVAL"
        }
      ],
      "plan_revision_no": 1,
      "sanitization": {
        "EMAIL_ADDRESS": 2,
        "PERSON": 4
      },
      "selected_capability_ids": [
        "4b385507-ae61-47b4-aadb-0241b55c52d9"
      ],
      "step_id": "a4709563-bcaf-47b1-bd85-9a31a193fa40",
      "token_budget": 200000
    }
  ],
  "run_id": "5100be2e-aa50-4f1b-901c-585b03b1000c",
  "step_id": null
}
```

### API-055 `POST /v1/actions/{id}/reconcile` (202)

```json
{
  "action_id": "3e9df3da-c741-4c0e-b8a6-96b4de7c7a1b",
  "created_at": "2026-12-02T18:16:58.518088Z",
  "id": "33dcc406-0c8d-41c4-b323-40be022cc6b0",
  "resolution": "VERIFY_NOW",
  "resolution_basis": null,
  "state": "PERSISTED"
}
```

## C. Artifacts and audit

### API-101 `POST /v1/artifacts` (201)

```json
{
  "byte_size": 25,
  "checksum_sha256": "ebf6321f21ecda2fa390ec756685b8919875be39af636b569926177bafedebc8",
  "content_type": "text/csv",
  "created_at": "2026-12-02T18:16:59.072636Z",
  "created_by": "88a42293-94fe-4010-bb2b-49d7ad254d98",
  "expires_at": "2027-01-01T18:16:59.074236Z",
  "id": "24321561-1936-4c18-aed0-ac865c73d7e5",
  "kind": "INPUT_FILE",
  "legal_hold": false,
  "original_name": "ledger.csv",
  "retention_class": "ret:artifact",
  "sensitivity": "INTERNAL",
  "source_run_id": null,
  "state": "ACTIVE"
}
```

### API-091 `POST /v1/audit/exports` (202)

```json
{
  "artifact_id": null,
  "created_at": "2026-12-02T18:17:00.590125Z",
  "error_code": null,
  "expires_at": "2026-12-09T18:17:00.590844Z",
  "filter": {
    "event_type": "test.alpha",
    "from": "2026-12-01T18:17:00.583472Z",
    "to": "2026-12-02T18:17:00.583472Z"
  },
  "format": "csv",
  "id": "c248475a-5262-407a-9e93-5b657e7fd223",
  "links": {
    "self": {
      "href": "/v1/audit/exports/c248475a-5262-407a-9e93-5b657e7fd223"
    }
  },
  "requested_by": "e4d80944-e405-4eeb-9cc7-6e5a7ac7e9bd",
  "revision": 1,
  "row_count": null,
  "state": "REQUESTED",
  "updated_at": "2026-12-02T18:17:00.590125Z"
}
```

## D. Administration

### API-112 `PATCH /v1/memberships/{id}` (200)

```json
{
  "created_at": "2026-12-02T18:17:01.264413Z",
  "granted_by": "370216db-593e-4e49-8ec9-f668e16e68f5",
  "id": "9bdc4e03-027d-4967-bd3e-4b54ffd0c260",
  "principal": {
    "display_name": null,
    "id": "23aed002-985a-482d-a409-b281e957405b",
    "kind": "HUMAN"
  },
  "reason": "left the team",
  "revision": 3,
  "revoked_at": "2026-12-02T18:17:01.341964Z",
  "revoked_by": "370216db-593e-4e49-8ec9-f668e16e68f5",
  "role_key": "integration_engineer",
  "status": "REVOKED",
  "updated_at": "2026-12-02T18:17:01.341964Z"
}
```

### API-116 `PATCH /v1/workspace-settings` (200)

```json
{
  "quotas": {
    "max_artifact_bytes_each": 1000,
    "max_artifact_bytes_total": 50000,
    "max_concurrent_runs": null,
    "max_runs_per_hour": 20
  },
  "retention_days": {
    "artifact": 30,
    "audit": 365
  },
  "revision": 2,
  "run_budget_ceilings": {
    "COST": "25.5",
    "TOKENS": "500000"
  },
  "updated_at": "2026-12-02T18:17:01.758294Z",
  "updated_by": "ace680d0-64df-42ac-8e6e-bac0f7c5c50e"
}
```

## E. Operations and feedback

### API-093 `GET /v1/operations` (200)

```json
{
  "connectors": [
    {
      "circuit_state": "CLOSED",
      "connector_revision_id": "08d567d2-379f-4be5-9d0b-b82fba229b75",
      "health_state": "healthy"
    }
  ],
  "freshness": {
    "computed_at": "2026-12-02T18:17:02.227970Z",
    "max_age_seconds": 0
  },
  "metrics": [
    {
      "name": "runs_created",
      "state": "MEASURED",
      "unit": "runs",
      "value": "1"
    },
    {
      "name": "runs_completed",
      "state": "MEASURED",
      "unit": "runs",
      "value": "0"
    },
    {
      "name": "runs_failed",
      "state": "MEASURED",
      "unit": "runs",
      "value": "1"
    },
    {
      "name": "runs_cancelled",
      "state": "MEASURED",
      "unit": "runs",
      "value": "0"
    },
    {
      "name": "run_failure_ratio",
      "state": "MEASURED",
      "unit": "ratio",
      "value": "1"
    },
    {
      "name": "model_calls",
      "state": "MEASURED",
      "unit": "calls",
      "value": "3"
    },
    {
      "name": "model_calls_failed",
      "state": "MEASURED",
      "unit": "calls",
      "value": "1"
    },
    {
      "name": "model_calls_usage_unknown",
      "state": "MEASURED",
      "unit": "calls",
      "value": "1"
    },
    {
      "name": "model_input_tokens_reported",
      "state": "MEASURED",
      "unit": "tokens",
      "value": "4000"
    },
    {
      "name": "model_output_tokens_reported",
      "state": "MEASURED",
      "unit": "tokens",
      "value": "2000"
    },
    {
      "name": "model_latency_p50",
      "state": "MEASURED",
      "unit": "ms",
      "value": "1000"
    },
    {
      "name": "model_latency_p95",
      "state": "MEASURED",
      "unit": "ms",
      "value": "1180"
    },
    {
      "name": "approvals_pending",
      "state": "MEASURED",
      "unit": "approvals",
      "value": "1"
    },
    {
      "name": "actions_outcome_unknown",
      "state": "MEASURED",
      "unit": "actions",
      "value": "0"
    }
  ],
  "queues": [
    {
      "depth": {
        "state": "UNKNOWN",
        "value": null
      },
      "name": "outbox",
      "oldest_age_seconds": {
        "state": "UNKNOWN",
        "value": null
      }
    },
    {
      "depth": {
        "state": "UNKNOWN",
        "value": null
      },
      "name": "reconcile_queue",
      "oldest_age_seconds": {
        "state": "UNKNOWN",
        "value": null
      }
    }
  ],
  "recovery_status": {
    "pending_reconciliations": {
      "state": "ACTUAL",
      "value": 1
    },
    "state": "OK"
  },
  "sample_count": {
    "state": "ACTUAL",
    "value": 1
  },
  "window": "1h"
}
```

### API-082 `POST /v1/feedback/{id}/review` (200)

```json
{
  "action_id": null,
  "annotation": "The plan matched 41 of 43 rows.",
  "created_at": "2026-12-02T18:17:03.124578Z",
  "id": "0f2049d3-00b1-4db8-a09d-c9cdff4e23c6",
  "kind": "INCORRECT_RESULT",
  "review_state": "ACCEPTED",
  "reviewed_at": "2026-12-02T18:17:03.179271Z",
  "reviewed_by": "51a1be82-3c54-4f01-89d6-aee5af78c117",
  "revision": 2,
  "run_id": null,
  "sanitized": true,
  "submitted_by": "0e2f3768-02c5-4495-ad51-6e07232f6200",
  "updated_at": "2026-12-02T18:17:03.179271Z"
}
```
