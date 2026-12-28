# ResearchAgentLab Full-Stack Code Flow Specification

Status: current implementation reference  
Baseline: `main` at `39f2296`  
Reviewed: 2026-09-26  
Audience: engineers continuing the web product, backend, authentication, persistence, and deployment work

## 1. Purpose and authority

This document describes the code that currently runs ResearchAgentLab. It is an engineering map, not a scientific specification. When this document and executable code disagree, inspect the code and update this document. When product code and a frozen scientific artifact disagree, the frozen scientific artifact remains authoritative.

The following are outside the authority of ordinary full-stack work and must not be changed without explicit scientific approval:

- StudyProtocol scientific semantics;
- Intent Fidelity and Methodology Review semantics;
- BuildManifest scientific bindings;
- Scientific and Result Conformance rules;
- frozen prompts, candidate pools, schedules, seeds, metrics, stopping rules, analysis scripts, raw records, and historical claims.

## 2. Deployed topology

```mermaid
flowchart LR
    U[Browser] -->|researchagentlab.com| V[Vercel]
    V --> P[React/Vite public site\nweb/]
    P -->|login, signup, app links| R[app.researchagentlab.com]
    U -->|HTTPS + WebSocket| R
    R --> F[FastAPI\nui/app.py]
    F --> S[Built-in SPA\nui/static/index.html]
    F --> Q[SessionRunner threads\nui/runner.py]
    F --> D[(PostgreSQL\nDATABASE_URL)]
    Q --> A[Agents and control gates]
    Q --> X[/data/experiments]
    Q --> M{Inference route}
    M -->|local mode| O[Ollama or local GGUF]
    M -->|hosted BYOK| B[Selected provider]
    M -->|hosted no BYOK| G[Shared Gemini]
```

| Surface | Implementation | Production host | Domain |
| --- | --- | --- | --- |
| Public website | `web/`, React 19, Vite, TypeScript | Vercel | `researchagentlab.com` |
| Research application | FastAPI plus `ui/static/index.html` | Railway | `app.researchagentlab.com` |
| Persistent application state | PostgreSQL plus filesystem artifacts | Managed PostgreSQL + Railway volume | `DATABASE_URL` + `/data` |

The public site does not proxy application APIs. Authentication and research routes are served directly by the application domain.

## 3. Runtime entry points

### 3.1 Local application

```text
python run_ui.py
  -> import config.py
  -> load root .env without overriding existing process variables
  -> validate public-bind access protection
  -> uvicorn ui.app:app
```

Default local address: `http://127.0.0.1:8000`.

### 3.2 Hosted application

```text
Railway container
  -> Dockerfile
  -> docker-entrypoint.sh
  -> prepare /data ownership
  -> drop from root to researcher
  -> python run_ui.py --host 0.0.0.0 --port $PORT --no-browser
```

Required hosted invariants:

- exactly one application instance;
- persistent volume mounted at `/data`;
- `HOSTED=1`;
- `ALLOW_CODE_EXECUTION=0` until generated code has an isolated runner;
- `RUNNER_ALLOW_PIP=0` on the shared host;
- `/health` configured as the liveness endpoint.

### 3.3 Public website

```text
web/src/main.tsx
  -> web/src/App.tsx
  -> React Router public pages
  -> VITE_APP_URL links into the FastAPI application
```

Vercel builds `web/` with `pnpm run build` and serves `web/dist/`. Unknown public-site paths rewrite to `index.html`.

## 4. Browser navigation contract

### 4.1 Public-site routes

| Route | Purpose |
| --- | --- |
| `/` | landing page |
| `/features` | product capabilities |
| `/docs` | documentation |
| `/source` | open-source and GitHub information |
| `/availability` | hosted availability |
| `/privacy` | privacy policy |
| `/terms` | terms |

The following routes do not implement authentication on Vercel. They redirect to `VITE_APP_URL`:

- `/login`;
- `/signup`;
- `/verify-email`;
- `/forgot-password`;
- `/reset-password`;
- `/app/*`.

Production builds must set:

```text
VITE_APP_URL=https://app.researchagentlab.com
```

### 4.2 Application routes

FastAPI serves the same application shell for:

- `/`;
- `/login`;
- `/signup`;
- `/verify-email`;
- `/forgot-password`;
- `/reset-password`;
- `/app` and `/app/*`.

The current application UI is a single file, `ui/static/index.html`. Any migration to React must preserve API, WebSocket, gate, pause/resume, import, report, and ownership behavior before removing this file.

## 5. Authentication and authorization

Two access systems coexist for backward compatibility.

### 5.1 Legacy access token

- Configuration: `UI_TOKEN` or tokens created through `ui/access.py`.
- Cookie: `ra_token`.
- Intended use: initial owner bootstrap or private/local deployments.
- Hosted query-string tokens are refused because URLs leak through browser and proxy history.
- A normal account user must not be asked for this token.

### 5.2 Account authentication

```mermaid
sequenceDiagram
    participant B as Browser
    participant API as FastAPI
    participant DB as PostgreSQL
    participant Mail as Resend/SMTP

    B->>API: POST /api/auth/signup
    API->>DB: create inactive user + one-use token
    API->>Mail: verification link
    B->>API: POST /api/auth/verify
    API->>DB: consume token + mark verified
    API-->>B: ra_user HttpOnly cookie
    B->>API: authenticated API request
    API->>DB: validate signed cookie and ownership
```

Current account rules:

- passwords use standard-library scrypt;
- minimum length: 12 characters;
- maximum length: 128 characters;
- common and email-derived passwords are rejected;
- verification token lifetime: 24 hours;
- reset token lifetime: 30 minutes;
- account cookie lifetime: 30 days;
- account cookie: `ra_user`, HttpOnly, SameSite Lax, Secure when HTTPS is correctly detected;
- password reset invalidates older login cookies;
- forgot-password and resend-verification responses do not disclose whether an account exists.

### 5.3 Owner bootstrap and signup policy

- If no account exists, the first successfully verified account becomes the owner and adopts legacy unowned sessions.
- Once an account exists, `ALLOW_SIGNUP=0` closes public registration.
- Transactional email must be configured before signup can create a usable account.
- `UI_TOKEN` should be removed after account authentication protects the hosted application.

### 5.4 Session ownership

HTTP middleware intercepts every `/api/sessions/{session_id}...` request and authorizes it before the route handler. A session owned by another user responds as not found instead of revealing its existence.

The WebSocket performs its own cookie and ownership checks because HTTP middleware does not receive WebSocket connections.

## 6. Primary API groups

### 6.1 Authentication

| Method and path | Purpose |
| --- | --- |
| `POST /api/auth/signup` | create inactive account and send verification |
| `POST /api/auth/login` | create account session cookie |
| `POST /api/auth/logout` | delete account cookie |
| `GET /api/auth/me` | current account and password policy |
| `POST /api/auth/resend-verification` | issue a new verification token |
| `POST /api/auth/verify` | consume verification token |
| `POST /api/auth/password/forgot` | send reset link without account enumeration |
| `POST /api/auth/password/reset` | consume reset token and set password |
| `POST /api/auth/password/change` | authenticated password change |

### 6.2 Provider keys and settings

| Method and path | Purpose |
| --- | --- |
| `GET /api/settings` | effective per-session inference route and budget |
| `POST /api/settings` | update API toggle, provider, model, budget, or local server |
| `GET /api/keys` | list configured BYOK providers without revealing keys |
| `PUT /api/keys/{provider}` | encrypt and save a user's provider key |
| `DELETE /api/keys/{provider}` | remove a user's provider key |
| `GET /api/freellmapi/models` | list models from only the current user's validated FreeLLMAPI gateway |
| `GET /api/environment` | non-secret runtime capability summary |
| `GET /api/usage` | usage and quota summary |

User provider keys are encrypted with AES-GCM using `API_KEY_ENCRYPTION_KEY` or the local fallback file `${DATA_DIR}/api_key_secret`. Changing or losing that key makes existing stored BYOK ciphertext unreadable.

### 6.3 Sessions and stages

| Method and path | Purpose |
| --- | --- |
| `POST /api/sessions` | create a session and optionally start it |
| `GET /api/sessions` | list visible sessions |
| `GET /api/sessions/{id}` | retrieve session detail |
| `PATCH /api/sessions/{id}/details` | update brief fields |
| `GET /api/sessions/{id}/stages` | stage readiness and missing prerequisites |
| `POST /api/sessions/{id}/run/{stage}` | run one ready stage |
| `POST /api/sessions/{id}/resume` | resume from persisted state |
| `POST /api/sessions/{id}/stop` | cooperative stop and subprocess termination |
| `POST /api/sessions/{id}/redo/{stage}` | invalidate the stage and its downstream artifacts |
| `DELETE /api/sessions/{id}` | backup, archive, and remove a session |
| `GET /api/sessions/{id}/export` | export a sanitized session JSON bundle |

### 6.4 Human gates and imports

| Method and path | Purpose |
| --- | --- |
| `POST /api/sessions/{id}/select-question` | answer the research-question gate |
| `POST /api/sessions/{id}/select-hypotheses` | answer the hypothesis gate |
| `POST /api/sessions/{id}/source-decision` | decide whether to proceed without a source |
| `POST /api/sessions/{id}/plan` | check or approve the analysis plan |
| `POST /api/sessions/{id}/import/{kind}` | import papers, question, or gap report |

Import bodies are capped at 4 MB. Imported work must retain provenance that distinguishes it from pipeline-generated work.

### 6.5 Reports and projects

Projects group sessions but do not replace session ownership. Report endpoints expose JSON, Markdown, LaTeX, and PDF forms only after the corresponding session authorization succeeds.

## 7. Session lifecycle and concurrency

```mermaid
stateDiagram-v2
    [*] --> started
    started --> papers_collected
    papers_collected --> review_done
    review_done --> question_selected
    question_selected --> data_audited: declared dataset path
    data_audited --> hypotheses_generated
    hypotheses_generated --> hypotheses_selected
    hypotheses_selected --> plan_approved
    plan_approved --> code_generated
    question_selected --> hypotheses_generated: legacy/template path
    code_generated --> experiment_run
    experiment_run --> report_written
    report_written --> reviewed
```

`SessionRunner` owns one background thread and one event queue per active session. `_runners` is process memory, so the application must remain single-instance.

Run start sequence:

1. authorize the account and session;
2. reserve quota/concurrency allowance;
3. persist an active-run record;
4. start the background thread;
5. return immediately to the browser;
6. stream progress through `/ws/{session_id}`;
7. settle quota and mark the run finished in `finally`.

On process restart, the startup recovery sweep marks abandoned active runs interrupted and returns their allowance. The user then resumes from persisted artifacts.

Current limitation: the event queue is consumptive, not a durable broadcast log. Multiple simultaneous WebSocket viewers for the same active session can compete for queue items. A future multi-client design needs a persisted event log or pub/sub fan-out rather than additional consumers of the same queue.

## 8. Research workflow

### 8.1 Common front of pipeline

| Stage | Input | Output | Model use |
| --- | --- | --- | --- |
| Paper collection | short topic | paper records | embeddings/ranking may use local backend |
| Literature review | collected papers | findings and limitations | text model |
| Gap analysis | reviewed literature and full brief | gap report and question candidates | text model |
| Question selection | candidates | approved research question | human gate |

The short topic is used for search queries. Background, goals, and constraints are appended only for downstream model prompts.

### 8.2 Declared-dataset path

If the approved brief declares a resolvable dataset, `StudyPipeline` takes control:

```text
dataset resolution and schema
  -> deterministic data audit
  -> hypothesis candidates
  -> human hypothesis selection
  -> analysis-plan construction
  -> human plan approval
  -> declared-dataset StudyProtocol
  -> production control boundary
  -> trusted analysis blocks
  -> Result Conformance
  -> results table
  -> claims and report
  -> review against approved plan
```

This path must not fall back to an unrelated legacy experiment if the declared dataset cannot be read. It blocks and preserves state.

### 8.3 Legacy/template path

If no dataset is declared, the existing hypothesis and experiment-agent path remains available:

```text
question
  -> hypothesis generation
  -> experiment package generation
  -> family-specific build/finalization
  -> execution-boundary verification
  -> experiment execution
  -> quality review
```

The legacy path is not permission to invent missing scientific commitments. Unsupported or under-specified studies stop instead of silently changing the question.

## 9. Production control boundary

```mermaid
flowchart TD
    I[Human-approved intent] --> P[StudyProtocol]
    P --> IF[Intent Fidelity]
    P --> MR[Methodology Review]
    IF -->|PASS| F[Approve and freeze]
    MR -->|APPROVE| F
    IF -->|FAIL / NEEDS_HUMAN| STOP[Block or escalate]
    MR -->|REJECT / REVISE| STOP
    F --> BM[BuildManifest]
    BM --> SC[Scientific Conformance]
    BM --> SP[Software Preflight]
    SC -->|PASS| VR[VERIFIED_READY receipt]
    SP -->|PASS| VR
    VR --> RE[Execution-boundary recheck]
    RE -->|hashes unchanged| EX[Execution]
    RE -->|changed or missing| STOP
    EX --> RC[Result Conformance]
    RC -->|PASS| AR[Accepted result]
    RC -->|FAIL| STOP
```

`agents/control_boundary.py` is the shared ordering and authorization layer. Scientific judgments remain in their specialized modules.

The `VERIFIED_READY` receipt binds:

- protocol hash and version;
- manifest hash;
- trusted and generated artifacts;
- deterministic artifacts;
- entry points;
- every importable Python file outside results/cache directories;
- Scientific Conformance PASS;
- Software Preflight PASS.

Immediately before execution, `require_verified_ready()` reloads the protocol and manifest, recomputes the package fingerprint, checks the receipt, and reruns Scientific Conformance. Mutation after approval invalidates execution permission.

Repairs, resumes, and cached-result reuse do not bypass these checks. Result reuse still requires Result Conformance.

## 10. Inference routing

```mermaid
flowchart TD
    E{Model API enabled?}
    E -->|No| L{Local deployment with loaded model?}
    L -->|Yes| O[Ollama or GGUF]
    L -->|No| PAUSE[Pause before request]
    E -->|Yes| H{HOSTED?}
    H -->|No| C[Configured provider]
    C -->|unavailable or over budget| O
    H -->|Yes| K{User has selected BYOK key?}
    K -->|Yes| BYOK[Selected BYOK provider/model]
    K -->|No| SF[Shared Gemini free route]
    BYOK -->|provider failure| KEEP[Preserve state and stop]
    SF -->|quota/auth/provider failure| KEEP
```

Current hosted defaults:

```text
SHARED_FREE_PROVIDER=gemini
SHARED_FREE_MODEL=gemini-3.5-flash-lite
```

Hosted mode never attempts local Ollama/GGUF inference. It also does not silently fall through from the shared route to a paid provider.

Local mode attempts:

1. Ollama;
2. local GGUF;
3. configured external API if enabled;
4. explicit stop if no permitted backend exists.

Every completed provider call records model, token counts, task type, and cost estimate. The browser receives only provider/model routing metadata, never credential values.

For FreeLLMAPI, the same row also records the selected route, actual provider/model from `X-Routed-Via`, gateway fallback count/trail, and RAL retry count. Exact-model requests reject missing or conflicting route evidence; `auto`, `auto:*`, and `fusion` are explicitly non-frozen policies. Simple Mode (`auto_byok`) performs the equivalent bounded routing directly across only the current user's stored Gemini/Groq keys and records the successful provider/model and fallback trail. Neither automatic route is valid when a frozen protocol requires an exact model. See `FREELLMAPI_INTEGRATION.md`.

## 11. WebSocket contract

Endpoint:

```text
WS /ws/{session_id}
```

Authorization:

- legacy token cookie only when legacy locking is enabled;
- account cookie when accounts exist;
- session owner must match the authenticated account;
- unauthorized connections close with code `1008`.

Current event types include:

```text
session_info
phase_start
phase_skip
phase_done
stage_done
papers_collected
gap_report
gap_validation
questions
research_question
data_audit
hypothesis_candidates
hypotheses
analysis_plan
control_gate
analysis_files
analysis_run
results_table
claims
report
study_review
waiting_for_input
source_check
question_needs_override
study_blocked
quality_review
cost_summary
log
log_integrity_warning
error
pipeline_complete
done
```

Every message has the envelope:

```json
{
  "type": "event_name",
  "data": {}
}
```

`done` means the runner thread has exited. It does not by itself mean scientific success; the preceding `error`, `study_blocked`, control-gate, and persisted session status determine the outcome.

## 12. Persistence map

| State | Location | Durability |
| --- | --- | --- |
| accounts, sessions, papers, hypotheses | PostgreSQL via `DATABASE_URL` | managed database required |
| stage artifacts and approvals | PostgreSQL `research_artifacts` | persistent |
| model usage and estimated cost | PostgreSQL `api_usage_log` | persistent |
| active-run recovery record | PostgreSQL | persistent |
| encrypted BYOK ciphertext | PostgreSQL | persistent, requires encryption key |
| downloaded papers | `${DATA_DIR}/papers` | persistent |
| declared datasets | `${DATA_DIR}/datasets` | persistent |
| experiment packages and results | `${EXPERIMENTS_DIR}/{session_id}` | persistent |
| live runner and event queue | process memory | lost on restart, recoverable as interrupted |
| public website bundle | Vercel immutable build | redeployed from Git |

PostgreSQL is used in deployed environments through `DATABASE_URL`. SQLite remains a WAL-enabled local-development and test fallback.

Startup behavior:

- initialize/migrate schemas idempotently;
- mark stale active runs interrupted;
- perform a daily database backup when needed;
- never prevent application startup solely because a backup attempt failed.

## 13. Failure semantics

Expected operational and scientific stops are normalized by `ui/failures.py`.

| Failure kind | Meaning |
| --- | --- |
| `model_api_off` | no external request was permitted |
| `shared_provider` | shared Gemini configuration, quota, or provider failure |
| `byok_provider` | user's selected provider/key/model failed |
| `intent_fidelity` | protocol no longer matches approved intent |
| `methodology_review` | faithful design is not scientifically acceptable |
| `scientific_conformance` | executable package changes scientific meaning |
| `preflight` | software package is not runnable/safe enough to execute |
| `verification_required` | no valid hash-bound execution receipt |
| `result_conformance` | result cannot be accepted against the frozen contract |
| `no_execution` | hosted server refuses generated-code execution |
| `quota` | allowance or concurrency prevents run start |

Principle: a blocked run preserves completed artifacts and tells the user what must change. It must not fabricate a result, silently switch scientific meaning, or silently choose a paid provider.

## 14. Security and operational invariants

Full-stack changes must preserve all of the following:

1. No provider key or deployment token in browser code, Git, WebSocket payloads, logs, or exception bodies.
2. Every session-specific HTTP and WebSocket operation enforces ownership.
3. State-changing account operations remain rate limited.
4. Hosted generated-code execution remains disabled until an external isolation boundary exists.
5. The Railway volume and `API_KEY_ENCRYPTION_KEY` are backed up together.
6. The application runs as a non-root user after volume preparation.
7. Only trusted hosts are accepted in production.
8. Secure-cookie behavior depends on correct trusted-proxy configuration.
9. Multiple Railway replicas are prohibited while runners and event queues remain in process memory.
10. A UI redesign may not remove human gates, stop/resume, imports, provenance, control-gate visibility, or failure detail.

## 15. Known architectural debt

- `ui/static/index.html` is a large single-file application and is difficult to maintain.
- The public React site and application UI use separate component systems.
- `web/src/appUrl.ts` and `web/src/config.ts` overlap in app-URL handling and should eventually have one authority.
- WebSocket events are not replayable after refresh and are not broadcast safely to multiple viewers.
- Background threads are not durable jobs; deployment interrupts active work.
- In-process runners and event queues prevent safe horizontal scaling.
- Hosted shared Gemini routing is implemented and unit-tested but still needs a bounded live end-to-end canary.
- Anthropic's earlier HTTP 400 remains a deferred provider-integration issue and must not block local Ollama or Gemini development.
- Generic experiment families do not all have the same depth of family-specific semantic adapters as declared-dataset and controlled-LLM studies.

## 16. Safe development sequence

For full-stack continuation:

1. clone and verify the expected Git commit;
2. configure local secrets outside Git;
3. run the backend test baseline;
4. build the public frontend;
5. map each UI action to its existing API and WebSocket behavior;
6. migrate application UI incrementally while preserving the old path until parity tests pass;
7. add browser-to-API integration tests for authentication, ownership, stage gates, reconnect, and failures;
8. verify locally with Ollama without spending provider credit;
9. run one bounded hosted Gemini canary only when explicitly authorized;
10. deploy Vercel and Railway as separate reviewed actions;
11. verify health, auth, email, persistence, WebSocket, and restart recovery in production.

Current verification baseline:

```text
focused production-control tests: 172 passed
complete test suite: 742 passed, 2 skipped
local Ollama Choice-Set pilot: 16/16 records
local Ollama confirmatory run: 192/192 pairs, 384/384 records
```

These baselines are regression anchors. They do not authorize new scientific claims or changes to frozen experiment design.
