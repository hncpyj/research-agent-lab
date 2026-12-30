-- DESIGN PROPOSAL ONLY. PostgreSQL 16+. Not an application migration.
-- Validate in a disposable database. Role creation needs an operator account.
CREATE ROLE rlab_api NOLOGIN NOSUPERUSER NOCREATEDB NOCREATEROLE NOBYPASSRLS;
CREATE ROLE rlab_identity NOLOGIN NOSUPERUSER NOCREATEDB NOCREATEROLE NOBYPASSRLS;
CREATE ROLE rlab_worker NOLOGIN NOSUPERUSER NOCREATEDB NOCREATEROLE NOBYPASSRLS;
CREATE ROLE rlab_dispatcher NOLOGIN NOSUPERUSER NOCREATEDB NOCREATEROLE NOBYPASSRLS;
CREATE ROLE rlab_billing NOLOGIN NOSUPERUSER NOCREATEDB NOCREATEROLE NOBYPASSRLS;
CREATE ROLE rlab_purger NOLOGIN NOSUPERUSER NOCREATEDB NOCREATEROLE NOBYPASSRLS;
CREATE ROLE rlab_ops NOLOGIN NOSUPERUSER NOCREATEDB NOCREATEROLE NOBYPASSRLS;
CREATE SCHEMA app;
REVOKE CREATE ON SCHEMA public FROM PUBLIC;
REVOKE ALL ON SCHEMA app FROM PUBLIC;
GRANT USAGE ON SCHEMA app TO rlab_api, rlab_identity, rlab_worker, rlab_dispatcher, rlab_billing, rlab_purger, rlab_ops;

CREATE TABLE app.users (
    id uuid PRIMARY KEY,
    email text NOT NULL,
    email_key text GENERATED ALWAYS AS (lower(btrim(email))) STORED UNIQUE,
    status text NOT NULL DEFAULT 'pending' CHECK (status IN ('pending','active','suspended','deletion_pending','deleted')),
    email_verified_at timestamptz,
    auth_version bigint NOT NULL DEFAULT 1 CHECK (auth_version > 0),
    created_at timestamptz NOT NULL DEFAULT now(),
    deleted_at timestamptz,
    CHECK (position('@' in email) > 1),
    CHECK (status <> 'active' OR email_verified_at IS NOT NULL),
    CHECK ((status = 'deleted') = (deleted_at IS NOT NULL))
);
CREATE TABLE app.password_credentials (
    user_id uuid PRIMARY KEY REFERENCES app.users(id),
    password_hash text NOT NULL,
    updated_at timestamptz NOT NULL DEFAULT now()
);
CREATE TABLE app.auth_sessions (
    id uuid PRIMARY KEY,
    user_id uuid NOT NULL REFERENCES app.users(id),
    token_hash bytea NOT NULL UNIQUE CHECK (octet_length(token_hash)=32),
    auth_version bigint NOT NULL CHECK (auth_version > 0),
    mfa_verified_at timestamptz,
    created_at timestamptz NOT NULL DEFAULT now(),
    expires_at timestamptz NOT NULL,
    revoked_at timestamptz,
    CHECK (expires_at > created_at)
);
CREATE INDEX auth_sessions_user ON app.auth_sessions(user_id, expires_at) WHERE revoked_at IS NULL;
CREATE TABLE app.auth_tokens (
    id uuid PRIMARY KEY,
    user_id uuid NOT NULL REFERENCES app.users(id),
    purpose text NOT NULL CHECK (purpose IN ('verify_email','reset_password')),
    token_hash bytea NOT NULL UNIQUE CHECK (octet_length(token_hash)=32),
    created_at timestamptz NOT NULL DEFAULT now(),
    expires_at timestamptz NOT NULL,
    consumed_at timestamptz,
    CHECK (expires_at > created_at)
);
CREATE UNIQUE INDEX auth_tokens_one_unconsumed ON app.auth_tokens(user_id,purpose) WHERE consumed_at IS NULL;
CREATE TABLE app.mfa_factors (
    id uuid PRIMARY KEY,
    user_id uuid NOT NULL REFERENCES app.users(id),
    encrypted_secret bytea NOT NULL,
    key_version text NOT NULL,
    confirmed_at timestamptz,
    last_accepted_step bigint NOT NULL DEFAULT -1,
    revoked_at timestamptz,
    created_at timestamptz NOT NULL DEFAULT now(),
    UNIQUE(user_id,id)
);
CREATE UNIQUE INDEX mfa_one_active ON app.mfa_factors(user_id) WHERE revoked_at IS NULL;
CREATE TABLE app.mfa_recovery_codes (
    id uuid PRIMARY KEY,
    factor_id uuid NOT NULL REFERENCES app.mfa_factors(id),
    code_hash bytea NOT NULL UNIQUE CHECK(octet_length(code_hash)=32),
    consumed_at timestamptz
);
CREATE TABLE app.platform_role_grants (
    user_id uuid NOT NULL REFERENCES app.users(id),
    role text NOT NULL CHECK(role IN ('operator','billing_support')),
    granted_at timestamptz NOT NULL DEFAULT now(),
    PRIMARY KEY(user_id,role)
);
CREATE TABLE app.auth_throttle_buckets (
    purpose text NOT NULL,
    subject_digest bytea NOT NULL CHECK(octet_length(subject_digest)=32),
    digest_key_version text NOT NULL,
    window_start timestamptz NOT NULL,
    window_end timestamptz NOT NULL,
    attempts integer NOT NULL CHECK(attempts >= 0),
    PRIMARY KEY(purpose,subject_digest,digest_key_version,window_start),
    CHECK(window_end > window_start)
);

CREATE TABLE app.workspaces (
    id uuid PRIMARY KEY,
    owner_user_id uuid NOT NULL REFERENCES app.users(id),
    kind text NOT NULL DEFAULT 'personal' CHECK(kind='personal'),
    default_provider text,
    default_model text,
    model_preferences jsonb NOT NULL DEFAULT '{}' CHECK(jsonb_typeof(model_preferences)='object'),
    created_at timestamptz NOT NULL DEFAULT now(),
    deleted_at timestamptz,
    UNIQUE(id,owner_user_id)
);
CREATE UNIQUE INDEX one_personal_workspace ON app.workspaces(owner_user_id) WHERE deleted_at IS NULL;
CREATE TABLE app.provider_credentials (
    id uuid PRIMARY KEY,
    workspace_id uuid NOT NULL,
    owner_user_id uuid NOT NULL,
    provider text NOT NULL,
    label text NOT NULL CHECK(length(label) BETWEEN 1 AND 120),
    encrypted_secret bytea NOT NULL,
    key_version text NOT NULL,
    secret_format_version integer NOT NULL CHECK(secret_format_version > 0),
    secret_revision bigint NOT NULL DEFAULT 1 CHECK(secret_revision > 0),
    masked_hint text NOT NULL DEFAULT '',
    enabled boolean NOT NULL DEFAULT true,
    is_default boolean NOT NULL DEFAULT false,
    verification_status text NOT NULL DEFAULT 'untested' CHECK(verification_status IN ('untested','valid','invalid','unavailable')),
    created_at timestamptz NOT NULL DEFAULT now(),
    rotated_at timestamptz,
    last_used_at timestamptz,
    revoked_at timestamptz,
    UNIQUE(workspace_id,id),
    UNIQUE(workspace_id,id,provider),
    FOREIGN KEY(workspace_id,owner_user_id) REFERENCES app.workspaces(id,owner_user_id),
    CHECK(NOT is_default OR (enabled AND revoked_at IS NULL))
);
CREATE UNIQUE INDEX credentials_default ON app.provider_credentials(workspace_id,provider) WHERE is_default;

CREATE TABLE app.stored_objects (
    id uuid PRIMARY KEY,
    workspace_id uuid NOT NULL REFERENCES app.workspaces(id),
    kind text NOT NULL CHECK(kind IN ('dataset','paper','report','code','result','log','export')),
    bucket text NOT NULL,
    object_key text NOT NULL,
    storage_version text,
    sha256 bytea NOT NULL CHECK(octet_length(sha256)=32),
    size_bytes bigint NOT NULL CHECK(size_bytes >= 0),
    media_type text NOT NULL,
    state text NOT NULL DEFAULT 'quarantined' CHECK(state IN ('quarantined','ready','deleting','deleted','rejected')),
    created_at timestamptz NOT NULL DEFAULT now(),
    deleted_at timestamptz,
    UNIQUE(workspace_id,id),
    UNIQUE(bucket,object_key),
    CHECK(object_key LIKE ('workspaces/' || workspace_id::text || '/%')),
    CHECK((state='deleted') = (deleted_at IS NOT NULL))
);
CREATE TABLE app.datasets (
    id uuid PRIMARY KEY,
    workspace_id uuid NOT NULL REFERENCES app.workspaces(id),
    object_id uuid NOT NULL,
    label text NOT NULL,
    schema_snapshot jsonb NOT NULL DEFAULT '{}',
    source_url text,
    created_at timestamptz NOT NULL DEFAULT now(),
    UNIQUE(workspace_id,id),
    FOREIGN KEY(workspace_id,object_id) REFERENCES app.stored_objects(workspace_id,id)
);
CREATE TABLE app.projects (
    id uuid PRIMARY KEY,
    workspace_id uuid NOT NULL REFERENCES app.workspaces(id),
    name text NOT NULL CHECK(length(name) BETWEEN 1 AND 120),
    description text NOT NULL DEFAULT '',
    created_at timestamptz NOT NULL DEFAULT now(),
    archived_at timestamptz,
    deleted_at timestamptz,
    UNIQUE(workspace_id,id)
);
CREATE TABLE app.research_sessions (
    id uuid PRIMARY KEY,
    workspace_id uuid NOT NULL REFERENCES app.workspaces(id),
    project_id uuid,
    title text NOT NULL CHECK(length(title) BETWEEN 1 AND 2000),
    state text NOT NULL DEFAULT 'draft' CHECK(state IN ('draft','active','completed','archived','deletion_pending')),
    created_at timestamptz NOT NULL DEFAULT now(),
    deleted_at timestamptz,
    UNIQUE(workspace_id,id),
    FOREIGN KEY(workspace_id,project_id) REFERENCES app.projects(workspace_id,id)
);
CREATE INDEX sessions_listing ON app.research_sessions(workspace_id,created_at DESC) WHERE deleted_at IS NULL;
CREATE INDEX sessions_project ON app.research_sessions(workspace_id,project_id,created_at DESC) WHERE deleted_at IS NULL;
CREATE TABLE app.research_revisions (
    id uuid PRIMARY KEY,
    workspace_id uuid NOT NULL REFERENCES app.workspaces(id),
    session_id uuid NOT NULL,
    version_no integer NOT NULL CHECK(version_no > 0),
    dataset_id uuid,
    canonical_content text NOT NULL,
    content_sha256 bytea NOT NULL CHECK(content_sha256=pg_catalog.sha256(pg_catalog.convert_to(canonical_content,'UTF8'))),
    created_at timestamptz NOT NULL DEFAULT now(),
    UNIQUE(workspace_id,id),
    UNIQUE(workspace_id,session_id,id),
    UNIQUE(workspace_id,session_id,version_no),
    FOREIGN KEY(workspace_id,session_id) REFERENCES app.research_sessions(workspace_id,id),
    FOREIGN KEY(workspace_id,dataset_id) REFERENCES app.datasets(workspace_id,id)
);
CREATE TABLE app.canonical_papers (
    id uuid PRIMARY KEY,
    doi_key text UNIQUE,
    arxiv_key text UNIQUE,
    public_metadata jsonb NOT NULL,
    public_source_url text NOT NULL,
    verified_public_at timestamptz NOT NULL,
    CHECK(doi_key IS NOT NULL OR arxiv_key IS NOT NULL)
);
CREATE TABLE app.research_papers (
    id uuid PRIMARY KEY,
    workspace_id uuid NOT NULL REFERENCES app.workspaces(id),
    session_id uuid NOT NULL,
    canonical_paper_id uuid REFERENCES app.canonical_papers(id),
    bibliographic_snapshot jsonb NOT NULL,
    private_notes text NOT NULL DEFAULT '',
    fulltext_object_id uuid,
    created_at timestamptz NOT NULL DEFAULT now(),
    UNIQUE(workspace_id,id),
    UNIQUE(workspace_id,session_id,id),
    FOREIGN KEY(workspace_id,session_id) REFERENCES app.research_sessions(workspace_id,id),
    FOREIGN KEY(workspace_id,fulltext_object_id) REFERENCES app.stored_objects(workspace_id,id)
);
CREATE TABLE app.hypotheses (
    id uuid PRIMARY KEY,
    workspace_id uuid NOT NULL REFERENCES app.workspaces(id),
    session_id uuid NOT NULL,
    input_revision_id uuid NOT NULL,
    canonical_content text NOT NULL,
    content_sha256 bytea NOT NULL CHECK(content_sha256=pg_catalog.sha256(pg_catalog.convert_to(canonical_content,'UTF8'))),
    created_at timestamptz NOT NULL DEFAULT now(),
    UNIQUE(workspace_id,id),
    UNIQUE(workspace_id,session_id,id),
    FOREIGN KEY(workspace_id,session_id,input_revision_id) REFERENCES app.research_revisions(workspace_id,session_id,id)
);
CREATE TABLE app.artifacts (
    id uuid PRIMARY KEY,
    workspace_id uuid NOT NULL REFERENCES app.workspaces(id),
    session_id uuid NOT NULL,
    kind text NOT NULL,
    stage_key text NOT NULL,
    next_version integer NOT NULL DEFAULT 1 CHECK(next_version > 0),
    created_at timestamptz NOT NULL DEFAULT now(),
    UNIQUE(workspace_id,id),
    UNIQUE(workspace_id,session_id,id),
    UNIQUE(workspace_id,session_id,kind,stage_key),
    FOREIGN KEY(workspace_id,session_id) REFERENCES app.research_sessions(workspace_id,id)
);
CREATE TABLE app.artifact_versions (
    id uuid PRIMARY KEY,
    workspace_id uuid NOT NULL REFERENCES app.workspaces(id),
    session_id uuid NOT NULL,
    artifact_id uuid NOT NULL,
    input_revision_id uuid NOT NULL,
    version_no integer NOT NULL CHECK(version_no > 0),
    canonical_content text NOT NULL,
    content_sha256 bytea NOT NULL CHECK(content_sha256=pg_catalog.sha256(pg_catalog.convert_to(canonical_content,'UTF8'))),
    object_id uuid,
    created_at timestamptz NOT NULL DEFAULT now(),
    UNIQUE(workspace_id,id),
    UNIQUE(workspace_id,session_id,id),
    UNIQUE(workspace_id,session_id,input_revision_id,id),
    UNIQUE(workspace_id,id,content_sha256),
    UNIQUE(workspace_id,artifact_id,version_no),
    FOREIGN KEY(workspace_id,session_id,artifact_id) REFERENCES app.artifacts(workspace_id,session_id,id),
    FOREIGN KEY(workspace_id,session_id,input_revision_id) REFERENCES app.research_revisions(workspace_id,session_id,id),
    FOREIGN KEY(workspace_id,object_id) REFERENCES app.stored_objects(workspace_id,id)
);
CREATE TABLE app.workflow_versions (
    id uuid PRIMARY KEY,
    name text NOT NULL,
    version_no integer NOT NULL CHECK(version_no > 0),
    definition jsonb NOT NULL CHECK(jsonb_typeof(definition)='object'),
    created_at timestamptz NOT NULL DEFAULT now(),
    UNIQUE(name,version_no)
);
CREATE TABLE app.research_runs (
    id uuid PRIMARY KEY,
    workspace_id uuid NOT NULL,
    requested_by uuid NOT NULL,
    session_id uuid NOT NULL,
    input_revision_id uuid NOT NULL,
    workflow_version_id uuid NOT NULL REFERENCES app.workflow_versions(id),
    idempotency_key text NOT NULL,
    request_sha256 bytea NOT NULL CHECK(octet_length(request_sha256)=32),
    state text NOT NULL DEFAULT 'queued' CHECK(state IN ('queued','running','waiting_approval','succeeded','failed','cancel_requested','cancelled')),
    confirmatory boolean NOT NULL DEFAULT false,
    routing_policy text NOT NULL CHECK(routing_policy IN ('direct','adaptive')),
    funding_policy text NOT NULL DEFAULT 'byok_only' CHECK(funding_policy IN ('byok_only','platform_budgeted')),
    created_at timestamptz NOT NULL DEFAULT now(),
    finished_at timestamptz,
    UNIQUE(workspace_id,id),
    UNIQUE(workspace_id,session_id,id),
    UNIQUE(workspace_id,session_id,input_revision_id,id),
    UNIQUE(workspace_id,id,funding_policy),
    UNIQUE(workspace_id,idempotency_key),
    FOREIGN KEY(workspace_id,requested_by) REFERENCES app.workspaces(id,owner_user_id),
    FOREIGN KEY(workspace_id,session_id,input_revision_id) REFERENCES app.research_revisions(workspace_id,session_id,id),
    CHECK(NOT confirmatory OR routing_policy='direct'),
    CHECK(finished_at IS NULL OR finished_at >= created_at)
);
CREATE TABLE app.run_manifests (
    id uuid PRIMARY KEY,
    workspace_id uuid NOT NULL REFERENCES app.workspaces(id),
    run_id uuid NOT NULL,
    canonical_content text NOT NULL,
    content_sha256 bytea NOT NULL CHECK(content_sha256=pg_catalog.sha256(pg_catalog.convert_to(canonical_content,'UTF8'))),
    created_at timestamptz NOT NULL DEFAULT now(),
    UNIQUE(workspace_id,id),
    UNIQUE(workspace_id,run_id),
    UNIQUE(workspace_id,run_id,id),
    FOREIGN KEY(workspace_id,run_id) REFERENCES app.research_runs(workspace_id,id)
);
CREATE TABLE app.run_steps (
    id uuid PRIMARY KEY,
    workspace_id uuid NOT NULL REFERENCES app.workspaces(id),
    run_id uuid NOT NULL,
    session_id uuid NOT NULL,
    input_revision_id uuid NOT NULL,
    stage_key text NOT NULL,
    state text NOT NULL DEFAULT 'blocked' CHECK(state IN ('blocked','ready','queued','running','waiting_approval','succeeded','failed','cancelled')),
    created_at timestamptz NOT NULL DEFAULT now(),
    UNIQUE(workspace_id,id),
    UNIQUE(workspace_id,run_id,id),
    UNIQUE(workspace_id,session_id,id),
    UNIQUE(workspace_id,session_id,input_revision_id,id),
    UNIQUE(workspace_id,run_id,stage_key),
    FOREIGN KEY(workspace_id,session_id,input_revision_id,run_id) REFERENCES app.research_runs(workspace_id,session_id,input_revision_id,id)
);
CREATE TABLE app.approval_requests (
    id uuid PRIMARY KEY,
    workspace_id uuid NOT NULL REFERENCES app.workspaces(id),
    session_id uuid NOT NULL,
    input_revision_id uuid NOT NULL,
    step_id uuid NOT NULL,
    artifact_version_id uuid NOT NULL,
    state text NOT NULL DEFAULT 'pending' CHECK(state IN ('pending','decided','superseded','expired')),
    created_at timestamptz NOT NULL DEFAULT now(),
    UNIQUE(workspace_id,id),
    FOREIGN KEY(workspace_id,session_id,input_revision_id,step_id) REFERENCES app.run_steps(workspace_id,session_id,input_revision_id,id),
    FOREIGN KEY(workspace_id,session_id,input_revision_id,artifact_version_id) REFERENCES app.artifact_versions(workspace_id,session_id,input_revision_id,id)
);
CREATE UNIQUE INDEX approval_one_pending ON app.approval_requests(workspace_id,step_id) WHERE state='pending';
CREATE INDEX approvals_waiting ON app.approval_requests(workspace_id,created_at) WHERE state='pending';
CREATE TABLE app.approval_decisions (
    id uuid PRIMARY KEY,
    workspace_id uuid NOT NULL,
    request_id uuid NOT NULL,
    actor_user_id uuid NOT NULL,
    decision text NOT NULL CHECK(decision IN ('approve','reject','cancel')),
    response jsonb NOT NULL DEFAULT '{}',
    created_at timestamptz NOT NULL DEFAULT now(),
    UNIQUE(workspace_id,id),
    UNIQUE(workspace_id,request_id),
    FOREIGN KEY(workspace_id,request_id) REFERENCES app.approval_requests(workspace_id,id),
    FOREIGN KEY(workspace_id,actor_user_id) REFERENCES app.workspaces(id,owner_user_id)
);
CREATE TABLE app.jobs (
    id uuid PRIMARY KEY,
    workspace_id uuid NOT NULL REFERENCES app.workspaces(id),
    run_id uuid NOT NULL,
    step_id uuid NOT NULL,
    manifest_id uuid,
    generation integer NOT NULL DEFAULT 1 CHECK(generation > 0),
    dispatch_no bigint NOT NULL DEFAULT 1 CHECK(dispatch_no > 0),
    queue_name text NOT NULL CHECK(queue_name IN ('research','sandbox')),
    state text NOT NULL DEFAULT 'queued' CHECK(state IN ('queued','running','retry_wait','waiting_approval','succeeded','failed','cancelled','uncertain')),
    attempt_count integer NOT NULL DEFAULT 0 CHECK(attempt_count >= 0),
    max_attempts integer NOT NULL DEFAULT 3 CHECK(max_attempts BETWEEN 1 AND 20),
    fence_token bigint NOT NULL DEFAULT 0 CHECK(fence_token >= 0),
    leased_by text,
    lease_until timestamptz,
    heartbeat_at timestamptz,
    available_at timestamptz NOT NULL DEFAULT now(),
    cancel_requested_at timestamptz,
    event_sequence bigint NOT NULL DEFAULT 0 CHECK(event_sequence >= 0),
    created_at timestamptz NOT NULL DEFAULT now(),
    UNIQUE(workspace_id,id),
    UNIQUE(workspace_id,run_id,id),
    UNIQUE(workspace_id,step_id,generation),
    FOREIGN KEY(workspace_id,run_id,step_id) REFERENCES app.run_steps(workspace_id,run_id,id),
    FOREIGN KEY(workspace_id,run_id,manifest_id) REFERENCES app.run_manifests(workspace_id,run_id,id),
    CHECK(queue_name <> 'sandbox' OR manifest_id IS NOT NULL),
    CHECK((state='running') = (leased_by IS NOT NULL AND lease_until IS NOT NULL)),
    CHECK((leased_by IS NULL) = (lease_until IS NULL)),
    CHECK(state <> 'running' OR (fence_token > 0 AND attempt_count > 0)),
    CHECK(attempt_count <= max_attempts)
);
CREATE UNIQUE INDEX job_one_live_generation ON app.jobs(workspace_id,step_id) WHERE state IN ('queued','running','retry_wait','waiting_approval','uncertain');
CREATE INDEX jobs_due ON app.jobs(queue_name,available_at) WHERE state IN ('queued','retry_wait');
CREATE INDEX jobs_expired_lease ON app.jobs(lease_until) WHERE state='running';
CREATE TABLE app.job_attempts (
    id uuid PRIMARY KEY,
    workspace_id uuid NOT NULL REFERENCES app.workspaces(id),
    job_id uuid NOT NULL,
    run_id uuid NOT NULL,
    attempt_no integer NOT NULL CHECK(attempt_no > 0),
    fence_token bigint NOT NULL CHECK(fence_token > 0),
    worker_id text NOT NULL,
    state text NOT NULL CHECK(state IN ('running','succeeded','failed','lost','uncertain','waiting_approval')),
    safe_error_code text,
    started_at timestamptz NOT NULL DEFAULT now(),
    finished_at timestamptz,
    UNIQUE(workspace_id,id),
    UNIQUE(workspace_id,run_id,id),
    UNIQUE(workspace_id,job_id,attempt_no),
    UNIQUE(workspace_id,job_id,id),
    UNIQUE(workspace_id,job_id,fence_token),
    FOREIGN KEY(workspace_id,run_id,job_id) REFERENCES app.jobs(workspace_id,run_id,id),
    CHECK(finished_at IS NULL OR finished_at >= started_at)
);
ALTER TABLE app.artifact_versions ADD COLUMN origin text NOT NULL DEFAULT 'manual' CHECK(origin IN ('manual','worker'));
ALTER TABLE app.artifact_versions ADD COLUMN producer_run_id uuid;
ALTER TABLE app.artifact_versions ADD COLUMN producer_attempt_id uuid;
ALTER TABLE app.artifact_versions ADD CONSTRAINT producer_run_fk FOREIGN KEY(workspace_id,session_id,input_revision_id,producer_run_id) REFERENCES app.research_runs(workspace_id,session_id,input_revision_id,id);
ALTER TABLE app.artifact_versions ADD CONSTRAINT producer_attempt_fk FOREIGN KEY(workspace_id,producer_run_id,producer_attempt_id) REFERENCES app.job_attempts(workspace_id,run_id,id);
ALTER TABLE app.artifact_versions ADD CHECK((origin='manual' AND producer_run_id IS NULL AND producer_attempt_id IS NULL) OR (origin='worker' AND producer_run_id IS NOT NULL AND producer_attempt_id IS NOT NULL));
CREATE TABLE app.manifest_artifacts (
    workspace_id uuid NOT NULL REFERENCES app.workspaces(id),
    run_id uuid NOT NULL,
    session_id uuid NOT NULL,
    input_revision_id uuid NOT NULL,
    manifest_id uuid NOT NULL,
    artifact_version_id uuid NOT NULL,
    content_sha256 bytea NOT NULL,
    purpose text NOT NULL,
    PRIMARY KEY(manifest_id,artifact_version_id,purpose),
    FOREIGN KEY(workspace_id,run_id,manifest_id) REFERENCES app.run_manifests(workspace_id,run_id,id),
    FOREIGN KEY(workspace_id,session_id,input_revision_id,run_id) REFERENCES app.research_runs(workspace_id,session_id,input_revision_id,id),
    FOREIGN KEY(workspace_id,session_id,input_revision_id,artifact_version_id) REFERENCES app.artifact_versions(workspace_id,session_id,input_revision_id,id),
    FOREIGN KEY(workspace_id,artifact_version_id,content_sha256) REFERENCES app.artifact_versions(workspace_id,id,content_sha256)
);
CREATE TABLE app.dispatch_outbox (
    id uuid PRIMARY KEY,
    workspace_id uuid NOT NULL REFERENCES app.workspaces(id),
    job_id uuid NOT NULL,
    dispatch_no bigint NOT NULL CHECK(dispatch_no > 0),
    delivery_key uuid NOT NULL UNIQUE,
    available_at timestamptz NOT NULL DEFAULT now(),
    dispatch_attempts integer NOT NULL DEFAULT 0 CHECK(dispatch_attempts >= 0),
    lock_owner text,
    lock_until timestamptz,
    published_at timestamptz,
    created_at timestamptz NOT NULL DEFAULT now(),
    UNIQUE(workspace_id,id),
    UNIQUE(workspace_id,job_id,dispatch_no),
    FOREIGN KEY(workspace_id,job_id) REFERENCES app.jobs(workspace_id,id),
    CHECK((lock_owner IS NULL) = (lock_until IS NULL))
);
CREATE INDEX outbox_pending ON app.dispatch_outbox(available_at) WHERE published_at IS NULL;
CREATE TABLE app.job_events (
    id uuid PRIMARY KEY,
    workspace_id uuid NOT NULL REFERENCES app.workspaces(id),
    job_id uuid NOT NULL,
    sequence_no bigint NOT NULL CHECK(sequence_no > 0),
    event_type text NOT NULL,
    safe_payload jsonb NOT NULL DEFAULT '{}',
    created_at timestamptz NOT NULL DEFAULT now(),
    UNIQUE(workspace_id,id),
    UNIQUE(workspace_id,job_id,sequence_no),
    FOREIGN KEY(workspace_id,job_id) REFERENCES app.jobs(workspace_id,id)
);

CREATE TABLE app.plan_versions (
    id uuid PRIMARY KEY,
    plan_code text NOT NULL,
    version_no integer NOT NULL CHECK(version_no > 0),
    currency text NOT NULL CHECK(currency ~ '^[A-Z]{3}$'),
    price_minor bigint NOT NULL CHECK(price_minor >= 0),
    billing_interval text NOT NULL CHECK(billing_interval IN ('month','year','free')),
    monthly_run_limit bigint CHECK(monthly_run_limit >= 0),
    concurrent_worker_limit integer NOT NULL CHECK(concurrent_worker_limit > 0),
    storage_limit_bytes bigint NOT NULL CHECK(storage_limit_bytes > 0),
    active_project_limit integer CHECK(active_project_limit > 0),
    session_limit bigint NOT NULL CHECK(session_limit > 0),
    feature_flags jsonb NOT NULL DEFAULT '{}' CHECK(jsonb_typeof(feature_flags)='object'),
    created_at timestamptz NOT NULL DEFAULT now(),
    UNIQUE(plan_code,version_no)
);
ALTER TABLE app.workspaces ADD COLUMN base_plan_version_id uuid NOT NULL REFERENCES app.plan_versions(id);
ALTER TABLE app.research_runs ADD COLUMN plan_version_id uuid NOT NULL REFERENCES app.plan_versions(id);
CREATE TABLE app.billing_customers (
    id uuid PRIMARY KEY,
    workspace_id uuid NOT NULL REFERENCES app.workspaces(id),
    provider text NOT NULL,
    external_customer_id text NOT NULL,
    created_at timestamptz NOT NULL DEFAULT now(),
    UNIQUE(workspace_id,id),
    UNIQUE(workspace_id,provider),
    UNIQUE(workspace_id,id,provider),
    UNIQUE(provider,external_customer_id)
);
CREATE TABLE app.subscriptions (
    id uuid PRIMARY KEY,
    workspace_id uuid NOT NULL REFERENCES app.workspaces(id),
    customer_id uuid NOT NULL,
    plan_version_id uuid NOT NULL REFERENCES app.plan_versions(id),
    provider text NOT NULL,
    external_subscription_id text NOT NULL,
    state text NOT NULL CHECK(state IN ('incomplete','trialing','active','past_due','paused','cancelled','unpaid')),
    period_start timestamptz NOT NULL,
    period_end timestamptz NOT NULL,
    cancel_at_period_end boolean NOT NULL DEFAULT false,
    provider_snapshot_version text,
    synced_at timestamptz,
    created_at timestamptz NOT NULL DEFAULT now(),
    UNIQUE(workspace_id,id),
    UNIQUE(workspace_id,id,customer_id,provider),
    UNIQUE(provider,external_subscription_id),
    FOREIGN KEY(workspace_id,customer_id,provider) REFERENCES app.billing_customers(workspace_id,id,provider),
    CHECK(period_end > period_start)
);
ALTER TABLE app.workspaces ADD COLUMN effective_subscription_id uuid;
ALTER TABLE app.workspaces ADD CONSTRAINT workspace_subscription_fk FOREIGN KEY(id,effective_subscription_id) REFERENCES app.subscriptions(workspace_id,id) DEFERRABLE INITIALLY DEFERRED;
CREATE TABLE app.invoices (
    id uuid PRIMARY KEY,
    workspace_id uuid NOT NULL REFERENCES app.workspaces(id),
    customer_id uuid NOT NULL,
    subscription_id uuid,
    provider text NOT NULL,
    external_invoice_id text NOT NULL,
    currency text NOT NULL CHECK(currency ~ '^[A-Z]{3}$'),
    total_minor bigint NOT NULL CHECK(total_minor >= 0),
    state text NOT NULL CHECK(state IN ('draft','open','paid','void','uncollectible')),
    issued_at timestamptz NOT NULL,
    created_at timestamptz NOT NULL DEFAULT now(),
    UNIQUE(workspace_id,id),
    UNIQUE(workspace_id,id,currency),
    UNIQUE(workspace_id,id,currency,provider),
    UNIQUE(provider,external_invoice_id),
    FOREIGN KEY(workspace_id,customer_id,provider) REFERENCES app.billing_customers(workspace_id,id,provider),
    FOREIGN KEY(workspace_id,subscription_id,customer_id,provider) REFERENCES app.subscriptions(workspace_id,id,customer_id,provider)
);
CREATE TABLE app.payment_transactions (
    id uuid PRIMARY KEY,
    workspace_id uuid NOT NULL REFERENCES app.workspaces(id),
    invoice_id uuid NOT NULL,
    provider text NOT NULL,
    external_transaction_id text NOT NULL,
    kind text NOT NULL CHECK(kind IN ('charge','refund','chargeback','reversal')),
    state text NOT NULL CHECK(state IN ('pending','succeeded','failed')),
    currency text NOT NULL CHECK(currency ~ '^[A-Z]{3}$'),
    amount_minor bigint NOT NULL CHECK(amount_minor > 0),
    occurred_at timestamptz NOT NULL,
    created_at timestamptz NOT NULL DEFAULT now(),
    UNIQUE(workspace_id,id),
    UNIQUE(provider,external_transaction_id,kind),
    FOREIGN KEY(workspace_id,invoice_id,currency,provider) REFERENCES app.invoices(workspace_id,id,currency,provider)
);
CREATE INDEX invoices_listing ON app.invoices(workspace_id,issued_at DESC);
CREATE INDEX payments_invoice ON app.payment_transactions(workspace_id,invoice_id,created_at);
CREATE TABLE app.billing_webhook_inbox (
    id uuid PRIMARY KEY,
    provider text NOT NULL,
    external_event_id text NOT NULL,
    external_object_type text NOT NULL,
    external_object_id text NOT NULL,
    body_sha256 bytea NOT NULL CHECK(octet_length(body_sha256)=32),
    signature_verified_at timestamptz NOT NULL,
    occurred_at timestamptz,
    received_at timestamptz NOT NULL DEFAULT now(),
    state text NOT NULL DEFAULT 'pending' CHECK(state IN ('pending','processing','processed','retry_wait','rejected')),
    fence_token bigint NOT NULL DEFAULT 0 CHECK(fence_token >= 0),
    lease_until timestamptz,
    processed_at timestamptz,
    UNIQUE(provider,external_event_id)
);
CREATE TABLE app.provider_invocations (
    id uuid PRIMARY KEY,
    workspace_id uuid NOT NULL REFERENCES app.workspaces(id),
    job_id uuid NOT NULL,
    run_id uuid NOT NULL,
    attempt_id uuid NOT NULL,
    logical_request_key text NOT NULL,
    request_sha256 bytea NOT NULL CHECK(octet_length(request_sha256)=32),
    provider text NOT NULL,
    selected_model text NOT NULL,
    actual_model text,
    funding_source text NOT NULL CHECK(funding_source IN ('byok','platform')),
    funding_policy text NOT NULL DEFAULT 'byok_only',
    credential_id uuid,
    credential_revision bigint CHECK(credential_revision > 0),
    platform_secret_alias text,
    provider_request_id text,
    state text NOT NULL DEFAULT 'prepared' CHECK(state IN ('prepared','submitted','succeeded','failed','unknown')),
    response_object_id uuid,
    created_at timestamptz NOT NULL DEFAULT now(),
    UNIQUE(workspace_id,id),
    UNIQUE(workspace_id,id,funding_source),
    UNIQUE(workspace_id,id,job_id),
    UNIQUE(workspace_id,logical_request_key),
    FOREIGN KEY(workspace_id,run_id,job_id) REFERENCES app.jobs(workspace_id,run_id,id),
    FOREIGN KEY(workspace_id,run_id,funding_policy) REFERENCES app.research_runs(workspace_id,id,funding_policy),
    FOREIGN KEY(workspace_id,job_id,attempt_id) REFERENCES app.job_attempts(workspace_id,job_id,id),
    FOREIGN KEY(workspace_id,credential_id,provider) REFERENCES app.provider_credentials(workspace_id,id,provider),
    FOREIGN KEY(workspace_id,response_object_id) REFERENCES app.stored_objects(workspace_id,id),
    CHECK((funding_source='byok' AND credential_id IS NOT NULL AND credential_revision IS NOT NULL AND platform_secret_alias IS NULL) OR (funding_source='platform' AND credential_id IS NULL AND credential_revision IS NULL AND platform_secret_alias IS NOT NULL)),
    CHECK(funding_policy='platform_budgeted' OR funding_source='byok')
);
CREATE TABLE app.provider_submissions (
    id uuid PRIMARY KEY,
    workspace_id uuid NOT NULL REFERENCES app.workspaces(id),
    invocation_id uuid NOT NULL,
    job_id uuid NOT NULL,
    attempt_id uuid NOT NULL,
    submission_no integer NOT NULL CHECK(submission_no > 0),
    provider_request_id text,
    actual_provider text,
    actual_model text,
    state text NOT NULL DEFAULT 'prepared' CHECK(state IN ('prepared','submitted','succeeded','definite_failure','unknown')),
    submitted_at timestamptz,
    finished_at timestamptz,
    created_at timestamptz NOT NULL DEFAULT now(),
    UNIQUE(workspace_id,id),
    UNIQUE(workspace_id,invocation_id,id),
    UNIQUE(workspace_id,invocation_id,submission_no),
    FOREIGN KEY(workspace_id,invocation_id,job_id) REFERENCES app.provider_invocations(workspace_id,id,job_id),
    FOREIGN KEY(workspace_id,job_id,attempt_id) REFERENCES app.job_attempts(workspace_id,job_id,id),
    CHECK(finished_at IS NULL OR finished_at >= created_at)
);
CREATE INDEX invocations_job ON app.provider_invocations(workspace_id,job_id,created_at);
CREATE UNIQUE INDEX one_unresolved_or_successful_submission ON app.provider_submissions(workspace_id,invocation_id) WHERE state IN ('prepared','submitted','succeeded','unknown');
CREATE TABLE app.usage_records (
    id uuid PRIMARY KEY,
    workspace_id uuid NOT NULL REFERENCES app.workspaces(id),
    invocation_id uuid NOT NULL,
    submission_id uuid NOT NULL,
    revision_no integer NOT NULL CHECK(revision_no > 0),
    input_tokens bigint CHECK(input_tokens >= 0),
    output_tokens bigint CHECK(output_tokens >= 0),
    cost_status text NOT NULL CHECK(cost_status IN ('known','estimated','unknown')),
    cost_amount numeric(24,10),
    currency text NOT NULL CHECK(currency ~ '^[A-Z]{3}$'),
    created_at timestamptz NOT NULL DEFAULT now(),
    UNIQUE(workspace_id,id),
    UNIQUE(workspace_id,submission_id,revision_no),
    FOREIGN KEY(workspace_id,invocation_id,submission_id) REFERENCES app.provider_submissions(workspace_id,invocation_id,id),
    CHECK((cost_status='unknown' AND cost_amount IS NULL) OR (cost_status IN ('known','estimated') AND cost_amount IS NOT NULL AND cost_amount >= 0))
);
CREATE VIEW app.current_usage_records WITH (security_invoker=true) AS
    SELECT DISTINCT ON (workspace_id,submission_id) * FROM app.usage_records ORDER BY workspace_id,submission_id,revision_no DESC;

CREATE TABLE app.quota_counters (
    id uuid PRIMARY KEY,
    workspace_id uuid NOT NULL REFERENCES app.workspaces(id),
    plan_version_id uuid NOT NULL REFERENCES app.plan_versions(id),
    resource text NOT NULL CHECK(resource IN ('research_runs','worker_slots','stored_bytes','research_sessions')),
    period_key text NOT NULL,
    period_start timestamptz,
    period_end timestamptz,
    limit_units bigint CHECK(limit_units >= 0),
    reserved_units bigint NOT NULL DEFAULT 0 CHECK(reserved_units >= 0),
    consumed_units bigint NOT NULL DEFAULT 0 CHECK(consumed_units >= 0),
    created_at timestamptz NOT NULL DEFAULT now(),
    UNIQUE(workspace_id,id),
    UNIQUE(workspace_id,id,resource),
    UNIQUE(workspace_id,resource,period_key),
    CHECK((period_key='lifetime' AND period_start IS NULL AND period_end IS NULL) OR (period_key<>'lifetime' AND period_start IS NOT NULL AND period_end IS NOT NULL AND period_end>period_start))
);
CREATE TABLE app.quota_reservations (
    id uuid PRIMARY KEY,
    workspace_id uuid NOT NULL REFERENCES app.workspaces(id),
    counter_id uuid NOT NULL,
    resource text NOT NULL,
    operation_key text NOT NULL,
    run_id uuid,
    job_id uuid,
    object_id uuid,
    session_id uuid,
    units bigint NOT NULL CHECK(units > 0),
    state text NOT NULL DEFAULT 'held' CHECK(state IN ('held','consumed','released')),
    created_at timestamptz NOT NULL DEFAULT now(),
    settled_at timestamptz,
    UNIQUE(workspace_id,id),
    UNIQUE(workspace_id,operation_key),
    FOREIGN KEY(workspace_id,counter_id,resource) REFERENCES app.quota_counters(workspace_id,id,resource),
    FOREIGN KEY(workspace_id,run_id) REFERENCES app.research_runs(workspace_id,id),
    FOREIGN KEY(workspace_id,job_id) REFERENCES app.jobs(workspace_id,id),
    FOREIGN KEY(workspace_id,object_id) REFERENCES app.stored_objects(workspace_id,id),
    FOREIGN KEY(workspace_id,session_id) REFERENCES app.research_sessions(workspace_id,id),
    CHECK((resource='research_runs' AND run_id IS NOT NULL AND job_id IS NULL AND object_id IS NULL AND session_id IS NULL) OR (resource='worker_slots' AND job_id IS NOT NULL AND run_id IS NULL AND object_id IS NULL AND session_id IS NULL) OR (resource='stored_bytes' AND object_id IS NOT NULL AND run_id IS NULL AND job_id IS NULL AND session_id IS NULL) OR (resource='research_sessions' AND session_id IS NOT NULL AND run_id IS NULL AND job_id IS NULL AND object_id IS NULL))
);
CREATE TABLE app.platform_budget_windows (
    id uuid PRIMARY KEY,
    currency text NOT NULL CHECK(currency ~ '^[A-Z]{3}$'),
    period_start timestamptz NOT NULL,
    period_end timestamptz NOT NULL,
    limit_amount numeric(24,10) NOT NULL CHECK(limit_amount >= 0),
    reserved_amount numeric(24,10) NOT NULL DEFAULT 0 CHECK(reserved_amount >= 0),
    spent_amount numeric(24,10) NOT NULL DEFAULT 0 CHECK(spent_amount >= 0),
    UNIQUE(id,currency),
    UNIQUE(currency,period_start),
    CHECK(period_end > period_start)
);
CREATE TABLE app.workspace_budget_windows (
    id uuid PRIMARY KEY,
    workspace_id uuid NOT NULL REFERENCES app.workspaces(id),
    funding_source text NOT NULL CHECK(funding_source IN ('byok','platform')),
    currency text NOT NULL CHECK(currency ~ '^[A-Z]{3}$'),
    period_start timestamptz NOT NULL,
    period_end timestamptz NOT NULL,
    limit_amount numeric(24,10) NOT NULL CHECK(limit_amount >= 0),
    reserved_amount numeric(24,10) NOT NULL DEFAULT 0 CHECK(reserved_amount >= 0),
    spent_amount numeric(24,10) NOT NULL DEFAULT 0 CHECK(spent_amount >= 0),
    created_at timestamptz NOT NULL DEFAULT now(),
    UNIQUE(workspace_id,id),
    UNIQUE(workspace_id,id,funding_source,currency),
    UNIQUE(workspace_id,funding_source,currency,period_start),
    CHECK(period_end > period_start)
);
CREATE TABLE app.budget_reservations (
    id uuid PRIMARY KEY,
    workspace_id uuid NOT NULL REFERENCES app.workspaces(id),
    invocation_id uuid NOT NULL,
    funding_source text NOT NULL,
    workspace_window_id uuid NOT NULL,
    platform_window_id uuid,
    currency text NOT NULL,
    reserved_amount numeric(24,10) NOT NULL CHECK(reserved_amount >= 0),
    actual_amount numeric(24,10) CHECK(actual_amount >= 0),
    state text NOT NULL DEFAULT 'held' CHECK(state IN ('held','settled','released','uncertain')),
    created_at timestamptz NOT NULL DEFAULT now(),
    UNIQUE(workspace_id,id),
    UNIQUE(workspace_id,invocation_id),
    FOREIGN KEY(workspace_id,invocation_id,funding_source) REFERENCES app.provider_invocations(workspace_id,id,funding_source),
    FOREIGN KEY(workspace_id,workspace_window_id,funding_source,currency) REFERENCES app.workspace_budget_windows(workspace_id,id,funding_source,currency),
    FOREIGN KEY(platform_window_id,currency) REFERENCES app.platform_budget_windows(id,currency),
    CHECK((funding_source='platform') = (platform_window_id IS NOT NULL)),
    CHECK(state <> 'settled' OR actual_amount IS NOT NULL)
);

CREATE TABLE app.audit_events (
    id uuid PRIMARY KEY,
    workspace_id uuid REFERENCES app.workspaces(id),
    actor_user_id uuid REFERENCES app.users(id),
    actor_kind text NOT NULL CHECK(actor_kind IN ('user','service','operator')),
    action text NOT NULL,
    resource_type text NOT NULL,
    resource_id uuid,
    safe_metadata jsonb NOT NULL DEFAULT '{}',
    created_at timestamptz NOT NULL DEFAULT now()
);
CREATE INDEX audit_timeline ON app.audit_events(workspace_id,created_at DESC);
CREATE INDEX audit_actor ON app.audit_events(actor_user_id,created_at DESC);
CREATE TABLE app.deletion_requests (
    id uuid PRIMARY KEY,
    workspace_id uuid NOT NULL,
    requested_by uuid NOT NULL,
    scope text NOT NULL CHECK(scope IN ('workspace','research')),
    session_id uuid,
    state text NOT NULL DEFAULT 'requested' CHECK(state IN ('requested','grace','processing','completed','failed','cancelled')),
    execute_after timestamptz NOT NULL,
    hold_until timestamptz,
    created_at timestamptz NOT NULL DEFAULT now(),
    completed_at timestamptz,
    UNIQUE(workspace_id,id),
    FOREIGN KEY(workspace_id,requested_by) REFERENCES app.workspaces(id,owner_user_id),
    FOREIGN KEY(workspace_id,session_id) REFERENCES app.research_sessions(workspace_id,id),
    CHECK((scope='research') = (session_id IS NOT NULL)),
    CHECK(execute_after >= created_at)
);
CREATE TABLE app.source_access_windows (
    source text PRIMARY KEY,
    next_allowed_at timestamptz NOT NULL DEFAULT now(),
    blocked_until timestamptz,
    safe_reason_code text,
    updated_at timestamptz NOT NULL DEFAULT now()
);

CREATE FUNCTION app.actor_id() RETURNS uuid LANGUAGE sql STABLE SET search_path=pg_catalog AS
    $$ SELECT NULLIF(current_setting('app.actor_user_id',true),'')::uuid $$;
REVOKE ALL ON FUNCTION app.actor_id() FROM PUBLIC;
GRANT EXECUTE ON FUNCTION app.actor_id() TO rlab_api;

ALTER TABLE app.users ENABLE ROW LEVEL SECURITY;
ALTER TABLE app.users FORCE ROW LEVEL SECURITY;
CREATE POLICY users_self ON app.users TO rlab_api USING(id=app.actor_id()) WITH CHECK(id=app.actor_id());
CREATE POLICY users_identity ON app.users TO rlab_identity USING(true) WITH CHECK(true);
CREATE POLICY users_worker ON app.users TO rlab_worker USING(true);
ALTER TABLE app.workspaces ENABLE ROW LEVEL SECURITY;
ALTER TABLE app.workspaces FORCE ROW LEVEL SECURITY;
CREATE POLICY workspace_owner ON app.workspaces TO rlab_api
    USING(owner_user_id=app.actor_id() AND deleted_at IS NULL AND EXISTS(SELECT 1 FROM app.users u WHERE u.id=app.actor_id() AND u.status='active'))
    WITH CHECK(owner_user_id=app.actor_id() AND deleted_at IS NULL AND EXISTS(SELECT 1 FROM app.users u WHERE u.id=app.actor_id() AND u.status='active'));
CREATE POLICY workspace_worker ON app.workspaces TO rlab_worker USING(true) WITH CHECK(true);
CREATE POLICY workspace_billing ON app.workspaces TO rlab_billing USING(true) WITH CHECK(true);

DO $$
DECLARE t text;
BEGIN
    FOREACH t IN ARRAY ARRAY[
        'provider_credentials','stored_objects','datasets','projects','research_sessions','research_revisions',
        'research_papers','hypotheses','artifacts','artifact_versions','research_runs','run_manifests','manifest_artifacts','run_steps',
        'approval_requests','approval_decisions','jobs','job_attempts','dispatch_outbox','job_events',
        'billing_customers','subscriptions','invoices','payment_transactions','provider_invocations','provider_submissions','usage_records',
        'quota_counters','quota_reservations','workspace_budget_windows','budget_reservations','audit_events','deletion_requests'
    ] LOOP
        EXECUTE format('ALTER TABLE app.%I ENABLE ROW LEVEL SECURITY',t);
        EXECUTE format('ALTER TABLE app.%I FORCE ROW LEVEL SECURITY',t);
        EXECUTE format('CREATE POLICY tenant_owner ON app.%I TO rlab_api USING (EXISTS(SELECT 1 FROM app.workspaces w WHERE w.id=workspace_id)) WITH CHECK (EXISTS(SELECT 1 FROM app.workspaces w WHERE w.id=workspace_id))',t);
        EXECUTE format('CREATE POLICY trusted_worker ON app.%I TO rlab_worker USING(true) WITH CHECK(true)',t);
        EXECUTE format('CREATE POLICY billing_service ON app.%I TO rlab_billing USING(true) WITH CHECK(true)',t);
        EXECUTE format('CREATE POLICY dispatcher_service ON app.%I TO rlab_dispatcher USING(true) WITH CHECK(true)',t);
    END LOOP;
END $$;
CREATE POLICY identity_audit ON app.audit_events TO rlab_identity WITH CHECK(workspace_id IS NULL AND actor_kind='service');
CREATE POLICY operator_audit ON app.audit_events TO rlab_ops USING(true);
DROP POLICY tenant_owner ON app.artifact_versions;
CREATE POLICY tenant_owner ON app.artifact_versions TO rlab_api
    USING(EXISTS(SELECT 1 FROM app.workspaces w WHERE w.id=workspace_id))
    WITH CHECK(origin='manual' AND EXISTS(SELECT 1 FROM app.workspaces w WHERE w.id=workspace_id));
DROP POLICY trusted_worker ON app.artifact_versions;
CREATE POLICY trusted_worker ON app.artifact_versions TO rlab_worker USING(true) WITH CHECK(origin='worker');

GRANT SELECT(id,email,email_key,status,email_verified_at,auth_version,created_at,deleted_at) ON app.users TO rlab_api;
GRANT SELECT(id,status,deleted_at) ON app.users TO rlab_worker;
GRANT SELECT,INSERT,UPDATE ON app.users TO rlab_identity;
GRANT SELECT,INSERT,UPDATE ON app.password_credentials,app.auth_sessions,app.auth_tokens,app.mfa_factors,app.mfa_recovery_codes TO rlab_identity;
GRANT SELECT,INSERT,UPDATE ON app.auth_throttle_buckets TO rlab_identity;
GRANT SELECT ON app.platform_role_grants TO rlab_identity;
GRANT INSERT ON app.audit_events TO rlab_identity;
GRANT SELECT ON app.workspaces,app.workflow_versions,app.canonical_papers,app.plan_versions TO rlab_api;
GRANT SELECT,INSERT,UPDATE ON app.projects,app.research_sessions,app.artifacts,app.research_runs,app.run_steps,app.approval_requests,app.jobs,app.dispatch_outbox,app.deletion_requests TO rlab_api;
GRANT SELECT,INSERT ON app.research_revisions,app.hypotheses,app.artifact_versions,app.approval_decisions,app.audit_events TO rlab_api;
GRANT SELECT ON app.stored_objects,app.datasets,app.research_papers,app.run_manifests,app.manifest_artifacts,app.job_attempts,app.job_events,app.billing_customers,app.subscriptions,app.invoices,app.payment_transactions,app.provider_invocations,app.provider_submissions,app.usage_records,app.current_usage_records,app.quota_counters,app.quota_reservations,app.workspace_budget_windows,app.budget_reservations TO rlab_api;
GRANT SELECT(id,workspace_id,owner_user_id,provider,label,key_version,secret_format_version,secret_revision,masked_hint,enabled,is_default,verification_status,created_at,rotated_at,last_used_at,revoked_at),INSERT ON app.provider_credentials TO rlab_api;
GRANT UPDATE(label,encrypted_secret,key_version,secret_format_version,secret_revision,masked_hint,enabled,is_default,revoked_at,rotated_at) ON app.provider_credentials TO rlab_api;
GRANT SELECT ON app.workspaces,app.workflow_versions,app.canonical_papers,app.plan_versions TO rlab_worker;
GRANT SELECT,INSERT,UPDATE ON app.stored_objects,app.datasets,app.research_papers,app.artifacts,app.research_runs,app.run_steps,app.approval_requests,app.jobs,app.job_attempts,app.provider_invocations,app.provider_submissions,app.quota_reservations,app.budget_reservations TO rlab_worker;
GRANT SELECT,INSERT,UPDATE ON app.source_access_windows TO rlab_worker;
GRANT SELECT ON app.provider_credentials,app.quota_counters,app.platform_budget_windows,app.workspace_budget_windows TO rlab_worker;
GRANT UPDATE(last_used_at,verification_status) ON app.provider_credentials TO rlab_worker;
GRANT UPDATE(reserved_units,consumed_units) ON app.quota_counters TO rlab_worker;
GRANT UPDATE(reserved_amount,spent_amount) ON app.platform_budget_windows,app.workspace_budget_windows TO rlab_worker;
GRANT SELECT,INSERT ON app.artifact_versions,app.run_manifests,app.manifest_artifacts,app.job_events,app.usage_records,app.audit_events TO rlab_worker;
GRANT SELECT ON app.research_sessions,app.research_revisions,app.hypotheses,app.approval_decisions,app.current_usage_records TO rlab_worker;
GRANT INSERT ON app.hypotheses TO rlab_worker;
REVOKE UPDATE ON app.datasets FROM rlab_worker;
GRANT SELECT,UPDATE ON app.dispatch_outbox TO rlab_dispatcher;
GRANT SELECT(id,workspace_id,generation,dispatch_no,state,queue_name) ON app.jobs TO rlab_dispatcher;
GRANT SELECT,INSERT,UPDATE ON app.billing_customers,app.subscriptions,app.invoices,app.payment_transactions,app.billing_webhook_inbox TO rlab_billing;
GRANT SELECT ON app.plan_versions,app.workspaces TO rlab_billing;
GRANT UPDATE(effective_subscription_id) ON app.workspaces TO rlab_billing;
GRANT SELECT ON app.quota_counters TO rlab_billing;
GRANT UPDATE(plan_version_id,limit_units) ON app.quota_counters TO rlab_billing;
GRANT SELECT,INSERT ON app.audit_events TO rlab_billing;
GRANT SELECT ON app.deletion_requests TO rlab_purger;
GRANT SELECT ON app.billing_webhook_inbox TO rlab_ops;
GRANT SELECT ON app.audit_events TO rlab_ops;

CREATE FUNCTION app.reject_content_update() RETURNS trigger LANGUAGE plpgsql SET search_path=pg_catalog AS $$
BEGIN
    RAISE EXCEPTION 'Versioned content is immutable; insert a new version' USING ERRCODE='23514';
END $$;
DO $$
DECLARE t text;
BEGIN
    FOREACH t IN ARRAY ARRAY['research_revisions','datasets','hypotheses','artifact_versions','workflow_versions','run_manifests','approval_decisions','plan_versions','usage_records','job_events'] LOOP
        EXECUTE format('CREATE TRIGGER immutable_content BEFORE UPDATE ON app.%I FOR EACH ROW EXECUTE FUNCTION app.reject_content_update()',t);
    END LOOP;
END $$;
CREATE FUNCTION app.seal_object_identity() RETURNS trigger LANGUAGE plpgsql SET search_path=pg_catalog AS $$
BEGIN
    IF (OLD.state='ready' AND NEW.state NOT IN ('ready','deleting')) OR
       (OLD.state='deleting' AND NEW.state NOT IN ('deleting','deleted')) OR
       (OLD.state='deleted' AND NEW.state<>'deleted') OR
       (OLD.state='rejected' AND NEW.state NOT IN ('rejected','deleting')) THEN
        RAISE EXCEPTION 'Invalid object lifecycle transition' USING ERRCODE='23514';
    END IF;
    IF OLD.state <> 'quarantined' AND
       ROW(OLD.id,OLD.workspace_id,OLD.bucket,OLD.object_key,OLD.storage_version,OLD.sha256,OLD.size_bytes,OLD.kind,OLD.media_type)
       IS DISTINCT FROM ROW(NEW.id,NEW.workspace_id,NEW.bucket,NEW.object_key,NEW.storage_version,NEW.sha256,NEW.size_bytes,NEW.kind,NEW.media_type) THEN
        RAISE EXCEPTION 'Stored object identity is immutable after quarantine' USING ERRCODE='23514';
    END IF;
    RETURN NEW;
END $$;
CREATE TRIGGER immutable_object BEFORE UPDATE ON app.stored_objects FOR EACH ROW EXECUTE FUNCTION app.seal_object_identity();
CREATE FUNCTION app.validate_revision_dataset() RETURNS trigger LANGUAGE plpgsql SET search_path=pg_catalog AS $$
DECLARE object_state text;
BEGIN
    IF NEW.dataset_id IS NOT NULL THEN
        SELECT o.state INTO object_state FROM app.datasets d JOIN app.stored_objects o
            ON o.workspace_id=d.workspace_id AND o.id=d.object_id
            WHERE d.workspace_id=NEW.workspace_id AND d.id=NEW.dataset_id;
        IF object_state IS DISTINCT FROM 'ready' THEN
            RAISE EXCEPTION 'A frozen input requires a ready dataset object' USING ERRCODE='23514';
        END IF;
    END IF;
    RETURN NEW;
END $$;
CREATE TRIGGER ready_dataset BEFORE INSERT ON app.research_revisions FOR EACH ROW EXECUTE FUNCTION app.validate_revision_dataset();
CREATE FUNCTION app.seal_payment_fact() RETURNS trigger LANGUAGE plpgsql SET search_path=pg_catalog AS $$
BEGIN
    IF ROW(OLD.workspace_id,OLD.invoice_id,OLD.provider,OLD.external_transaction_id,OLD.kind,OLD.currency,OLD.amount_minor,OLD.occurred_at)
       IS DISTINCT FROM ROW(NEW.workspace_id,NEW.invoice_id,NEW.provider,NEW.external_transaction_id,NEW.kind,NEW.currency,NEW.amount_minor,NEW.occurred_at)
       OR (OLD.state <> 'pending' AND NEW.state <> OLD.state) THEN
        RAISE EXCEPTION 'Payment facts are immutable; append a refund or reversal' USING ERRCODE='23514';
    END IF;
    RETURN NEW;
END $$;
CREATE TRIGGER immutable_payment_fact BEFORE UPDATE ON app.payment_transactions FOR EACH ROW EXECUTE FUNCTION app.seal_payment_fact();
CREATE FUNCTION app.seal_run_identity() RETURNS trigger LANGUAGE plpgsql SET search_path=pg_catalog AS $$
BEGIN
    IF ROW(OLD.id,OLD.workspace_id,OLD.requested_by,OLD.session_id,OLD.input_revision_id,OLD.workflow_version_id,OLD.idempotency_key,OLD.request_sha256,OLD.confirmatory,OLD.routing_policy,OLD.funding_policy,OLD.plan_version_id)
       IS DISTINCT FROM ROW(NEW.id,NEW.workspace_id,NEW.requested_by,NEW.session_id,NEW.input_revision_id,NEW.workflow_version_id,NEW.idempotency_key,NEW.request_sha256,NEW.confirmatory,NEW.routing_policy,NEW.funding_policy,NEW.plan_version_id) THEN
        RAISE EXCEPTION 'Run identity is immutable; create a new run' USING ERRCODE='23514';
    END IF;
    RETURN NEW;
END $$;
CREATE TRIGGER immutable_run BEFORE UPDATE ON app.research_runs FOR EACH ROW EXECUTE FUNCTION app.seal_run_identity();
CREATE FUNCTION app.guard_job_update() RETURNS trigger LANGUAGE plpgsql SET search_path=pg_catalog AS $$
BEGIN
    IF ROW(OLD.id,OLD.workspace_id,OLD.run_id,OLD.step_id,OLD.manifest_id,OLD.generation,OLD.queue_name,OLD.max_attempts)
       IS DISTINCT FROM ROW(NEW.id,NEW.workspace_id,NEW.run_id,NEW.step_id,NEW.manifest_id,NEW.generation,NEW.queue_name,NEW.max_attempts) THEN
        RAISE EXCEPTION 'Job inputs are immutable' USING ERRCODE='23514';
    END IF;
    IF NEW.fence_token < OLD.fence_token OR NEW.dispatch_no < OLD.dispatch_no OR NEW.attempt_count < OLD.attempt_count OR
       (NEW.fence_token <> OLD.fence_token AND NEW.attempt_count <> OLD.attempt_count+1) OR
       (NEW.fence_token <> OLD.fence_token AND (NEW.fence_token <> OLD.fence_token+1 OR NEW.state <> 'running')) OR
       (NEW.state='running' AND OLD.state<>'running' AND NEW.fence_token<>OLD.fence_token+1) OR
       (NEW.state='running' AND OLD.state='running' AND NEW.fence_token=OLD.fence_token AND NEW.leased_by IS DISTINCT FROM OLD.leased_by) OR
       (NEW.dispatch_no<>OLD.dispatch_no AND (NEW.dispatch_no<>OLD.dispatch_no+1 OR NEW.state NOT IN ('queued','retry_wait'))) OR
       (OLD.cancel_requested_at IS NOT NULL AND NEW.cancel_requested_at IS DISTINCT FROM OLD.cancel_requested_at) THEN
        RAISE EXCEPTION 'Invalid job lease or dispatch transition' USING ERRCODE='23514';
    END IF;
    RETURN NEW;
END $$;
CREATE TRIGGER guarded_job BEFORE UPDATE ON app.jobs FOR EACH ROW EXECUTE FUNCTION app.guard_job_update();
CREATE FUNCTION app.seal_attempt_identity() RETURNS trigger LANGUAGE plpgsql SET search_path=pg_catalog AS $$
BEGIN
    IF ROW(OLD.id,OLD.workspace_id,OLD.job_id,OLD.run_id,OLD.attempt_no,OLD.fence_token,OLD.worker_id,OLD.started_at)
       IS DISTINCT FROM ROW(NEW.id,NEW.workspace_id,NEW.job_id,NEW.run_id,NEW.attempt_no,NEW.fence_token,NEW.worker_id,NEW.started_at) THEN
        RAISE EXCEPTION 'Attempt identity is immutable' USING ERRCODE='23514';
    END IF;
    RETURN NEW;
END $$;
CREATE TRIGGER immutable_attempt_identity BEFORE UPDATE ON app.job_attempts FOR EACH ROW EXECUTE FUNCTION app.seal_attempt_identity();
CREATE FUNCTION app.guard_worker_artifact() RETURNS trigger LANGUAGE plpgsql SET search_path=pg_catalog AS $$
DECLARE lease record;
BEGIN
    IF NEW.origin='worker' THEN
        SELECT j.state,j.fence_token,j.lease_until,j.cancel_requested_at,a.fence_token AS attempt_fence,
               u.status AS account_status,w.deleted_at,r.state AS run_state INTO lease
        FROM app.job_attempts a JOIN app.jobs j ON j.id=a.job_id AND j.workspace_id=a.workspace_id
        JOIN app.research_runs r ON r.id=j.run_id AND r.workspace_id=j.workspace_id
        JOIN app.workspaces w ON w.id=j.workspace_id JOIN app.users u ON u.id=w.owner_user_id
        WHERE a.id=NEW.producer_attempt_id AND a.workspace_id=NEW.workspace_id FOR UPDATE OF j;
        IF NOT FOUND OR lease.state<>'running' OR lease.fence_token<>lease.attempt_fence OR
           lease.lease_until<=clock_timestamp() OR lease.cancel_requested_at IS NOT NULL OR
           lease.account_status<>'active' OR lease.deleted_at IS NOT NULL OR lease.run_state IN ('cancel_requested','cancelled') THEN
            RAISE EXCEPTION 'Expired or unauthorized producer lease' USING ERRCODE='23514';
        END IF;
    END IF;
    RETURN NEW;
END $$;
CREATE TRIGGER guarded_artifact BEFORE INSERT ON app.artifact_versions FOR EACH ROW EXECUTE FUNCTION app.guard_worker_artifact();
CREATE FUNCTION app.seal_invocation_identity() RETURNS trigger LANGUAGE plpgsql SET search_path=pg_catalog AS $$
BEGIN
    IF ROW(OLD.id,OLD.workspace_id,OLD.job_id,OLD.run_id,OLD.attempt_id,OLD.logical_request_key,OLD.request_sha256,OLD.provider,OLD.selected_model,OLD.funding_source,OLD.funding_policy,OLD.credential_id,OLD.credential_revision,OLD.platform_secret_alias)
       IS DISTINCT FROM ROW(NEW.id,NEW.workspace_id,NEW.job_id,NEW.run_id,NEW.attempt_id,NEW.logical_request_key,NEW.request_sha256,NEW.provider,NEW.selected_model,NEW.funding_source,NEW.funding_policy,NEW.credential_id,NEW.credential_revision,NEW.platform_secret_alias) THEN
        RAISE EXCEPTION 'Model request identity and funding are immutable' USING ERRCODE='23514';
    END IF;
    RETURN NEW;
END $$;
CREATE TRIGGER immutable_invocation_identity BEFORE UPDATE ON app.provider_invocations FOR EACH ROW EXECUTE FUNCTION app.seal_invocation_identity();
REVOKE ALL ON FUNCTION app.reject_content_update(),app.seal_object_identity(),app.validate_revision_dataset(),app.seal_payment_fact(),app.seal_run_identity(),app.guard_job_update(),app.seal_attempt_identity(),app.guard_worker_artifact(),app.seal_invocation_identity() FROM PUBLIC;
-- Purge procedures, signup bootstrap, budget admission and job-claim procedures
-- are separately reviewed service contracts; no blanket runtime DELETE/DDL.
