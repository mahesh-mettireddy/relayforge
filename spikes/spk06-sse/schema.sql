-- SPK-06 minimal projection of run_events (DATA-T49). Row-level security is covered by SPK-03.
CREATE TABLE runs (
    tenant_id uuid NOT NULL,
    id        uuid NOT NULL,
    last_seq  bigint NOT NULL DEFAULT 0,
    PRIMARY KEY (tenant_id, id)
);
CREATE TABLE run_events (
    tenant_id   uuid NOT NULL,
    run_id      uuid NOT NULL,
    sequence    bigint NOT NULL,
    event_id    uuid NOT NULL DEFAULT gen_random_uuid(),
    type        text NOT NULL,
    data        jsonb NOT NULL DEFAULT '{}',
    occurred_at timestamptz NOT NULL DEFAULT now(),
    PRIMARY KEY (tenant_id, run_id, sequence),
    FOREIGN KEY (tenant_id, run_id) REFERENCES runs (tenant_id, id)
);
