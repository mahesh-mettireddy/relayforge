-- RelayForge production schema, revision 0001: tables, constraints and indexes.
-- Source of truth: docs/DATA_MODEL.md sections 2 and 3 (DATA-GEN-01..15, DATA-T01..T60).
-- Run as rf_admin (the owner of every object). Row level security, roles, grants and
-- triggers are added by revisions 0002 and 0003, never by hand.
-- [STD]  = tenant_id, id, created_at, PRIMARY KEY (tenant_id, id)
-- [MUT]  = updated_at, revision bigint NOT NULL DEFAULT 1 CHECK (revision >= 1)

-- ---------------------------------------------------------------- 3.1 identity and settings
CREATE TABLE tenants (
  id uuid PRIMARY KEY,
  slug text NOT NULL UNIQUE CHECK (slug ~ '^[a-z0-9-]{3,63}$'),
  display_name text NOT NULL,
  status text NOT NULL CHECK (status IN ('ACTIVE','SUSPENDED','DELETING')),
  revocation_epoch bigint NOT NULL DEFAULT 1,
  last_event_sequence bigint NOT NULL DEFAULT 0,
  event_retention_floor bigint NOT NULL DEFAULT 0,
  created_at timestamptz NOT NULL DEFAULT now(),
  updated_at timestamptz NOT NULL DEFAULT now(),
  revision bigint NOT NULL DEFAULT 1 CHECK (revision >= 1));

CREATE TABLE principals (
  tenant_id uuid NOT NULL REFERENCES tenants (id), id uuid NOT NULL,
  created_at timestamptz NOT NULL DEFAULT now(), updated_at timestamptz NOT NULL DEFAULT now(),
  revision bigint NOT NULL DEFAULT 1 CHECK (revision >= 1),
  issuer text NOT NULL, subject text NOT NULL,
  kind text NOT NULL CHECK (kind IN ('HUMAN','SERVICE')),
  display_name text NULL CHECK (char_length(display_name) <= 200),
  status text NOT NULL CHECK (status IN ('ACTIVE','REVOKED')), revoked_at timestamptz NULL,
  PRIMARY KEY (tenant_id, id),
  UNIQUE (tenant_id, issuer, subject),
  CHECK ((status = 'REVOKED') = (revoked_at IS NOT NULL)));
CREATE INDEX principals_identity_idx ON principals (issuer, subject);

CREATE TABLE memberships (
  tenant_id uuid NOT NULL REFERENCES tenants (id), id uuid NOT NULL,
  created_at timestamptz NOT NULL DEFAULT now(), updated_at timestamptz NOT NULL DEFAULT now(),
  revision bigint NOT NULL DEFAULT 1 CHECK (revision >= 1),
  principal_id uuid NOT NULL, role_key text NOT NULL CHECK (char_length(role_key) <= 100),
  status text NOT NULL CHECK (status IN ('ACTIVE','REVOKED')),
  granted_by uuid NOT NULL, revoked_by uuid NULL, revoked_at timestamptz NULL, reason text NULL,
  PRIMARY KEY (tenant_id, id),
  FOREIGN KEY (tenant_id, principal_id) REFERENCES principals (tenant_id, id),
  FOREIGN KEY (tenant_id, granted_by) REFERENCES principals (tenant_id, id),
  CHECK ((status = 'REVOKED') = (revoked_at IS NOT NULL)));
CREATE UNIQUE INDEX memberships_active_uq ON memberships (tenant_id, principal_id, role_key) WHERE status = 'ACTIVE';
CREATE INDEX memberships_principal_idx ON memberships (tenant_id, principal_id, status);

CREATE TABLE grants (
  tenant_id uuid NOT NULL REFERENCES tenants (id), id uuid NOT NULL,
  created_at timestamptz NOT NULL DEFAULT now(), updated_at timestamptz NOT NULL DEFAULT now(),
  revision bigint NOT NULL DEFAULT 1 CHECK (revision >= 1),
  principal_id uuid NOT NULL, permission text NOT NULL, resource_type text NOT NULL, resource_id uuid NULL,
  status text NOT NULL CHECK (status IN ('ACTIVE','REVOKED')), expires_at timestamptz NULL,
  granted_by uuid NOT NULL, revoked_at timestamptz NULL,
  PRIMARY KEY (tenant_id, id),
  FOREIGN KEY (tenant_id, principal_id) REFERENCES principals (tenant_id, id),
  FOREIGN KEY (tenant_id, granted_by) REFERENCES principals (tenant_id, id));
CREATE INDEX grants_lookup_idx ON grants (tenant_id, principal_id, permission, status);

CREATE TABLE sessions (
  tenant_id uuid NOT NULL REFERENCES tenants (id), id uuid NOT NULL,
  created_at timestamptz NOT NULL DEFAULT now(),
  principal_id uuid NOT NULL, token_hash bytea NOT NULL UNIQUE, csrf_binding_hash bytea NOT NULL,
  expires_at timestamptz NOT NULL, revoked_at timestamptz NULL, last_seen_at timestamptz NULL,
  PRIMARY KEY (tenant_id, id),
  FOREIGN KEY (tenant_id, principal_id) REFERENCES principals (tenant_id, id));
CREATE INDEX sessions_principal_idx ON sessions (tenant_id, principal_id, expires_at);

CREATE TABLE workspace_settings (
  tenant_id uuid PRIMARY KEY REFERENCES tenants (id),
  updated_at timestamptz NOT NULL DEFAULT now(),
  revision bigint NOT NULL DEFAULT 1 CHECK (revision >= 1),
  max_concurrent_runs integer NULL CHECK (max_concurrent_runs >= 0),
  max_runs_per_hour integer NULL CHECK (max_runs_per_hour >= 0),
  max_artifact_bytes_each bigint NULL CHECK (max_artifact_bytes_each >= 0),
  max_artifact_bytes_total bigint NULL CHECK (max_artifact_bytes_total >= 0),
  run_budget_ceilings jsonb NOT NULL DEFAULT '{}',
  retention_days jsonb NOT NULL DEFAULT '{}',
  updated_by uuid NULL);

CREATE TABLE idempotency_keys (
  tenant_id uuid NOT NULL REFERENCES tenants (id), id uuid NOT NULL,
  created_at timestamptz NOT NULL DEFAULT now(),
  principal_id uuid NOT NULL, operation text NOT NULL,
  key text NOT NULL CHECK (char_length(key) BETWEEN 8 AND 200),
  request_hash bytea NOT NULL,
  state text NOT NULL CHECK (state IN ('IN_PROGRESS','COMPLETED')),
  response_status smallint NULL, response_body jsonb NULL, resource_type text NULL, resource_id uuid NULL,
  expires_at timestamptz NOT NULL,
  PRIMARY KEY (tenant_id, id),
  UNIQUE (tenant_id, principal_id, operation, key),
  FOREIGN KEY (tenant_id, principal_id) REFERENCES principals (tenant_id, id));
CREATE INDEX idempotency_keys_expiry_idx ON idempotency_keys (expires_at);

-- ---------------------------------------------------------------- 3.9 artifacts (referenced by many tables)
CREATE TABLE artifacts (
  tenant_id uuid NOT NULL REFERENCES tenants (id), id uuid NOT NULL,
  created_at timestamptz NOT NULL DEFAULT now(),
  kind text NOT NULL CHECK (kind IN ('INPUT_FILE','REVIEW_PAYLOAD','CONTEXT_REF','RESPONSE','REPORT','EXPORT','PROMPT_TEMPLATE','ATTACHMENT')),
  content_type text NOT NULL CHECK (content_type IN ('text/csv','text/plain','application/json','application/pdf','application/x-ndjson')),
  byte_size bigint NOT NULL CHECK (byte_size >= 0),
  checksum_sha256 bytea NOT NULL CHECK (octet_length(checksum_sha256) = 32),
  sensitivity text NOT NULL CHECK (sensitivity IN ('PUBLIC','INTERNAL','CONFIDENTIAL','RESTRICTED')),
  storage_ref text NOT NULL, retention_class text NOT NULL, expires_at timestamptz NULL,
  legal_hold boolean NOT NULL DEFAULT false,
  state text NOT NULL CHECK (state IN ('ACTIVE','DELETED')), deleted_at timestamptz NULL,
  created_by uuid NULL, source_run_id uuid NULL,
  original_name text NULL CHECK (char_length(original_name) <= 255),
  PRIMARY KEY (tenant_id, id),
  CHECK ((state = 'DELETED') = (deleted_at IS NOT NULL)),
  FOREIGN KEY (tenant_id, created_by) REFERENCES principals (tenant_id, id));
CREATE INDEX artifacts_run_idx ON artifacts (tenant_id, source_run_id);
CREATE INDEX artifacts_expiry_idx ON artifacts (expires_at) WHERE state = 'ACTIVE' AND expires_at IS NOT NULL;

CREATE TABLE artifact_blobs (
  tenant_id uuid NOT NULL, artifact_id uuid NOT NULL, content bytea NOT NULL,
  PRIMARY KEY (tenant_id, artifact_id),
  FOREIGN KEY (tenant_id, artifact_id) REFERENCES artifacts (tenant_id, id));

CREATE TABLE tenant_storage_usage (
  tenant_id uuid PRIMARY KEY REFERENCES tenants (id),
  bytes_used bigint NOT NULL DEFAULT 0 CHECK (bytes_used >= 0),
  artifact_count integer NOT NULL DEFAULT 0 CHECK (artifact_count >= 0),
  updated_at timestamptz NOT NULL DEFAULT now());

-- ---------------------------------------------------------------- 3.2 connectors
CREATE TABLE connector_instances (
  tenant_id uuid NOT NULL REFERENCES tenants (id), id uuid NOT NULL,
  created_at timestamptz NOT NULL DEFAULT now(), updated_at timestamptz NOT NULL DEFAULT now(),
  revision bigint NOT NULL DEFAULT 1 CHECK (revision >= 1),
  name text NOT NULL CHECK (char_length(name) <= 120),
  protocol text NOT NULL CHECK (protocol IN ('SQL','FILE','REST','MCP','BUILTIN')),
  current_revision_id uuid NULL, created_by uuid NOT NULL,
  PRIMARY KEY (tenant_id, id), UNIQUE (tenant_id, name),
  FOREIGN KEY (tenant_id, created_by) REFERENCES principals (tenant_id, id));

CREATE TABLE connector_revisions (
  tenant_id uuid NOT NULL REFERENCES tenants (id), id uuid NOT NULL,
  created_at timestamptz NOT NULL DEFAULT now(), updated_at timestamptz NOT NULL DEFAULT now(),
  connector_id uuid NOT NULL, revision_no integer NOT NULL CHECK (revision_no >= 1),
  lifecycle_state text NOT NULL CHECK (lifecycle_state IN
    ('DISCONNECTED','REGISTERED','VALIDATING','VALIDATED','FAILED','SHADOW_READY','REVOKED','STALE')),
  manifest jsonb NOT NULL, manifest_hash bytea NOT NULL, config_hash bytea NOT NULL,
  adapter_fingerprint text NOT NULL,
  read_secret_ref jsonb NOT NULL, write_secret_ref jsonb NULL,
  CHECK (NOT (read_secret_ref ?| ARRAY['value','secret','password','token'])
     AND (write_secret_ref IS NULL OR NOT (write_secret_ref ?| ARRAY['value','secret','password','token']))),
  network_scopes jsonb NOT NULL, trust_state text NOT NULL CHECK (trust_state IN ('VERIFIED','UNVERIFIED')),
  validated_at timestamptz NULL, created_by uuid NOT NULL,
  revoked_by uuid NULL, revoked_at timestamptz NULL,
  revoke_reason text NULL CHECK (char_length(revoke_reason) <= 2000),
  PRIMARY KEY (tenant_id, id),
  CHECK ((lifecycle_state = 'REVOKED') = (revoked_at IS NOT NULL)),
  UNIQUE (tenant_id, connector_id, revision_no),
  FOREIGN KEY (tenant_id, connector_id) REFERENCES connector_instances (tenant_id, id),
  FOREIGN KEY (tenant_id, created_by) REFERENCES principals (tenant_id, id));
CREATE INDEX connector_revisions_conn_idx ON connector_revisions (tenant_id, connector_id, revision_no DESC);
CREATE INDEX connector_revisions_state_idx ON connector_revisions (tenant_id, lifecycle_state);

CREATE TABLE connector_health (
  tenant_id uuid NOT NULL, connector_revision_id uuid NOT NULL,
  health_state text NOT NULL CHECK (health_state IN ('healthy','degraded','unavailable','unknown')),
  circuit_state text NOT NULL CHECK (circuit_state IN ('CLOSED','OPEN','HALF_OPEN')),
  consecutive_failures integer NOT NULL DEFAULT 0, consecutive_successes integer NOT NULL DEFAULT 0,
  last_probe_at timestamptz NULL, detail_code text NULL, updated_at timestamptz NOT NULL DEFAULT now(),
  PRIMARY KEY (tenant_id, connector_revision_id),
  FOREIGN KEY (tenant_id, connector_revision_id) REFERENCES connector_revisions (tenant_id, id));

CREATE TABLE capabilities (
  tenant_id uuid NOT NULL REFERENCES tenants (id), id uuid NOT NULL,
  created_at timestamptz NOT NULL DEFAULT now(),
  connector_revision_id uuid NOT NULL, capability_key text NOT NULL, capability_version integer NOT NULL,
  descriptor jsonb NOT NULL, descriptor_hash bytea NOT NULL,
  effect_class text NOT NULL CHECK (effect_class IN ('READ','WRITE')),
  risk_class text NOT NULL CHECK (risk_class IN ('LOW','MEDIUM','HIGH')),
  idempotency_support text NOT NULL CHECK (idempotency_support IN ('NONE','KEY','NATURAL')),
  reconcile_support text NOT NULL CHECK (reconcile_support IN ('NONE','LOOKUP_BY_IDEMPOTENCY_KEY','LOOKUP_BY_MARKER')),
  external_fencing text NOT NULL CHECK (external_fencing IN ('NONE','VERSION_PRECONDITION','CONDITIONAL_UPDATE')),
  absence_is_authoritative boolean NOT NULL DEFAULT false,
  credential_class text NOT NULL CHECK (credential_class IN ('READ','WRITE')),
  verification_capability_id uuid NULL,
  verification_guarantee text NOT NULL DEFAULT 'INDEPENDENT_CREDENTIAL'
    CHECK (verification_guarantee IN ('INDEPENDENT_CREDENTIAL','SAME_CREDENTIAL')),
  freshness text NOT NULL DEFAULT 'NONE' CHECK (freshness IN ('SOURCE_CHECK','NONE')),
  PRIMARY KEY (tenant_id, id),
  CHECK (effect_class = 'WRITE' OR credential_class = 'READ'),
  CHECK (effect_class = 'READ' OR verification_capability_id IS NOT NULL),
  CHECK (verification_capability_id IS NULL OR verification_capability_id <> id),
  UNIQUE (tenant_id, connector_revision_id, capability_key, capability_version),
  FOREIGN KEY (tenant_id, connector_revision_id) REFERENCES connector_revisions (tenant_id, id),
  FOREIGN KEY (tenant_id, verification_capability_id) REFERENCES capabilities (tenant_id, id)
    DEFERRABLE INITIALLY DEFERRED);
CREATE INDEX capabilities_key_idx ON capabilities (tenant_id, capability_key, capability_version);

CREATE TABLE validation_reports (
  tenant_id uuid NOT NULL REFERENCES tenants (id), id uuid NOT NULL,
  created_at timestamptz NOT NULL DEFAULT now(),
  subject_type text NOT NULL CHECK (subject_type IN ('CONNECTOR_REVISION','CONTRACT_REVISION')),
  subject_id uuid NOT NULL,
  outcome text NOT NULL DEFAULT 'PENDING' CHECK (outcome IN ('PENDING','PASSED','FAILED','INCONCLUSIVE')),
  checks jsonb NOT NULL DEFAULT '[]', not_tested jsonb NOT NULL DEFAULT '[]',
  config_hash bytea NOT NULL, workflow_id text NULL,
  started_at timestamptz NOT NULL DEFAULT now(), finished_at timestamptz NULL,
  artifact_id uuid NULL, requested_by uuid NOT NULL,
  PRIMARY KEY (tenant_id, id),
  CHECK ((outcome = 'PENDING') = (finished_at IS NULL)),
  FOREIGN KEY (tenant_id, artifact_id) REFERENCES artifacts (tenant_id, id),
  FOREIGN KEY (tenant_id, requested_by) REFERENCES principals (tenant_id, id));
CREATE INDEX validation_reports_subject_idx ON validation_reports (tenant_id, subject_type, subject_id, created_at DESC);

-- ---------------------------------------------------------------- 3.3 contracts, profiles, versions
CREATE TABLE prompt_versions (
  tenant_id uuid NOT NULL REFERENCES tenants (id), id uuid NOT NULL,
  created_at timestamptz NOT NULL DEFAULT now(),
  name text NOT NULL, version_no integer NOT NULL, fingerprint bytea NOT NULL, author uuid NOT NULL,
  lifecycle text NOT NULL CHECK (lifecycle IN ('DRAFT','APPROVED','RETIRED')),
  template_ref uuid NOT NULL, variables_schema jsonb NOT NULL,
  PRIMARY KEY (tenant_id, id), UNIQUE (tenant_id, name, version_no),
  FOREIGN KEY (tenant_id, template_ref) REFERENCES artifacts (tenant_id, id),
  FOREIGN KEY (tenant_id, author) REFERENCES principals (tenant_id, id));

CREATE TABLE model_profiles (
  tenant_id uuid NOT NULL REFERENCES tenants (id), id uuid NOT NULL,
  created_at timestamptz NOT NULL DEFAULT now(),
  name text NOT NULL, version_no integer NOT NULL, fingerprint bytea NOT NULL, author uuid NOT NULL,
  lifecycle text NOT NULL CHECK (lifecycle IN ('DRAFT','APPROVED','RETIRED')),
  provider text NOT NULL, model_id text NOT NULL, capabilities jsonb NOT NULL, region text NULL,
  context_limit_tokens integer NOT NULL CHECK (context_limit_tokens > 0),
  max_output_tokens integer NOT NULL CHECK (max_output_tokens > 0), temperature numeric(4,3) NULL,
  tokenizer_strategy text NOT NULL,
  input_cost_per_mtok_amount numeric(38,12) NULL, output_cost_per_mtok_amount numeric(38,12) NULL,
  cost_currency char(3) NULL CHECK (cost_currency ~ '^[A-Z]{3}$'),
  cost_state text NOT NULL CHECK (cost_state IN ('KNOWN','UNKNOWN')),
  allowed_destination_class text NOT NULL, fallback_profile_id uuid NULL, secret_ref jsonb NOT NULL,
  PRIMARY KEY (tenant_id, id), UNIQUE (tenant_id, name, version_no),
  FOREIGN KEY (tenant_id, fallback_profile_id) REFERENCES model_profiles (tenant_id, id),
  FOREIGN KEY (tenant_id, author) REFERENCES principals (tenant_id, id));

CREATE TABLE policy_versions (
  tenant_id uuid NOT NULL REFERENCES tenants (id), id uuid NOT NULL,
  created_at timestamptz NOT NULL DEFAULT now(),
  name text NOT NULL, version_no integer NOT NULL, fingerprint bytea NOT NULL, author uuid NOT NULL,
  lifecycle text NOT NULL CHECK (lifecycle IN ('DRAFT','APPROVED','RETIRED')),
  rules jsonb NOT NULL, diff_from_version_no integer NULL, diff_summary text NULL,
  PRIMARY KEY (tenant_id, id), UNIQUE (tenant_id, name, version_no),
  FOREIGN KEY (tenant_id, author) REFERENCES principals (tenant_id, id));

CREATE TABLE privacy_versions (
  tenant_id uuid NOT NULL REFERENCES tenants (id), id uuid NOT NULL,
  created_at timestamptz NOT NULL DEFAULT now(),
  name text NOT NULL, version_no integer NOT NULL, fingerprint bytea NOT NULL, author uuid NOT NULL,
  lifecycle text NOT NULL CHECK (lifecycle IN ('DRAFT','APPROVED','RETIRED')),
  classification_rules jsonb NOT NULL, recognizer_config jsonb NOT NULL, destination_allowlist jsonb NOT NULL,
  PRIMARY KEY (tenant_id, id), UNIQUE (tenant_id, name, version_no),
  FOREIGN KEY (tenant_id, author) REFERENCES principals (tenant_id, id));

CREATE TABLE contracts (
  tenant_id uuid NOT NULL REFERENCES tenants (id), id uuid NOT NULL,
  created_at timestamptz NOT NULL DEFAULT now(), updated_at timestamptz NOT NULL DEFAULT now(),
  revision bigint NOT NULL DEFAULT 1 CHECK (revision >= 1),
  name text NOT NULL CHECK (char_length(name) <= 120),
  latest_published_revision_id uuid NULL, created_by uuid NOT NULL,
  PRIMARY KEY (tenant_id, id), UNIQUE (tenant_id, name),
  FOREIGN KEY (tenant_id, created_by) REFERENCES principals (tenant_id, id));

CREATE TABLE contract_revisions (
  tenant_id uuid NOT NULL REFERENCES tenants (id), id uuid NOT NULL,
  created_at timestamptz NOT NULL DEFAULT now(), updated_at timestamptz NOT NULL DEFAULT now(),
  revision bigint NOT NULL DEFAULT 1 CHECK (revision >= 1),
  contract_id uuid NOT NULL, revision_no integer NOT NULL,
  state text NOT NULL CHECK (state IN ('DRAFT','PUBLISHED')),
  input_schema jsonb NOT NULL, output_schema jsonb NOT NULL, business_assertions jsonb NOT NULL,
  budgets jsonb NOT NULL, default_mode text NOT NULL CHECK (default_mode IN ('live','shadow','dry_run')),
  approval_policy jsonb NOT NULL, evaluation_requirements jsonb NOT NULL, step_graph jsonb NOT NULL,
  prompt_version_id uuid NOT NULL, model_profile_id uuid NOT NULL, policy_version_id uuid NOT NULL,
  privacy_version_id uuid NOT NULL,
  content_hash bytea NULL, published_at timestamptz NULL, published_by uuid NULL,
  PRIMARY KEY (tenant_id, id),
  UNIQUE (tenant_id, contract_id, revision_no),
  CHECK ((state = 'PUBLISHED') = (published_at IS NOT NULL AND content_hash IS NOT NULL)),
  FOREIGN KEY (tenant_id, contract_id) REFERENCES contracts (tenant_id, id),
  FOREIGN KEY (tenant_id, prompt_version_id) REFERENCES prompt_versions (tenant_id, id),
  FOREIGN KEY (tenant_id, model_profile_id) REFERENCES model_profiles (tenant_id, id),
  FOREIGN KEY (tenant_id, policy_version_id) REFERENCES policy_versions (tenant_id, id),
  FOREIGN KEY (tenant_id, privacy_version_id) REFERENCES privacy_versions (tenant_id, id),
  FOREIGN KEY (tenant_id, published_by) REFERENCES principals (tenant_id, id));

CREATE TABLE contract_revision_capabilities (
  tenant_id uuid NOT NULL, contract_revision_id uuid NOT NULL, capability_id uuid NOT NULL,
  PRIMARY KEY (tenant_id, contract_revision_id, capability_id),
  FOREIGN KEY (tenant_id, contract_revision_id) REFERENCES contract_revisions (tenant_id, id),
  FOREIGN KEY (tenant_id, capability_id) REFERENCES capabilities (tenant_id, id));

CREATE TABLE dependency_versions (
  tenant_id uuid NOT NULL REFERENCES tenants (id),
  dep_type text NOT NULL CHECK (dep_type IN
    ('POLICY','PRIVACY','CONNECTOR','CAPABILITY','CONTRACT','MODEL_PROFILE','PROMPT','MEMBERSHIP','GRANT','WORKSPACE','ACTIVATION')),
  dep_id uuid NOT NULL, current_revision_id uuid NULL, current_revision_no bigint NOT NULL,
  revocation_epoch bigint NOT NULL DEFAULT 1, state text NOT NULL CHECK (state IN ('CURRENT','REVOKED')),
  updated_at timestamptz NOT NULL DEFAULT now(),
  PRIMARY KEY (tenant_id, dep_type, dep_id));

CREATE TABLE invalidation_log (
  tenant_id uuid NOT NULL REFERENCES tenants (id), id uuid NOT NULL,
  created_at timestamptz NOT NULL DEFAULT now(),
  dep_type text NOT NULL, dep_id uuid NOT NULL, old_revision_no bigint NULL, new_revision_no bigint NOT NULL,
  cause_type text NOT NULL, cause_ref uuid NULL, processed_at timestamptz NULL,
  PRIMARY KEY (tenant_id, id));
CREATE INDEX invalidation_log_pending_idx ON invalidation_log (tenant_id, processed_at) WHERE processed_at IS NULL;

-- ---------------------------------------------------------------- 3.4 entities
CREATE TABLE entities (
  tenant_id uuid NOT NULL REFERENCES tenants (id), id uuid NOT NULL,
  created_at timestamptz NOT NULL DEFAULT now(), updated_at timestamptz NOT NULL DEFAULT now(),
  revision bigint NOT NULL DEFAULT 1 CHECK (revision >= 1),
  entity_type text NOT NULL, external_key text NOT NULL,
  current_revision_no bigint NOT NULL CHECK (current_revision_no >= 1),
  classification text NOT NULL CHECK (classification IN ('PUBLIC','INTERNAL','CONFIDENTIAL','RESTRICTED')),
  tombstoned boolean NOT NULL DEFAULT false,
  PRIMARY KEY (tenant_id, id), UNIQUE (tenant_id, entity_type, external_key));

CREATE TABLE entity_revisions (
  tenant_id uuid NOT NULL REFERENCES tenants (id), entity_id uuid NOT NULL, revision_no bigint NOT NULL,
  value jsonb NOT NULL, value_hash bytea NOT NULL, provenance jsonb NOT NULL,
  verification_state text NOT NULL CHECK (verification_state IN ('VERIFIED')),
  lifecycle text NOT NULL CHECK (lifecycle IN ('CURRENT','SUPERSEDED','CORRECTED','EXPIRED','TOMBSTONE')),
  supersedes_revision_no bigint NULL, legal_hold boolean NOT NULL DEFAULT false,
  created_at timestamptz NOT NULL DEFAULT now(), created_by uuid NULL,
  PRIMARY KEY (tenant_id, entity_id, revision_no));

-- ---------------------------------------------------------------- 3.5 runs, plans, steps, budgets
CREATE TABLE runs (
  tenant_id uuid NOT NULL REFERENCES tenants (id), id uuid NOT NULL,
  created_at timestamptz NOT NULL DEFAULT now(), updated_at timestamptz NOT NULL DEFAULT now(),
  control_revision bigint NOT NULL DEFAULT 1 CHECK (control_revision >= 1),
  workflow_id text NOT NULL,
  contract_revision_id uuid NOT NULL, mode text NOT NULL CHECK (mode IN ('live','shadow','dry_run')),
  status text NOT NULL CHECK (status IN ('CREATED','QUEUED','PLANNING','VALIDATING','AWAITING_APPROVAL','EXECUTING','VERIFYING',
    'RETRY_WAIT','PAUSING','PAUSED','CANCEL_REQUESTED','NEEDS_RECONCILIATION','COMPLETED','FAILED','DENIED','CANCELLED','EXPIRED')),
  status_reason text NULL, pause_requested boolean NOT NULL DEFAULT false, pause_reason text NULL,
  cancel_requested_at timestamptz NULL, cancel_reason text NULL,
  goal text NOT NULL CHECK (char_length(goal) BETWEEN 1 AND 4000), goal_revision bigint NOT NULL DEFAULT 1,
  input_artifact_id uuid NULL, input_refs jsonb NOT NULL DEFAULT '{}',
  current_plan_revision integer NULL, active_step_id uuid NULL,
  command_seq_next bigint NOT NULL DEFAULT 1, applied_command_seq bigint NOT NULL DEFAULT 0,
  last_event_sequence bigint NOT NULL DEFAULT 0,
  event_retention_floor bigint NOT NULL DEFAULT 0 CHECK (event_retention_floor >= 0),
  unresolved_effect_count integer NOT NULL DEFAULT 0 CHECK (unresolved_effect_count >= 0),
  replan_count integer NOT NULL DEFAULT 0 CHECK (replan_count >= 0),
  repair_count integer NOT NULL DEFAULT 0 CHECK (repair_count >= 0),
  no_progress jsonb NOT NULL DEFAULT '{}' CHECK (pg_column_size(no_progress) <= 2048),
  submission_operation text NOT NULL, submission_key text NOT NULL,
  request_hash bytea NOT NULL, requested_by uuid NOT NULL, deadline_at timestamptz NULL, terminal_at timestamptz NULL,
  PRIMARY KEY (tenant_id, id),
  UNIQUE (tenant_id, workflow_id), UNIQUE (tenant_id, submission_operation, submission_key),
  CHECK (applied_command_seq < command_seq_next),
  CHECK ((status IN ('COMPLETED','FAILED','DENIED','CANCELLED','EXPIRED')) = (terminal_at IS NOT NULL)),
  CHECK (cancel_requested_at IS NULL OR status <> 'COMPLETED'),
  FOREIGN KEY (tenant_id, contract_revision_id) REFERENCES contract_revisions (tenant_id, id),
  FOREIGN KEY (tenant_id, requested_by) REFERENCES principals (tenant_id, id),
  FOREIGN KEY (tenant_id, input_artifact_id) REFERENCES artifacts (tenant_id, id));
CREATE INDEX runs_status_idx ON runs (tenant_id, status, updated_at DESC);
CREATE INDEX runs_cursor_idx ON runs (tenant_id, created_at DESC, id DESC);
CREATE INDEX runs_contract_idx ON runs (tenant_id, contract_revision_id, created_at DESC);

-- artifacts.source_run_id closes the artifacts <-> runs cycle.
ALTER TABLE artifacts ADD CONSTRAINT artifacts_source_run_fk
  FOREIGN KEY (tenant_id, source_run_id) REFERENCES runs (tenant_id, id);

CREATE TABLE run_clarifications (
  tenant_id uuid NOT NULL REFERENCES tenants (id), id uuid NOT NULL,
  created_at timestamptz NOT NULL DEFAULT now(), updated_at timestamptz NOT NULL DEFAULT now(),
  revision bigint NOT NULL DEFAULT 1 CHECK (revision >= 1),
  run_id uuid NOT NULL, step_id uuid NULL, plan_revision_no integer NOT NULL, question_ref uuid NOT NULL,
  state text NOT NULL CHECK (state IN ('OPEN','ANSWERED','CLOSED')),
  answer_artifact_id uuid NULL, answered_by uuid NULL, answered_command_id uuid NULL, answered_at timestamptz NULL,
  closed_reason text NULL,
  PRIMARY KEY (tenant_id, id),
  CHECK (state <> 'ANSWERED' OR (answer_artifact_id IS NOT NULL AND answered_at IS NOT NULL)),
  FOREIGN KEY (tenant_id, run_id) REFERENCES runs (tenant_id, id),
  FOREIGN KEY (tenant_id, question_ref) REFERENCES artifacts (tenant_id, id),
  FOREIGN KEY (tenant_id, answer_artifact_id) REFERENCES artifacts (tenant_id, id),
  FOREIGN KEY (tenant_id, answered_by) REFERENCES principals (tenant_id, id));
CREATE INDEX run_clarifications_run_idx ON run_clarifications (tenant_id, run_id, state);

CREATE TABLE transition_keys (
  tenant_id uuid NOT NULL REFERENCES tenants (id),
  aggregate_type text NOT NULL CHECK (aggregate_type IN
    ('RUN','ACTION','APPROVAL','COMMAND','RECONCILIATION','CONNECTOR_REVISION','ACTIVATION')),
  aggregate_id uuid NOT NULL, event_key text NOT NULL CHECK (char_length(event_key) <= 200),
  created_at timestamptz NOT NULL DEFAULT now(),
  PRIMARY KEY (tenant_id, aggregate_type, aggregate_id, event_key));

CREATE TABLE context_envelopes (
  tenant_id uuid NOT NULL REFERENCES tenants (id), id uuid NOT NULL,
  created_at timestamptz NOT NULL DEFAULT now(),
  run_id uuid NOT NULL, step_id uuid NULL, plan_revision_no integer NOT NULL,
  envelope_hash bytea NOT NULL, dependency_vector jsonb NOT NULL, dependency_vector_hash bytea NOT NULL,
  composition jsonb NOT NULL, fact_revisions jsonb NOT NULL DEFAULT '[]',
  selected_capability_ids jsonb NOT NULL DEFAULT '[]', notes jsonb NOT NULL DEFAULT '[]',
  token_budget bigint NOT NULL CHECK (token_budget > 0),
  estimated_input_tokens bigint NOT NULL CHECK (estimated_input_tokens >= 0),
  input_tokens bigint NULL,
  input_tokens_state text NOT NULL DEFAULT 'ESTIMATED' CHECK (input_tokens_state IN ('ESTIMATED','ACTUAL','UNKNOWN')),
  invalidated_at timestamptz NULL, invalidation_reason text NULL,
  PRIMARY KEY (tenant_id, id),
  CHECK ((input_tokens_state = 'UNKNOWN') = (input_tokens IS NULL)),
  UNIQUE (tenant_id, run_id, envelope_hash),
  FOREIGN KEY (tenant_id, run_id) REFERENCES runs (tenant_id, id));
CREATE INDEX context_envelopes_run_idx ON context_envelopes (tenant_id, run_id, created_at DESC);

CREATE TABLE plan_revisions (
  tenant_id uuid NOT NULL REFERENCES tenants (id), id uuid NOT NULL,
  created_at timestamptz NOT NULL DEFAULT now(),
  run_id uuid NOT NULL, revision_no integer NOT NULL, goal_revision bigint NOT NULL,
  plan jsonb NOT NULL, plan_hash bytea NOT NULL,
  created_by_kind text NOT NULL CHECK (created_by_kind IN ('PLANNER','OPERATOR')),
  PRIMARY KEY (tenant_id, id),
  UNIQUE (tenant_id, run_id, revision_no),
  FOREIGN KEY (tenant_id, run_id) REFERENCES runs (tenant_id, id));

CREATE TABLE steps (
  tenant_id uuid NOT NULL REFERENCES tenants (id), id uuid NOT NULL,
  created_at timestamptz NOT NULL DEFAULT now(), updated_at timestamptz NOT NULL DEFAULT now(),
  revision bigint NOT NULL DEFAULT 1 CHECK (revision >= 1),
  run_id uuid NOT NULL, plan_revision_no integer NOT NULL, step_no integer NOT NULL,
  kind text NOT NULL CHECK (kind IN ('CONTEXT','PLAN','POLICY','READ','WRITE','APPROVAL','VERIFY')),
  state text NOT NULL CHECK (state IN ('PENDING','ACTIVE','DONE','SKIPPED','FAILED')),
  expected_versions jsonb NOT NULL DEFAULT '{}',
  PRIMARY KEY (tenant_id, id),
  UNIQUE (tenant_id, run_id, plan_revision_no, step_no), UNIQUE (tenant_id, run_id, id),
  FOREIGN KEY (tenant_id, run_id, plan_revision_no)
    REFERENCES plan_revisions (tenant_id, run_id, revision_no));
CREATE INDEX steps_expected_versions_gin ON steps USING GIN (expected_versions jsonb_path_ops);

CREATE TABLE step_dependencies (
  tenant_id uuid NOT NULL, step_id uuid NOT NULL, depends_on_step_id uuid NOT NULL,
  PRIMARY KEY (tenant_id, step_id, depends_on_step_id), CHECK (step_id <> depends_on_step_id),
  FOREIGN KEY (tenant_id, step_id) REFERENCES steps (tenant_id, id),
  FOREIGN KEY (tenant_id, depends_on_step_id) REFERENCES steps (tenant_id, id));

CREATE TABLE run_budgets (
  tenant_id uuid NOT NULL, run_id uuid NOT NULL,
  kind text NOT NULL CHECK (kind IN ('TOKENS','COST','WALL_TIME_MS','STEPS','MODEL_CALLS','TOOL_CALLS','RETRIES','OUTPUT_BYTES')),
  limit_value numeric(38,12) NOT NULL CHECK (limit_value >= 0),
  reserved numeric(38,12) NOT NULL DEFAULT 0 CHECK (reserved >= 0),
  consumed numeric(38,12) NOT NULL DEFAULT 0 CHECK (consumed >= 0),
  unknown_usage_charged numeric(38,12) NOT NULL DEFAULT 0 CHECK (unknown_usage_charged >= 0),
  overrun numeric(38,12) GENERATED ALWAYS AS (GREATEST(consumed - limit_value, 0)) STORED,
  is_overrun boolean GENERATED ALWAYS AS (consumed > limit_value) STORED,
  currency char(3) NULL, ceiling numeric(38,12) NULL,
  updated_at timestamptz NOT NULL DEFAULT now(), revision bigint NOT NULL DEFAULT 1,
  PRIMARY KEY (tenant_id, run_id, kind),
  CHECK ((kind = 'COST') = (currency IS NOT NULL)),
  FOREIGN KEY (tenant_id, run_id) REFERENCES runs (tenant_id, id));

CREATE TABLE model_calls (
  tenant_id uuid NOT NULL REFERENCES tenants (id), id uuid NOT NULL,
  created_at timestamptz NOT NULL DEFAULT now(),
  run_id uuid NOT NULL, step_id uuid NULL, model_profile_id uuid NOT NULL, context_envelope_id uuid NULL,
  envelope_hash bytea NOT NULL, dependency_vector_hash bytea NOT NULL,
  outcome text NOT NULL CHECK (outcome IN ('PROPOSAL','FAILED','DISCARDED_STALE')), failure_code text NULL,
  input_tokens bigint NULL, input_tokens_state text NOT NULL CHECK (input_tokens_state IN ('ESTIMATED','ACTUAL','UNKNOWN')),
  output_tokens bigint NULL, output_tokens_state text NOT NULL CHECK (output_tokens_state IN ('ESTIMATED','ACTUAL','UNKNOWN')),
  cached_tokens bigint NULL, reasoning_tokens bigint NULL,
  cost_amount numeric(38,12) NULL, cost_currency char(3) NULL CHECK (cost_currency ~ '^[A-Z]{3}$'),
  cost_state text NOT NULL CHECK (cost_state IN ('ESTIMATED','ACTUAL','UNKNOWN')),
  reserved_tokens bigint NOT NULL, latency_ms integer NULL, started_at timestamptz NOT NULL, finished_at timestamptz NULL,
  PRIMARY KEY (tenant_id, id),
  CHECK ((input_tokens_state = 'UNKNOWN') = (input_tokens IS NULL)),
  CHECK ((output_tokens_state = 'UNKNOWN') = (output_tokens IS NULL)),
  CHECK ((cost_state = 'UNKNOWN') = (cost_amount IS NULL)),
  CHECK ((cost_amount IS NULL) = (cost_currency IS NULL)),
  FOREIGN KEY (tenant_id, run_id) REFERENCES runs (tenant_id, id),
  FOREIGN KEY (tenant_id, model_profile_id) REFERENCES model_profiles (tenant_id, id),
  FOREIGN KEY (tenant_id, context_envelope_id) REFERENCES context_envelopes (tenant_id, id));
CREATE INDEX model_calls_run_idx ON model_calls (tenant_id, run_id, started_at);

-- ---------------------------------------------------------------- 3.6 commands, outbox, reconcile queue
CREATE TABLE commands (
  tenant_id uuid NOT NULL REFERENCES tenants (id), id uuid NOT NULL,
  created_at timestamptz NOT NULL DEFAULT now(),
  run_id uuid NOT NULL, command_id uuid NOT NULL, command_seq bigint NOT NULL,
  command_type text NOT NULL CHECK (command_type IN
    ('PAUSE','RESUME','CANCEL','CLARIFY','REVISE_GOAL','REPLAN','REVOKE_CAPABILITY','ADJUST_BUDGET')),
  state text NOT NULL CHECK (state IN ('PERSISTED','DELIVERED','APPLIED','REJECTED')),
  expected_control_revision bigint NULL, payload_ref uuid NULL, payload jsonb NOT NULL DEFAULT '{}',
  request_hash bytea NOT NULL, requested_by uuid NOT NULL, reason text NULL,
  reject_reason_code text NULL, delivered_at timestamptz NULL, resolved_at timestamptz NULL,
  PRIMARY KEY (tenant_id, id),
  UNIQUE (tenant_id, run_id, command_id), UNIQUE (tenant_id, run_id, command_seq),
  CHECK ((state = 'REJECTED') = (reject_reason_code IS NOT NULL)),
  CHECK (command_type IN ('PAUSE','CANCEL','REVOKE_CAPABILITY') OR expected_control_revision IS NOT NULL),
  CHECK ((state IN ('APPLIED','REJECTED')) = (resolved_at IS NOT NULL)),
  FOREIGN KEY (tenant_id, run_id) REFERENCES runs (tenant_id, id),
  FOREIGN KEY (tenant_id, requested_by) REFERENCES principals (tenant_id, id));
CREATE INDEX commands_run_state_idx ON commands (tenant_id, run_id, state, command_seq);

CREATE TABLE run_capability_revocations (
  tenant_id uuid NOT NULL, run_id uuid NOT NULL, capability_id uuid NOT NULL, command_id uuid NOT NULL,
  revoked_by uuid NOT NULL, reason text NOT NULL CHECK (char_length(reason) <= 500),
  revoked_at timestamptz NOT NULL DEFAULT now(), applied_at timestamptz NULL,
  PRIMARY KEY (tenant_id, run_id, capability_id),
  FOREIGN KEY (tenant_id, run_id) REFERENCES runs (tenant_id, id),
  FOREIGN KEY (tenant_id, run_id, command_id) REFERENCES commands (tenant_id, run_id, command_id),
  FOREIGN KEY (tenant_id, capability_id) REFERENCES capabilities (tenant_id, id),
  FOREIGN KEY (tenant_id, revoked_by) REFERENCES principals (tenant_id, id));

CREATE TABLE outbox (
  tenant_id uuid NOT NULL REFERENCES tenants (id), id uuid NOT NULL,
  created_at timestamptz NOT NULL DEFAULT now(),
  run_id uuid NULL, ordinal bigint GENERATED ALWAYS AS IDENTITY,
  kind text NOT NULL CHECK (kind IN ('START_RUN','START_VALIDATION','START_EVAL_RUN','START_RECONCILIATION',
    'SIGNAL_COMMAND','SIGNAL_APPROVAL_DECISION','SIGNAL_INVALIDATION','SIGNAL_RECONCILIATION')),
  workflow_id text NOT NULL,
  subject_type text NULL CHECK (subject_type IN ('CONNECTOR_REVISION','EVAL_RUN','ACTION')), subject_id uuid NULL,
  command_id uuid NULL, ref_id uuid NULL,
  payload jsonb NOT NULL DEFAULT '{}' CHECK (pg_column_size(payload) <= 2048),
  state text NOT NULL CHECK (state IN ('PENDING','CLAIMED','DELIVERED')),
  attempt integer NOT NULL DEFAULT 0, next_attempt_at timestamptz NOT NULL DEFAULT now(),
  lease_owner text NULL, lease_expires_at timestamptz NULL, claim_generation bigint NOT NULL DEFAULT 0,
  delivered_at timestamptz NULL, delivery_note text NULL, last_error_code text NULL,
  PRIMARY KEY (tenant_id, id),
  CHECK ((state = 'CLAIMED') = (lease_owner IS NOT NULL AND lease_expires_at IS NOT NULL)),
  CHECK ((state = 'DELIVERED') = (delivered_at IS NOT NULL)),
  CHECK (kind NOT IN ('START_RUN','SIGNAL_COMMAND','SIGNAL_APPROVAL_DECISION','SIGNAL_INVALIDATION','SIGNAL_RECONCILIATION')
         OR run_id IS NOT NULL),
  CHECK (kind NOT IN ('START_VALIDATION','START_EVAL_RUN','START_RECONCILIATION')
         OR (subject_type IS NOT NULL AND subject_id IS NOT NULL)),
  FOREIGN KEY (tenant_id, run_id) REFERENCES runs (tenant_id, id));
CREATE INDEX outbox_relay_scan_idx ON outbox (state, next_attempt_at, ordinal) WHERE state <> 'DELIVERED';
CREATE INDEX outbox_run_idx ON outbox (tenant_id, run_id, ordinal);

CREATE TABLE reconcile_queue (
  tenant_id uuid NOT NULL REFERENCES tenants (id), id uuid NOT NULL,
  created_at timestamptz NOT NULL DEFAULT now(),
  subject_type text NOT NULL CHECK (subject_type IN
    ('RUN_START','RUN_LIVENESS','COMMAND_UNAPPLIED','APPROVAL_EXPIRY','ACTION_UNKNOWN','RESERVATION_LEASE','PROJECTION_LAG')),
  subject_id uuid NOT NULL, run_id uuid NULL, due_at timestamptz NOT NULL,
  attempts integer NOT NULL DEFAULT 0, done_at timestamptz NULL,
  PRIMARY KEY (tenant_id, id),
  UNIQUE (tenant_id, subject_type, subject_id));
CREATE INDEX reconcile_queue_due_idx ON reconcile_queue (due_at) WHERE done_at IS NULL;

-- ---------------------------------------------------------------- 3.7 actions
CREATE TABLE action_proposals (
  tenant_id uuid NOT NULL REFERENCES tenants (id), id uuid NOT NULL,
  created_at timestamptz NOT NULL DEFAULT now(), updated_at timestamptz NOT NULL DEFAULT now(),
  revision bigint NOT NULL DEFAULT 1 CHECK (revision >= 1),
  run_id uuid NOT NULL, plan_revision_no integer NOT NULL, step_id uuid NOT NULL, proposal_id uuid NOT NULL,
  capability_id uuid NOT NULL, effect_class text NOT NULL CHECK (effect_class IN ('READ','WRITE')),
  status text NOT NULL CHECK (status IN ('PROPOSED','VALIDATED','DENIED','AWAITING_APPROVAL','AUTHORIZED','INTENT_RECORDED',
    'DISPATCHING','OUTCOME_UNKNOWN','VERIFIED_SUCCESS','VERIFIED_NO_EFFECT','FAILED','CANCELLED')),
  status_reason text NULL,
  resolution_basis text NULL CHECK (resolution_basis IN ('VERIFIED','MANUAL_ATTESTATION')),
  arguments jsonb NOT NULL CHECK (pg_column_size(arguments) <= 65536),
  arguments_classification text NOT NULL CHECK (arguments_classification IN ('PUBLIC','INTERNAL','CONFIDENTIAL','RESTRICTED')),
  canonical_hash bytea NOT NULL CHECK (octet_length(canonical_hash) = 32), hash_version smallint NOT NULL,
  resource_key text NOT NULL,
  expected_resource_revision text NULL, desired_outcome text NOT NULL CHECK (char_length(desired_outcome) <= 1000),
  justification text NOT NULL CHECK (char_length(justification) <= 1000), evidence_refs jsonb NOT NULL DEFAULT '[]',
  risk_class text NOT NULL CHECK (risk_class IN ('LOW','MEDIUM','HIGH')), dependency_vector_hash bytea NOT NULL,
  idempotency_key text NOT NULL,
  PRIMARY KEY (tenant_id, id),
  UNIQUE (tenant_id, run_id, proposal_id), UNIQUE (tenant_id, idempotency_key), UNIQUE (tenant_id, run_id, id),
  CHECK (status NOT IN ('VERIFIED_SUCCESS','VERIFIED_NO_EFFECT','FAILED') OR resolution_basis IS NOT NULL),
  FOREIGN KEY (tenant_id, run_id, step_id) REFERENCES steps (tenant_id, run_id, id),
  FOREIGN KEY (tenant_id, capability_id) REFERENCES capabilities (tenant_id, id));
CREATE INDEX action_proposals_run_idx ON action_proposals (tenant_id, run_id, created_at);
CREATE INDEX action_proposals_status_idx ON action_proposals (tenant_id, status, updated_at DESC);
CREATE INDEX action_proposals_inflight_idx ON action_proposals (tenant_id, resource_key)
  WHERE status IN ('INTENT_RECORDED','DISPATCHING','OUTCOME_UNKNOWN');

CREATE TABLE resource_reservations (
  tenant_id uuid NOT NULL REFERENCES tenants (id), id uuid NOT NULL,
  created_at timestamptz NOT NULL DEFAULT now(), updated_at timestamptz NOT NULL DEFAULT now(),
  revision bigint NOT NULL DEFAULT 1 CHECK (revision >= 1),
  resource_key text NOT NULL, generation bigint NOT NULL CHECK (generation >= 1),
  state text NOT NULL CHECK (state IN ('HELD','RELEASED','QUARANTINED')),
  holder_run_id uuid NULL, holder_action_id uuid NULL, lease_expires_at timestamptz NULL,
  quarantine_reason text NULL,
  released_basis text NULL CHECK (released_basis IN ('KNOWN_NOT_SENT','VERIFIED_SUCCESS','VERIFIED_NO_EFFECT','AUTHORIZED_RESOLUTION')),
  PRIMARY KEY (tenant_id, id), UNIQUE (tenant_id, resource_key),
  CHECK ((state = 'RELEASED') = (released_basis IS NOT NULL)),
  CHECK (state <> 'HELD' OR (holder_action_id IS NOT NULL AND lease_expires_at IS NOT NULL)),
  FOREIGN KEY (tenant_id, holder_run_id) REFERENCES runs (tenant_id, id),
  FOREIGN KEY (tenant_id, holder_action_id) REFERENCES action_proposals (tenant_id, id));

-- ---------------------------------------------------------------- 3.8 approvals
CREATE TABLE approvals (
  tenant_id uuid NOT NULL REFERENCES tenants (id), id uuid NOT NULL,
  created_at timestamptz NOT NULL DEFAULT now(), updated_at timestamptz NOT NULL DEFAULT now(),
  revision bigint NOT NULL DEFAULT 1 CHECK (revision >= 1),
  action_id uuid NOT NULL, run_id uuid NOT NULL,
  status text NOT NULL CHECK (status IN ('PENDING','APPROVED','REJECTED','REVOKED','EXPIRED','CONSUMED')),
  action_hash bytea NOT NULL CHECK (octet_length(action_hash) = 32), hash_version smallint NOT NULL,
  bound_resources jsonb NOT NULL,
  dependency_vector jsonb NOT NULL, dependency_vector_hash bytea NOT NULL, revocation_epoch bigint NOT NULL,
  review_payload_ref uuid NULL,
  maker_principal_id uuid NOT NULL, scope jsonb NOT NULL, expires_at timestamptz NOT NULL,
  consumed_logical_action_id uuid NULL, consumed_at timestamptz NULL, reason_code text NULL,
  PRIMARY KEY (tenant_id, id),
  CHECK (status <> 'CONSUMED' OR consumed_logical_action_id IS NOT NULL),
  CHECK (consumed_logical_action_id IS NULL OR consumed_logical_action_id = action_id),
  FOREIGN KEY (tenant_id, run_id, action_id) REFERENCES action_proposals (tenant_id, run_id, id),
  FOREIGN KEY (tenant_id, maker_principal_id) REFERENCES principals (tenant_id, id),
  FOREIGN KEY (tenant_id, review_payload_ref) REFERENCES artifacts (tenant_id, id));
CREATE UNIQUE INDEX approvals_consumed_uq ON approvals (tenant_id, consumed_logical_action_id)
  WHERE consumed_logical_action_id IS NOT NULL;
CREATE INDEX approvals_status_idx ON approvals (tenant_id, status, expires_at);
CREATE INDEX approvals_action_idx ON approvals (tenant_id, action_id);
CREATE INDEX approvals_bound_resources_gin ON approvals USING GIN (bound_resources jsonb_path_ops);

CREATE TABLE approval_decisions (
  tenant_id uuid NOT NULL REFERENCES tenants (id), id uuid NOT NULL,
  created_at timestamptz NOT NULL DEFAULT now(),
  approval_id uuid NOT NULL,
  decision text NOT NULL CHECK (decision IN ('APPROVE','REJECT','REVOKE','EXPIRE','INVALIDATE')),
  actor_kind text NOT NULL CHECK (actor_kind IN ('HUMAN','SYSTEM')), actor_principal_id uuid NULL,
  maker_principal_id uuid NOT NULL, expected_approval_revision bigint NOT NULL, bound_action_hash bytea NOT NULL,
  reason text NULL CHECK (char_length(reason) <= 2000), reason_code text NULL,
  PRIMARY KEY (tenant_id, id),
  CHECK (decision <> 'APPROVE' OR (actor_principal_id IS NOT NULL AND actor_principal_id <> maker_principal_id)),
  CHECK ((actor_kind = 'HUMAN') = (actor_principal_id IS NOT NULL)),
  FOREIGN KEY (tenant_id, approval_id) REFERENCES approvals (tenant_id, id),
  FOREIGN KEY (tenant_id, actor_principal_id) REFERENCES principals (tenant_id, id));
CREATE INDEX approval_decisions_idx ON approval_decisions (tenant_id, approval_id, created_at);

CREATE TABLE action_intents (
  tenant_id uuid NOT NULL REFERENCES tenants (id), id uuid NOT NULL,
  created_at timestamptz NOT NULL DEFAULT now(), updated_at timestamptz NOT NULL DEFAULT now(),
  revision bigint NOT NULL DEFAULT 1 CHECK (revision >= 1),
  action_id uuid NOT NULL,
  canonical_hash bytea NOT NULL, hash_version smallint NOT NULL, payload_ref uuid NULL, expected_resource_state jsonb NULL,
  idempotency_key text NOT NULL, audit_event_id uuid NOT NULL,
  dispatch_state text NOT NULL CHECK (dispatch_state IN ('RECORDED','CLAIMED','RELEASED')),
  approval_id uuid NULL, reservation_id uuid NULL, claim_generation bigint NULL, claim_epoch bigint NULL,
  claim_deadline_at timestamptz NULL, claimed_by text NULL, claimed_at timestamptz NULL,
  PRIMARY KEY (tenant_id, id),
  UNIQUE (tenant_id, action_id), UNIQUE (tenant_id, idempotency_key),
  CHECK ((dispatch_state = 'CLAIMED') = (claim_generation IS NOT NULL AND claim_epoch IS NOT NULL AND claim_deadline_at IS NOT NULL)),
  FOREIGN KEY (tenant_id, action_id) REFERENCES action_proposals (tenant_id, id),
  FOREIGN KEY (tenant_id, approval_id) REFERENCES approvals (tenant_id, id),
  FOREIGN KEY (tenant_id, reservation_id) REFERENCES resource_reservations (tenant_id, id));

CREATE TABLE action_attempts (
  tenant_id uuid NOT NULL REFERENCES tenants (id), id uuid NOT NULL,
  created_at timestamptz NOT NULL DEFAULT now(), updated_at timestamptz NOT NULL DEFAULT now(),
  revision bigint NOT NULL DEFAULT 1 CHECK (revision >= 1),
  action_id uuid NOT NULL, attempt_no integer NOT NULL CHECK (attempt_no >= 1),
  state text NOT NULL CHECK (state IN ('CLAIMED','ABORTED_PRE_SEND','NOT_SENT','SUCCESS_REPORTED','FAILED_DEFINITIVE','UNKNOWN')),
  claim_generation bigint NOT NULL, approval_id uuid NULL, started_at timestamptz NOT NULL, finished_at timestamptz NULL,
  error_code text NULL, retryable boolean NULL, external_reference text NULL, worker_identity text NOT NULL,
  PRIMARY KEY (tenant_id, id),
  UNIQUE (tenant_id, action_id, attempt_no), UNIQUE (tenant_id, action_id, id),
  FOREIGN KEY (tenant_id, action_id) REFERENCES action_intents (tenant_id, action_id));

CREATE TABLE receipts (
  tenant_id uuid NOT NULL REFERENCES tenants (id), id uuid NOT NULL,
  created_at timestamptz NOT NULL DEFAULT now(),
  action_id uuid NOT NULL, attempt_id uuid NOT NULL,
  external_reference text NULL, response_digest bytea NULL, response_artifact_id uuid NULL,
  verification_state text NOT NULL CHECK (verification_state IN
    ('PENDING','VERIFIED_SUCCESS','VERIFIED_NO_EFFECT','DISCREPANCY','UNKNOWN')),
  verification_capability_id uuid NULL, verification_evidence jsonb NULL, verified_at timestamptz NULL,
  attested_by uuid NULL, attestation_reason text NULL,
  PRIMARY KEY (tenant_id, id),
  CHECK ((verification_state = 'PENDING') = (verified_at IS NULL)),
  CHECK ((attested_by IS NULL) = (attestation_reason IS NULL)),
  FOREIGN KEY (tenant_id, action_id) REFERENCES action_proposals (tenant_id, id),
  FOREIGN KEY (tenant_id, action_id, attempt_id) REFERENCES action_attempts (tenant_id, action_id, id),
  FOREIGN KEY (tenant_id, verification_capability_id) REFERENCES capabilities (tenant_id, id),
  FOREIGN KEY (tenant_id, response_artifact_id) REFERENCES artifacts (tenant_id, id),
  FOREIGN KEY (tenant_id, attested_by) REFERENCES principals (tenant_id, id));
CREATE INDEX receipts_action_idx ON receipts (tenant_id, action_id, created_at);

CREATE TABLE reconciliations (
  tenant_id uuid NOT NULL REFERENCES tenants (id), id uuid NOT NULL,
  created_at timestamptz NOT NULL DEFAULT now(),
  action_id uuid NOT NULL, run_id uuid NOT NULL, request_no integer NOT NULL CHECK (request_no >= 1),
  resolution text NOT NULL CHECK (resolution IN ('VERIFY_NOW','CONFIRM_SUCCESS','CONFIRM_NO_EFFECT','MARK_FAILED')),
  resolution_basis text NULL CHECK (resolution_basis IN ('VERIFIED','MANUAL_ATTESTATION')),
  state text NOT NULL CHECK (state IN ('PERSISTED','DELIVERED','APPLIED','REJECTED')),
  reason text NOT NULL CHECK (char_length(reason) BETWEEN 1 AND 2000), evidence_refs jsonb NOT NULL DEFAULT '[]',
  requested_by uuid NOT NULL, request_hash bytea NOT NULL, reject_reason_code text NULL, resolved_at timestamptz NULL,
  PRIMARY KEY (tenant_id, id),
  UNIQUE (tenant_id, action_id, request_no),
  CHECK ((state = 'APPLIED') = (resolution_basis IS NOT NULL)),
  CHECK ((state = 'REJECTED') = (reject_reason_code IS NOT NULL)),
  CHECK ((state IN ('APPLIED','REJECTED')) = (resolved_at IS NOT NULL)),
  FOREIGN KEY (tenant_id, run_id, action_id) REFERENCES action_proposals (tenant_id, run_id, id),
  FOREIGN KEY (tenant_id, requested_by) REFERENCES principals (tenant_id, id));
CREATE INDEX reconciliations_action_idx ON reconciliations (tenant_id, action_id, created_at DESC);

-- ---------------------------------------------------------------- 3.10 evaluation
CREATE TABLE eval_datasets (
  tenant_id uuid NOT NULL REFERENCES tenants (id), id uuid NOT NULL,
  created_at timestamptz NOT NULL DEFAULT now(),
  name text NOT NULL, version_no integer NOT NULL, content_hash bytea NOT NULL,
  designation text NOT NULL CHECK (designation IN ('SYNTHETIC','PUBLIC','SANITIZED_FEEDBACK')),
  provenance jsonb NOT NULL, data_handling text NOT NULL, created_by uuid NOT NULL,
  PRIMARY KEY (tenant_id, id), UNIQUE (tenant_id, name, version_no),
  FOREIGN KEY (tenant_id, created_by) REFERENCES principals (tenant_id, id));

CREATE TABLE eval_cases (
  tenant_id uuid NOT NULL REFERENCES tenants (id), id uuid NOT NULL,
  created_at timestamptz NOT NULL DEFAULT now(),
  dataset_id uuid NOT NULL, case_key text NOT NULL,
  split text NOT NULL CHECK (split IN ('TRAIN_DEV','HOLDOUT')), adversarial boolean NOT NULL DEFAULT false,
  input_ref uuid NOT NULL, expected jsonb NOT NULL, assertions jsonb NOT NULL, feedback_id uuid NULL,
  PRIMARY KEY (tenant_id, id), UNIQUE (tenant_id, dataset_id, case_key),
  FOREIGN KEY (tenant_id, dataset_id) REFERENCES eval_datasets (tenant_id, id),
  FOREIGN KEY (tenant_id, input_ref) REFERENCES artifacts (tenant_id, id));

CREATE TABLE eval_runs (
  tenant_id uuid NOT NULL REFERENCES tenants (id), id uuid NOT NULL,
  created_at timestamptz NOT NULL DEFAULT now(), updated_at timestamptz NOT NULL DEFAULT now(),
  revision bigint NOT NULL DEFAULT 1 CHECK (revision >= 1),
  dataset_id uuid NOT NULL, contract_revision_id uuid NOT NULL,
  kind text NOT NULL CHECK (kind IN ('OFFLINE','SHADOW','REGRESSION','ADVERSARIAL','REPLAY')),
  state text NOT NULL CHECK (state IN ('QUEUED','RUNNING','COMPLETED','FAILED','INCONCLUSIVE')),
  dataset_hash bytea NOT NULL, grader_hash bytea NOT NULL, config_hash bytea NOT NULL, snapshot_ref uuid NULL,
  baseline_run_id uuid NULL, replay_marker boolean NOT NULL DEFAULT false, write_count integer NOT NULL DEFAULT 0,
  summary jsonb NULL, environment jsonb NOT NULL, started_at timestamptz NULL, finished_at timestamptz NULL,
  requested_by uuid NOT NULL,
  PRIMARY KEY (tenant_id, id),
  CHECK (kind NOT IN ('SHADOW','REPLAY') OR write_count = 0),
  CHECK ((kind = 'REPLAY') = replay_marker),
  FOREIGN KEY (tenant_id, dataset_id) REFERENCES eval_datasets (tenant_id, id),
  FOREIGN KEY (tenant_id, contract_revision_id) REFERENCES contract_revisions (tenant_id, id),
  FOREIGN KEY (tenant_id, baseline_run_id) REFERENCES eval_runs (tenant_id, id),
  FOREIGN KEY (tenant_id, requested_by) REFERENCES principals (tenant_id, id));

CREATE TABLE eval_results (
  tenant_id uuid NOT NULL REFERENCES tenants (id), id uuid NOT NULL,
  created_at timestamptz NOT NULL DEFAULT now(),
  eval_run_id uuid NOT NULL, case_id uuid NOT NULL,
  outcome text NOT NULL CHECK (outcome IN ('PASS','FAIL','INCONCLUSIVE','ERROR')), reason_code text NULL,
  expected_ref uuid NULL, actual_ref uuid NULL, metrics jsonb NOT NULL, evidence_ref uuid NULL,
  PRIMARY KEY (tenant_id, id), UNIQUE (tenant_id, eval_run_id, case_id),
  FOREIGN KEY (tenant_id, eval_run_id) REFERENCES eval_runs (tenant_id, id),
  FOREIGN KEY (tenant_id, case_id) REFERENCES eval_cases (tenant_id, id));

-- ---------------------------------------------------------------- 3.11 activations
CREATE TABLE activations (
  tenant_id uuid NOT NULL REFERENCES tenants (id), id uuid NOT NULL,
  created_at timestamptz NOT NULL DEFAULT now(), updated_at timestamptz NOT NULL DEFAULT now(),
  revision bigint NOT NULL DEFAULT 1 CHECK (revision >= 1),
  contract_revision_id uuid NOT NULL, scope jsonb NOT NULL, scope_hash bytea NOT NULL,
  manifest jsonb NOT NULL, manifest_hash bytea NOT NULL, hash_version smallint NOT NULL,
  version_vector jsonb NOT NULL, version_vector_hash bytea NOT NULL, revocation_epoch bigint NOT NULL,
  status text NOT NULL CHECK (status IN ('ACTIVE','STALE','REVOKED','EXPIRED')), stale_reason text NULL,
  eval_run_id uuid NOT NULL, approver_principal_id uuid NOT NULL, expires_at timestamptz NOT NULL,
  revoked_by uuid NULL, revoked_at timestamptz NULL, revoke_reason text NULL,
  PRIMARY KEY (tenant_id, id),
  CHECK ((status = 'REVOKED') = (revoked_at IS NOT NULL)),
  FOREIGN KEY (tenant_id, contract_revision_id) REFERENCES contract_revisions (tenant_id, id),
  FOREIGN KEY (tenant_id, eval_run_id) REFERENCES eval_runs (tenant_id, id),
  FOREIGN KEY (tenant_id, approver_principal_id) REFERENCES principals (tenant_id, id));
CREATE UNIQUE INDEX activations_manifest_uq ON activations (tenant_id, manifest_hash) WHERE status = 'ACTIVE';
CREATE INDEX activations_contract_idx ON activations (tenant_id, contract_revision_id, status, expires_at);

CREATE TABLE activation_capabilities (
  tenant_id uuid NOT NULL, activation_id uuid NOT NULL, capability_id uuid NOT NULL,
  PRIMARY KEY (tenant_id, activation_id, capability_id),
  FOREIGN KEY (tenant_id, activation_id) REFERENCES activations (tenant_id, id),
  FOREIGN KEY (tenant_id, capability_id) REFERENCES capabilities (tenant_id, id));

-- ---------------------------------------------------------------- 3.12 events and audit
CREATE TABLE run_events (
  tenant_id uuid NOT NULL, run_id uuid NOT NULL, sequence bigint NOT NULL CHECK (sequence >= 1),
  event_id uuid NOT NULL, type text NOT NULL, occurred_at timestamptz NOT NULL DEFAULT now(),
  control_revision bigint NOT NULL,
  step_id uuid NULL, action_id uuid NULL, attempt_id uuid NULL,
  trace_id text NULL CHECK (trace_id ~ '^[0-9a-f]{32}$'),
  data jsonb NOT NULL DEFAULT '{}' CHECK (pg_column_size(data) <= 8192), data_ref uuid NULL,
  PRIMARY KEY (tenant_id, run_id, sequence), UNIQUE (tenant_id, event_id),
  FOREIGN KEY (tenant_id, run_id) REFERENCES runs (tenant_id, id));

CREATE TABLE audit_events (
  tenant_id uuid NOT NULL REFERENCES tenants (id), id uuid NOT NULL,
  created_at timestamptz NOT NULL DEFAULT now(), occurred_at timestamptz NOT NULL DEFAULT now(),
  run_id uuid NULL, action_id uuid NULL, event_type text NOT NULL,
  actor_kind text NOT NULL CHECK (actor_kind IN ('HUMAN','SERVICE','SYSTEM')), actor_principal_id uuid NULL,
  decision text NULL CHECK (decision IN ('ALLOW','DENY','APPROVAL_REQUIRED','N_A')),
  rule_ids text[] NULL, reason_code text NULL, request_id text NULL,
  trace_id text NULL CHECK (trace_id ~ '^[0-9a-f]{32}$'),
  data jsonb NOT NULL DEFAULT '{}' CHECK (pg_column_size(data) <= 8192), data_ref uuid NULL,
  chain_seq bigint NULL, prev_hash bytea NULL, entry_hash bytea NULL,
  PRIMARY KEY (tenant_id, id));
CREATE INDEX audit_events_time_idx ON audit_events (tenant_id, occurred_at DESC, id DESC);
CREATE INDEX audit_events_run_idx ON audit_events (tenant_id, run_id, occurred_at);
CREATE INDEX audit_events_type_idx ON audit_events (tenant_id, event_type, occurred_at DESC);

CREATE TABLE tenant_events (
  tenant_id uuid NOT NULL REFERENCES tenants (id), sequence bigint NOT NULL CHECK (sequence >= 1), event_id uuid NOT NULL,
  type text NOT NULL CHECK (type IN ('connector.health_changed','activation.changed')),
  subject_type text NOT NULL CHECK (subject_type IN ('CONNECTOR_REVISION','ACTIVATION')), subject_id uuid NOT NULL,
  occurred_at timestamptz NOT NULL DEFAULT now(), trace_id text NULL CHECK (trace_id ~ '^[0-9a-f]{32}$'),
  data jsonb NOT NULL DEFAULT '{}' CHECK (pg_column_size(data) <= 8192),
  PRIMARY KEY (tenant_id, sequence), UNIQUE (tenant_id, event_id));

CREATE TABLE security_audit_events (
  id uuid PRIMARY KEY, occurred_at timestamptz NOT NULL DEFAULT now(),
  event_type text NOT NULL, actor_issuer text NULL, actor_subject text NULL,
  requested_workspace text NULL CHECK (char_length(requested_workspace) <= 63),
  reason_code text NULL, request_id text NULL, trace_id text NULL CHECK (trace_id ~ '^[0-9a-f]{32}$'),
  data jsonb NOT NULL DEFAULT '{}' CHECK (pg_column_size(data) <= 4096));
CREATE INDEX security_audit_events_time_idx ON security_audit_events (occurred_at DESC);

-- ---------------------------------------------------------------- 3.13 feedback, retention, exports
CREATE TABLE feedback (
  tenant_id uuid NOT NULL REFERENCES tenants (id), id uuid NOT NULL,
  created_at timestamptz NOT NULL DEFAULT now(), updated_at timestamptz NOT NULL DEFAULT now(),
  revision bigint NOT NULL DEFAULT 1 CHECK (revision >= 1),
  run_id uuid NULL, action_id uuid NULL,
  kind text NOT NULL CHECK (kind IN ('PLAN','INCORRECT_RESULT','FAILURE','OTHER')),
  annotation text NOT NULL CHECK (char_length(annotation) <= 4000), sanitized boolean NOT NULL DEFAULT false,
  review_state text NOT NULL CHECK (review_state IN ('PENDING','ACCEPTED','REJECTED')),
  reviewed_by uuid NULL, reviewed_at timestamptz NULL, submitted_by uuid NOT NULL, provenance jsonb NOT NULL,
  PRIMARY KEY (tenant_id, id),
  CHECK ((review_state = 'PENDING') = (reviewed_by IS NULL)),
  CHECK (review_state <> 'ACCEPTED' OR sanitized),
  FOREIGN KEY (tenant_id, run_id) REFERENCES runs (tenant_id, id),
  FOREIGN KEY (tenant_id, action_id) REFERENCES action_proposals (tenant_id, id),
  FOREIGN KEY (tenant_id, submitted_by) REFERENCES principals (tenant_id, id));

CREATE TABLE retention_jobs (
  tenant_id uuid NOT NULL REFERENCES tenants (id), id uuid NOT NULL,
  created_at timestamptz NOT NULL DEFAULT now(), updated_at timestamptz NOT NULL DEFAULT now(),
  revision bigint NOT NULL DEFAULT 1 CHECK (revision >= 1),
  retention_class text NOT NULL, target_type text NOT NULL, criteria jsonb NOT NULL,
  state text NOT NULL CHECK (state IN ('SCHEDULED','RUNNING','VERIFIED','FAILED')),
  attempts integer NOT NULL DEFAULT 0, rows_affected bigint NULL, legal_hold_checked_at timestamptz NULL,
  verified_at timestamptz NULL, last_error_code text NULL,
  PRIMARY KEY (tenant_id, id));

CREATE TABLE audit_exports (
  tenant_id uuid NOT NULL REFERENCES tenants (id), id uuid NOT NULL,
  created_at timestamptz NOT NULL DEFAULT now(), updated_at timestamptz NOT NULL DEFAULT now(),
  revision bigint NOT NULL DEFAULT 1 CHECK (revision >= 1),
  requested_by uuid NOT NULL, filter jsonb NOT NULL,
  state text NOT NULL CHECK (state IN ('REQUESTED','RUNNING','READY','FAILED','EXPIRED')),
  artifact_id uuid NULL, row_count bigint NULL, expires_at timestamptz NOT NULL, error_code text NULL,
  PRIMARY KEY (tenant_id, id),
  FOREIGN KEY (tenant_id, requested_by) REFERENCES principals (tenant_id, id),
  FOREIGN KEY (tenant_id, artifact_id) REFERENCES artifacts (tenant_id, id));

-- ---------------------------------------------------------------- deferred composite pointers (circular references)
ALTER TABLE connector_instances ADD CONSTRAINT connector_instances_current_revision_fk
  FOREIGN KEY (tenant_id, current_revision_id) REFERENCES connector_revisions (tenant_id, id)
  DEFERRABLE INITIALLY DEFERRED;
ALTER TABLE contracts ADD CONSTRAINT contracts_latest_published_fk
  FOREIGN KEY (tenant_id, latest_published_revision_id) REFERENCES contract_revisions (tenant_id, id)
  DEFERRABLE INITIALLY DEFERRED;
ALTER TABLE entities ADD CONSTRAINT entities_current_revision_fk
  FOREIGN KEY (tenant_id, id, current_revision_no) REFERENCES entity_revisions (tenant_id, entity_id, revision_no)
  DEFERRABLE INITIALLY DEFERRED;
ALTER TABLE entity_revisions ADD CONSTRAINT entity_revisions_entity_fk
  FOREIGN KEY (tenant_id, entity_id) REFERENCES entities (tenant_id, id)
  DEFERRABLE INITIALLY DEFERRED;
ALTER TABLE entity_revisions ADD CONSTRAINT entity_revisions_created_by_fk
  FOREIGN KEY (tenant_id, created_by) REFERENCES principals (tenant_id, id);
