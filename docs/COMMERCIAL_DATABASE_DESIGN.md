# 상용 연구 서비스 PostgreSQL 설계안

상태: 검토 가능한 설계안. 개인 학·석사 연구생의 유료 서비스, 동시 사용자, 장시간 연구, BYOK, 비공개 자료를 전제로 한다. 현재 실행 중인 앱의 schema 0002와 별개이며, 실제 DB에 적용하지 않았다.

산출물:

- [실행 가능한 PostgreSQL DDL](db/commercial_schema.sql): `app` schema, 48개 테이블, 복합 외래키, 인덱스, RLS, 변경 방지 trigger, 역할별 권한.
- [설계 검증 테스트](../tests/test_commercial_db_design.py): 임시 PostgreSQL에서 생성·오류 시나리오를 검사한다.
- [현재 호환 스키마 이전 기록](POSTGRESQL_MIGRATION.md): 기존 23+4개 테이블을 지원하는 현재 구현. 이 설계안과 혼동하지 않는다.

## 전제와 범위

1. 초기에는 사용자마다 활성 개인 workspace 한 개다. 연구실·지도교수 공유는 지원하지 않으며 초대·멤버십은 후속 설계로 추가한다. 학교 이메일 도메인은 접근 권한이 아니다.
2. PostgreSQL은 계정·소유권·작업 상태·승인·과금 기록의 원본이다. Redis는 전달과 일시적인 알림에 사용하고 DB를 대체하지 않는다.
3. 웹 API, 인증 서비스, 신뢰된 연구 워커, 결제 워커, 큐 publisher, 비신뢰 생성 코드 sandbox를 구분한다. 하나의 서버에서 시작하더라도 프로세스·자격증명은 구분한다.
4. 파일 내용은 private 객체 저장소에 두고 DB는 위치·크기·checksum·상태를 보관한다. 현재 파일 볼륨에서 객체 저장소로의 실제 이전은 별도 작업이다.
5. PostgreSQL 16 이상, 애플리케이션이 생성하는 UUID, TIMESTAMPTZ, 금액의 정수 최소 단위와 NUMERIC을 사용한다. 필요한 SHA-256 함수는 PostgreSQL 내장 기능이며 추가 확장을 요구하지 않는다.
6. 초기 단일 리전이다. 목표 트래픽·가용성·RPO/RTO·보관 기간·결제 업체·통화·가격은 운영 전에 확정한다. 기존 코드의 GBP 9를 확정 가격으로 취급하지 않는다.

## 핵심 관계

```mermaid
erDiagram
    users ||--o{ workspaces : owns
    workspaces ||--o{ projects : contains
    projects o|--o{ research_sessions : groups
    research_sessions ||--o{ research_revisions : versions
    research_revisions ||--o{ research_runs : starts
    research_runs ||--o{ run_steps : schedules
    run_steps ||--o{ jobs : generates
    jobs ||--o{ job_attempts : retries
    jobs ||--o{ dispatch_outbox : publishes
    jobs ||--o{ provider_invocations : requests
    provider_invocations ||--o{ provider_submissions : submits
    provider_submissions ||--o{ usage_records : reconciles
    research_sessions ||--o{ artifacts : produces
    artifacts ||--o{ artifact_versions : versions
    artifact_versions ||--o{ approval_requests : reviews
    approval_requests ||--o| approval_decisions : decides
    research_runs ||--o| run_manifests : freezes
    run_manifests ||--o{ manifest_artifacts : references
```

```mermaid
erDiagram
    workspaces ||--o{ provider_credentials : owns
    workspaces ||--o{ stored_objects : owns
    stored_objects ||--o{ datasets : describes
    workspaces ||--o{ billing_customers : registers
    billing_customers ||--o{ subscriptions : subscribes
    plan_versions ||--o{ subscriptions : prices
    subscriptions o|--o{ invoices : bills
    invoices ||--o{ payment_transactions : settles
    workspaces ||--o{ quota_counters : limits
    quota_counters ||--o{ quota_reservations : reserves
    provider_invocations ||--o| budget_reservations : reserves
```

ERD는 주요 관계를 축약했다. 실제 FK와 NULL 허용 여부는 DDL을 따른다.

## 테이블 구성: 48개

| 영역 | 테이블 | 책임 |
|---|---|---|
| 인증·운영 권한: 8 | `users`, `password_credentials`, `auth_sessions`, `auth_tokens`, `mfa_factors`, `mfa_recovery_codes`, `platform_role_grants`, `auth_throttle_buckets` | 계정 상태, 비밀번호 해시, 폐기 가능한 세션, 일회용 토큰·복구 코드, 관리자 역할, 지속적인 시도 제한 |
| 개인 공간·키: 2 | `workspaces`, `provider_credentials` | 사용자 경계, 기본 모델, 암호화된 BYOK와 키 버전 |
| 연구·파일: 10 | `stored_objects`, `datasets`, `projects`, `research_sessions`, `research_revisions`, `canonical_papers`, `research_papers`, `hypotheses`, `artifacts`, `artifact_versions` | 비공개 자료와 공개 서지의 분리, 연구 입력·가설·산출물 버전 |
| 실행 계획·승인: 7 | `workflow_versions`, `research_runs`, `run_manifests`, `manifest_artifacts`, `run_steps`, `approval_requests`, `approval_decisions` | 실행할 DAG 버전, 고정 입력, 명시적 승인과 재현성 |
| 큐·복구: 4 | `jobs`, `job_attempts`, `dispatch_outbox`, `job_events` | 작업과 시도의 구분, lease·fence, DB→Redis 발행, 진행 이벤트 재생 |
| 결제: 6 | `plan_versions`, `billing_customers`, `subscriptions`, `invoices`, `payment_transactions`, `billing_webhook_inbox` | 버전별 가격·권한, 결제 업체 식별자, 구독·청구·환불·웹훅 |
| 사용량·예산: 8 | `provider_invocations`, `provider_submissions`, `usage_records`, `quota_counters`, `quota_reservations`, `platform_budget_windows`, `workspace_budget_windows`, `budget_reservations` | 논리/물리 호출, 비용 정정, 원자적 할당량·운영자/사용자 비용 예약 |
| 감사·삭제·자료원: 3 | `audit_events`, `deletion_requests`, `source_access_windows` | 비밀값 없는 보안 이력, 삭제 요청·유예·보류·완료, 외부 자료원 제한 |

`current_usage_records`는 별도 테이블이 아닌 최신 비용 관측 view다.

## 사용자와 데이터 격리

- 사용자 ID와 workspace ID를 분리한다. 현재는 활성 개인 공간 하나이지만 계정과 연구 데이터의 생명주기를 분리할 수 있다.
- workspace가 있는 자원은 `UNIQUE(workspace_id,id)`와 복합 FK로 연결한다. A의 연구가 B의 프로젝트·파일·키를 참조하는 INSERT는 DB 소유자로 실행해도 거부된다.
- session까지 중요한 참조는 `(workspace_id,session_id,input_revision_id,...)`로 묶는다. 같은 사용자의 다른 연구·다른 입력 버전에 잘못 연결하는 것도 막는다.
- 개인 자료에 API 역할의 RLS를 적용한다. 인증된 사용자 ID를 트랜잭션 안에서만 설정한다.

```sql
BEGIN;
SELECT set_config('app.actor_user_id', :verified_user_id, true);
-- workspace 조건이 빠진 SELECT도 RLS가 개인 범위를 제한한다.
SELECT * FROM app.projects;
COMMIT;
```

`:verified_user_id`는 검증된 서버 세션에서 가져온다. 요청 body·Redis 메시지의 사용자 ID를 사용하지 않는다. SET LOCAL 효과를 주는 위 호출을 사용해 풀에 다른 사용자 context를 남기지 않는다.

RLS는 조회 조건 누락에 대한 방어다. SQL 자격증명 자체가 탈취됐거나 API가 공격자의 임의 SQL을 실행하면 actor context도 조작될 수 있다. API 역할에는 schema 소유권·CREATE·BYPASSRLS를 주지 않고, DB 네트워크 접속도 서버로 제한한다. FK 오류 상세는 외부 응답에 노출하지 않는다.

## 인증과 비밀키

- 비밀번호는 전용 테이블의 검증된 password hash 문자열로만 저장한다. 로그인 서비스만 읽을 수 있다.
- 로그인 쿠키는 고엔트로피 불투명 토큰, DB에는 해시만 보관한다. 유효기간·폐기 시각·사용자 auth_version·계정 상태를 함께 검사한다.
- 비밀번호 변경·전체 로그아웃·정지는 auth_version을 증가시킨다. 정지 해제 시 과거 세션을 복구하지 않는다.
- 이메일 인증과 재설정은 목적별 토큰이며, 재발급 시 이전 토큰을 소비 처리하고 같은 TX에서 새 토큰을 넣는다. 소비는 `consumed_at IS NULL AND expires_at > clock_timestamp()` 조건부 UPDATE로 수행한다.
- 관리자 역할은 공개 가입에서 부여하지 않는다. 운영 경로에서만 추가하고 세션 발급 전에 MFA 확인을 요구한다.
- MFA와 BYOK는 검증된 암호화 라이브러리/KMS를 사용한다. 암호화 master key는 DB 밖에 둔다. key_version은 복호화할 키를 식별할 뿐 키 원문이 아니다.
- 키의 AAD에는 workspace·credential·provider·format version을 묶는다. 소유자/ID를 바꾸는 이전은 원문을 출력하지 않고 재암호화해야 한다.
- `secret_revision`은 사용자 키 교체 버전이다. 암호화 master key 버전과 구분하며 실제 호출 시 사용한 revision을 기록한다.
- API 역할은 키 목록의 hint·상태만 SELECT할 수 있다. 암호문 조회는 연구 워커에 허용하고, 키 교체는 사용자 키 관리 API에 한정한다. 워커는 키를 교체하거나 비용 한도를 올릴 수 없다.
- 큐 메시지·audit·job_events에 토큰, API 키, 비밀번호, 전체 prompt, 원본 오류 응답을 넣지 않는다.

## 연구 입력·승인·재현성

`research_sessions`는 목록/생명주기, `research_revisions`는 특정 시점의 입력이다. 수정 시 원본을 덮지 않고 새 revision을 만든다. 입력과 산출물은 canonical UTF-8 원문 TEXT와 SHA-256을 저장하고 DB CHECK로 일치 여부를 확인한다. JSONB의 재직렬화 결과로 승인 문서의 해시를 대신하지 않는다.

- `artifacts`는 종류·단계별 문서 묶음이다. next_version을 행 잠금/UPDATE RETURNING으로 증가시켜 version을 발급한다. `MAX(version)+1`은 사용하지 않는다.
- `artifact_versions`와 가설·입력·workflow·manifest·가격 버전·승인 결정·사용량 관측은 UPDATE를 거부한다. 수정·정정은 새 버전이다.
- `origin=manual`은 사용자 입력, `origin=worker`는 생산한 run/attempt를 참조한다. 이전 워커의 fence가 만료됐다면 새 산출물을 저장할 수 없다.
- 승인은 특정 입력 revision의 특정 artifact version에 묶인다. 새 버전이 생겨도 과거 승인을 상속하지 않는다.
- `run_manifests`는 실행 입력을 고정한다. `manifest_artifacts`가 정확한 문서 버전과 해시를 FK로 연결한다. canonical manifest와 이 참조 목록의 일치는 실행 준비 서비스가 검증한다.
- confirmatory 연구는 direct routing만 허용한다. 입력·모델·데이터·승인 문서가 바뀌면 새 실행을 만든다. 실제 provider/model이 고정 조건과 다르거나 확인 불가능하면 검증 완료로 표시하지 않는다.

## PostgreSQL + Redis + 워커

PostgreSQL에 작업을 먼저 기록하고 Redis에 ID를 발행한다. SQL만으로 Redis 전달까지 원자적으로 묶을 수 없으므로 transactional outbox를 사용한다.

1. 요청 TX: 소유권·계정·plan·할당량 확인 → research_run/step/job → dispatch_outbox → commit.
2. publisher: 만기 outbox를 `FOR UPDATE SKIP LOCKED`로 짧게 점유 → commit → Redis 발행 → 별도 TX에서 published_at 기록.
3. 발행 후 표시 전에 죽으면 중복 메시지가 생길 수 있다. DB의 job 상태와 dispatch_no가 실제 실행 여부를 결정한다. 발행 전에 published로 표시하지 않는다.
4. 워커는 메시지의 job ID/dispatch_no로 DB를 조회한다. workspace·키·코드·user ID·함수 이름을 큐에서 신뢰하지 않는다.
5. queued/retry_wait, 실행 가능 시각, 취소 요청 없음, 활성 계정, 일치하는 dispatch_no, 남은 시도 수를 확인한다. 조건부 UPDATE로 fence와 attempt_count를 증가시키고 lease와 attempt를 같은 TX에서 생성한다.
6. 모델 호출과 파일 IO 중에는 DB transaction을 열어 두지 않는다. heartbeat는 짧은 별도 TX다.
7. 결과 TX는 현재 fence·lease·취소·계정 상태를 다시 확인하고 문서 버전·후속 job/outbox를 저장한다. 결과 저장과 완료 처리를 같은 TX에 묶는다.
8. lease 만료를 회수하는 작업은 옛 attempt를 lost/uncertain으로 기록하고 dispatch_no를 증가시킨다. 늦게 도착한 옛 메시지나 결과는 반영하지 않는다.

`jobs.generation`은 같은 단계의 의도적인 재실행 버전, `dispatch_no`는 한 job의 재전달 세대, `fence_token`은 실제 실행 점유 세대다. 세 값을 섞지 않는다.

### 승인 대기

승인 대기는 thread나 Celery worker를 계속 점유하지 않는다. attempt 종료, lease 해제, worker slot 반환, run/step의 waiting_approval 상태를 저장한다. 승인 API의 `record_approval` 트랜잭션은 요청 행을 잠그고 단일 결정을 기록한 뒤 다음 단계 job과 outbox를 만든다. 재전송된 승인 요청은 같은 결정을 반환하며 다음 작업을 중복 생성하지 않는다. 거절 후 재생성은 새 job generation으로 남긴다.

### 취소와 장애

취소는 요청을 먼저 기록하고 워커가 협조적으로 중단한다. 이미 전송된 외부 API 호출은 취소 요청만으로 되돌릴 수 없다. 만료된 워커의 연구 결과 반영은 막지만 실제 발생한 provider 사용량은 버리지 않고 해당 submission에 정산한다.

진행 이벤트는 job별 sequence를 DB에 남겨 WebSocket 재접속 시 재생한다. Redis Pub/Sub는 깨우기 신호로만 사용한다. 토큰 단위 스트림을 전부 영구 저장하지 않고 보관 정책에 맞는 진행 milestone을 기록한다.

## 중복 호출·비용·할당량

### 논리 작업과 실제 전송

- `research_runs(workspace_id,idempotency_key)`는 같은 시작 요청을 한 번만 생성한다. 같은 key에 다른 request hash가 오면 409로 거부한다.
- `provider_invocations`는 같은 입력으로 해야 하는 논리 호출이다. key에는 run·단계·입력 digest·operation 순서를 포함하고 attempt 번호는 포함하지 않는다.
- `provider_submissions`는 실제 네트워크 전송 시도다. 자동 SDK 재시도가 기록을 우회하지 않도록 전송 제어를 adapter에서 담당한다.
- prepared/submitted/succeeded/unknown submission이 있으면 같은 invocation의 다른 전송을 차단한다. 명확한 미처리/무과금 실패가 확인된 경우만 다음 submission을 허용한다.
- 네트워크 timeout은 무과금 실패가 아니다. provider가 처리했는지 불확실하면 unknown으로 기록하고 작업을 uncertain으로 멈춘다. provider 조회·idempotency 지원·운영자 확인으로 정리한다.

외부 provider까지 exactly-once 과금을 보장한다는 주장은 하지 않는다. DB는 중복 실행·불확실성·실제 과금 내역을 추적하며, provider가 idempotency를 제공하면 함께 사용한다. Celery의 late acknowledgement만으로 이 문제가 해결되지는 않는다.

### 비용 정정

`usage_records`는 실제 submission별 비용 관측 버전이다. NULL 비용은 미확정이며 0원으로 간주하지 않는다. 정정은 새 revision이고 합산은 `current_usage_records`의 최신 버전만 사용한다. 청구 기간 집계는 관측을 정정한 created_at이 아니라 실제 submission 시각/기존 budget window를 기준으로 한다.

BYOK provider 비용과 플랫폼 구독 결제는 별도 원장이다. 플랫폼이 받은 구독료에 사용자 provider 비용을 섞지 않는다. 실제 모델·provider가 확인되지 않으면 그 사실을 보존한다.

### 예산 예약

플랫폼 비용 한도와 사용자별 한도를 둘 다 검사한다. 예약과 정산은 `platform window → workspace window → invocation/reservation` 순서로 잠근다. 잔액 조건부 UPDATE와 reservation INSERT는 같은 TX다. 동일 invocation의 재시도는 이미 잡힌 예약을 재사용한다.

- 워커는 reserved/spent만 갱신할 수 있고 limit_amount를 높이지 못한다.
- 플랫폼 키를 사용할 수 있는 run은 `funding_policy=platform_budgeted`로 명시한다. byok_only run이 운영자 키로 자동 전환되는 것을 FK/CHECK로 차단한다.
- 예약액은 모델 가격·최대 토큰을 기반으로 산정한다. 계산 근거를 모르면 무제한 승인하지 않는다.
- 실제 비용이 예약보다 커도 이미 발생한 비용 기록을 거부하지 않는다. overage를 기록하고 신규 호출을 차단한다. 그래서 영구 CHECK로 spent+reserved<=limit를 강제하지 않는다.
- 응답 불확실 시 예약은 uncertain으로 유지한다. Redis TTL 만료만으로 돈을 반환하지 않는다.

### 사용량 할당

`quota_counters`는 연구 시작 횟수·동시 worker slot·파일 bytes·연구 공간 개수를 구분한다. 기간형 quota에는 시작/종료 시각을 저장하고 storage/slot에는 lifetime 기간을 사용한다.

`quota_reservations.operation_key`로 예약·정산·반환을 중복 방지한다. 연구 시작 quota는 논리 run별 한 번, slot은 실제 실행 중에만 점유한다. 저장 용량은 파일 검증 후 실제 bytes로 정산하고 삭제가 확인된 뒤 한 번만 반환한다. 카운터는 reservation의 상태로 재검산할 수 있어야 한다. 업그레이드/다운그레이드 시 기존 사용량은 지우지 않고 새 limit와 plan version을 감사 기록과 함께 적용한다.

## 결제와 구독

- plan은 버전 불변이다. 통화·가격·한도·기능을 사용자가 전송한 plan 이름으로 결정하지 않는다.
- 금액은 currency와 함께 최소 단위 정수로 저장한다. 통화마다 소수 자릿수가 다르므로 항상 100을 곱하지 않는다. 모델 비용은 NUMERIC을 사용하고 API 직렬화도 부동소수점 손실을 피한다.
- customer/subscription/invoice/payment 연결은 같은 workspace·provider·currency를 FK로 확인한다.
- provider에 실제로 존재하는 구독은 모두 기록한다. workspace의 effective_subscription_id가 서비스에 적용할 한 개를 가리킨다. 과거 구독을 덮지 않는다.
- 웹훅은 공식 provider SDK로 서명을 검증한 후 event ID로 deduplicate한다. 원문 전체 대신 필요한 object ID와 body digest를 남긴다. 카드 번호·CVC·결제사 secret을 DB에 저장하지 않는다.
- 이벤트의 도착 순서/이벤트 시간만으로 유료 권한을 변경하지 않는다. 결제 worker가 provider의 현재 상태를 조회하고, 객체별 lease/버전으로 오래된 worker의 적용을 막아 동기화한다.
- payment transaction의 금액·통화·식별자는 변경하지 않는다. pending 상태만 최종 상태로 전환하고 환불·차지백·반전은 새 거래로 남긴다. external_transaction_id는 재사용 가능한 payment intent가 아니라 실제 charge/refund 등 거래 식별자를 사용한다.
- 이 모델은 서비스 결제·사용량 기록이다. 회계 시스템의 완전한 복식부기나 법규 준수를 자동 보장하지 않는다. 영수증·세금·환불·유예 규칙은 결제 업체를 정할 때 확정한다.

## 파일·삭제·감사

객체 key는 workspace UUID 아래의 불투명 경로로 만들고 public URL은 저장하지 않는다. 전달 시 권한을 확인한 뒤 짧은 접근 URL을 발급한다. 다른 사용자의 동일 파일을 전역 deduplicate해 존재 여부를 드러내지 않는다.

quarantine에서 검사한 파일만 ready가 되고, ready 후 bytes/hash/bucket/key/version은 바뀌지 않는다. ready를 다시 quarantine으로 돌려 덮어쓰는 것도 막는다. 객체 저장소의 version ID 또는 write-once key로 실제 저장소에서도 덮어쓰기를 방지한다. 새 파일은 새 객체 ID다.

삭제는 DB row와 객체 삭제를 한 transaction으로 처리할 수 없다. deletion_request와 tombstone을 저장하고, 보류 시각을 확인한 purge 작업이 외부 파일 삭제를 재시도한 뒤 완료를 기록한다. 객체 삭제가 확인되기 전 quota를 반환하지 않는다. soft delete만으로 실제 자료가 삭제됐다고 표시하지 않는다.

계정/연구의 연결 ID는 최소 tombstone으로 남길 수 있지만 이메일·비밀번호·키·연구 본문·파일을 언제 지울지 별도 정책이 필요하다. 금융 기록·backup의 잔존 기간도 함께 정한다. 무분별한 CASCADE DELETE를 사용하지 않고 purge 순서를 명시한다. purger는 현재 DDL에서 직접 DELETE 권한을 받지 않으며 검토된 삭제 절차가 구현되기 전에는 실행하지 않는다.

감사 기록에는 actor, action, 자원 ID, 안전한 metadata만 남긴다. 인증 실패 등 workspace가 없는 보안 이벤트는 identity 서비스가 별도 private audit로 기록한다. 보관 기간은 아직 확정하지 않는다.

## DB 역할

| 역할 | 허용 범위 | 제한 |
|---|---|---|
| schema owner/migrator | schema·역할·검토된 마이그레이션 | 앱/워커에 자격증명을 주지 않음 |
| rlab_api | 자신의 workspace CRUD·승인·진행 조회 | 타인 자료, 암호문 SELECT, 과금/plan 변경, DDL 금지 |
| rlab_identity | 인증·MFA·세션·시도 제한 | 연구 자료·결제 테이블 접근 금지 |
| rlab_worker | 신뢰된 연구 코드, job, private 자료·사용할 키, 예약/사용량 | 비밀번호/MFA, 키 교체, 비용 상한 변경, 결제 사실 변경 금지 |
| rlab_dispatcher | outbox 점유와 job ID/상태 조회 | 연구 본문·키·사용량 원장 접근 금지 |
| rlab_billing | 웹훅·구독·청구·결제 및 적용 plan | 키·연구 본문 접근 금지 |
| rlab_ops | 감사·격리된 운영 조회 | 기본적으로 임의 고객 자료 조회/키 읽기를 부여하지 않음 |
| rlab_purger | 삭제 대상 조회 | 실제 DELETE 절차는 별도 검토 전 미부여 |
| 비신뢰 sandbox | 필요한 입력과 제한된 결과 전달 | DB·Redis·KMS·앱 파일·공용 저장소 자격증명 없음 |

워커는 여러 사용자의 일을 처리하는 신뢰 서비스다. worker 역할의 RLS 허용과 table/column 권한을 조합하며, API의 사용자 RLS와 같은 격리 모델이라고 표현하지 않는다. 생성 코드에는 worker 자격증명도 전달하지 않는다.

## DDL만으로 완료되지 않는 서비스 계약

DDL은 제약·권한·주요 index/trigger를 검증하는 초안이다. 다음 트랜잭션 절차와 adapter를 구현하기 전에는 새 운영 schema로 전환하지 않는다.

| 작업 | 필수 계약 |
|---|---|
| register_user | 이메일 canonicalization, 비밀번호 정책, user/personal workspace/free plan 생성, 메일 토큰을 같은 경계에서 처리 |
| issue_session / consume_token | 계정·auth_version·MFA·유효기간·한 번만 소비·재발급 무효화 |
| start_research | idempotency hash 비교, 입력 고정, plan/소유권/quota 검사, job+outbox 원자적 생성 |
| claim_job / heartbeat / finish_job | 활성 사용자·dispatch·lease·fence·취소 조건, attempt 기록, 짧은 transaction |
| record_approval | 같은 revision·해시·요청을 잠그고 단일 결정·후속 단계 발행 |
| submit_model / reconcile_model | credential/provider·funding 정책, 예산 예약, 실제 전송 기록, unknown 상태와 SDK retry 통제 |
| publish_outbox | SKIP LOCKED 점유, Redis 전송 후 표시, 재전달 허용과 중복 안전성 |
| apply_billing | 서명·event ID·provider 현재 상태·객체별 버전과 lease, 권한 변경 감사 |
| purge_workspace | 정책·보류·동작 중 작업 중단·객체 삭제 확인·quota 반환·backup 잔존 처리 |

현재 권한 초안은 이 절차들을 검토하기 위한 것이다. 필요한 signup/provisioning·catalog 승격·purge 함수가 전부 구현된 운영 시스템은 아니다. Celery와 객체 저장소, 결제 provider도 아직 실제 연결하지 않았다.

## 기존 테이블 이전표

| 현재 구조 | 새 구조/처리 |
|---|---|
| users | users + password_credentials + platform_role_grants + personal workspace. users.plan을 결제 사실로 해석하지 않음 |
| account_tokens | auth_tokens. 전환 시 기존 링크 폐기/재발급을 기본으로 검토 |
| auth_sessions | 새 세션 발급. 기존 쿠키는 계획적으로 전체 로그아웃 |
| account_security | users.status + mfa_factors + mfa_recovery_codes. MFA/키 암호화 버전 변경 시 재암호화 또는 재등록 |
| auth_throttles | 새 digest 정책으로 auth_throttle_buckets. 새 window 시작 정책 명시 |
| ui_tokens | 로컬 모드에만 보존. 상용 계정 접근권한으로 가져오지 않음 |
| user_api_keys / user_api_credentials | provider_credentials. source owner→workspace 매핑과 AAD 재암호화. 키 삭제 이력을 무시하고 레거시 키를 되살리지 않음 |
| api_key_schema_migrations | 원본 migration manifest에 보존. 새 서비스의 사용자 테이블로 복사하지 않음 |
| user_model_preferences | workspace 기본 모델·model_preferences + 버전별 run manifest. 설정에는 키·토큰·URL을 넣지 않고 provider/model registry로 검증 |
| projects / research_sessions | workspace FK를 붙여 projects / research_sessions / 최초 research_revision으로 분리 |
| papers / canonical_papers / paper_occurrences | private research_papers 기본. 공개 확인된 서지만 canonical_papers에 승격 |
| hypotheses | immutable hypotheses, source input revision 연결 |
| research_artifacts | artifacts / artifact_versions. 단순 approved boolean을 새 approval_decision으로 자동 인증하지 않고 기존 승인 근거를 별도 표시 |
| experiment_code | code 객체 + artifact version. 파일 hash와 생성 근거 보존 |
| experiment_runs | legacy 실행 사실을 보존. 새 job/attempt는 증명할 수 있는 범위만 매핑하고 누락은 표시 |
| active_runs | 기존 프로세스 실행을 중단·정산. pid/boot_id를 새 lease로 간주하지 않음 |
| hosted_runs | quota 사용량을 기간별 검산하고 신규 counter의 이관 근거 기록 |
| api_usage_log / provider_route_events | 추정·실제 여부를 유지한 legacy archive와 읽기 adapter. 존재하지 않는 물리 API 전송/유료 청구를 만들어 넣지 않음 |
| repair_attempts / degradations | private artifact/시도 진단·과거 provenance archive. 전체 원본 오류를 공개 이벤트로 복사하지 않음 |
| source_access | source_access_windows. INSERT ON CONFLICT 후 자료원 행을 잠가 다음 요청 시각을 예약하고 commit한 뒤 대기. 기존 차단 상태와 이유는 안전한 코드로 변환 |
| audit_events | 신뢰 가능한 actor/action만 명시적으로 변환. 원본 로그 별도 보존·민감값 제거 |

원본 DB가 두 개이므로 먼저 read-only snapshot과 소유권을 확정한다. 새 UUID가 필요한 기존 ID는 별도의 보호된 이관 manifest로 매핑한다. canonical JSON/해시를 바꾸는 경우 과거 hash도 원본 provenance로 보존한다.

전환은 별도 DB/namespace에서 검증 → 쓰기 중단 → 최종 snapshot → 이관·파일 검산·복원 시험 → 앱 adapter 전환 순서다. 운영 쓰기를 연 뒤 기존 SQLite로 단순 복귀하지 않는다. 역이관 또는 새 PostgreSQL을 유지한 앱 rollback을 계획한다. 현재 Alembic 0001/0002는 이 새 모델로 자동 이전하지 않는다.

## 검증과 출시 전 결정

설계 DDL은 임시 서버에서만 실행한다. 같은 이름의 역할/schema를 운영 DB에 바로 생성하지 않는다. 수동 실험 시에도 단일 transaction과 ON_ERROR_STOP을 사용한다.

```sh
python -m pip install -r requirements-postgres-test.txt
RAL_POSTGRES_TESTS=1 python -m pytest -q tests/test_commercial_db_design.py
```

검사 범위: schema 생성/RLS, context 미설정·정지 사용자 거부, 교차 workspace/session FK, 암호문 SELECT 금지, hash·불변 문서, request/outbox 중복·원자성, lease/fence, 만료 워커 산출물, quota 동시 예약, 최신 비용 정정, unknown 비용, 웹훅 replay, 파일 sealing, 결제 통화/금액, 토큰 한 번 소비, BYOK→플랫폼 임의 전환, 워커의 키/비용 상한 변경 금지.

이 검사는 schema의 불변 조건과 예시 transaction을 검증한다. Redis 장애, Celery 실제 전송, 외부 결제·모델 API, 복구 시간, 부하·침투 검사를 대신하지 않는다.

아직 정해야 할 제품/운영 조건:

- 지원 통화·가격·무료/유료 한도·모델 비용 부담·환불/연체 유예 규칙
- 사용자/문서/진행 이벤트/감사/금융/backup의 보관·삭제 기간
- object storage, PostgreSQL/Redis 리전·서비스, RPO/RTO와 backup 복원 주기
- provider별 idempotency·usage 조회·오류 분류와 key rotation 동작
- 개인 workspace 밖의 연구실 공유·사회 로그인은 후속 범위

참고: [PostgreSQL RLS](https://www.postgresql.org/docs/16/ddl-rowsecurity.html), [SHA-256 함수](https://www.postgresql.org/docs/16/functions-binarystring.html), [security-invoker view](https://www.postgresql.org/docs/16/sql-createview.html), [Celery 작업과 재전달](https://docs.celeryq.dev/en/stable/userguide/tasks.html).
