"""Executable proof for the proposal; no application schema is migrated."""
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone
from decimal import Decimal
import hashlib
import os
import subprocess
import tempfile
from pathlib import Path
from types import SimpleNamespace
from uuid import uuid4

import pytest
if os.environ.get("RAL_POSTGRES_TESTS") != "1":
    pytest.skip("Opt-in disposable PostgreSQL design tests", allow_module_level=True)

from sqlalchemy import create_engine, text
from sqlalchemy.exc import IntegrityError, ProgrammingError

@pytest.fixture
def postgres():
    package = pytest.importorskip("embedded_postgres")
    with tempfile.TemporaryDirectory(prefix="ralpg-", dir="/private/tmp" if Path("/private/tmp").exists() else None) as folder:
        root = Path(folder)
        data = root / "db"
        binaries = Path(package.__file__).parent / "pginstall" / "bin"
        subprocess.run([str(binaries / "initdb"), "-D", str(data), "-U", "postgres", "--auth-local=trust", "--auth-host=reject", "--no-locale", "--encoding=UTF8"], check=True, capture_output=True, timeout=30)
        started = False
        engine = None
        try:
            subprocess.run([str(binaries / "pg_ctl"), "-D", str(data), "-l", str(root / "server.log"), "-o", f"-k {folder} -c listen_addresses=''", "-w", "start"], check=True, capture_output=True, timeout=30)
            started = True
            engine = create_engine("postgresql+psycopg://postgres@/postgres", connect_args={"host": folder}, hide_parameters=True)
            engine._ral_test_socket = folder
            yield engine
        finally:
            if engine is not None:
                engine.dispose()
            if started:
                subprocess.run([str(binaries / "pg_ctl"), "-D", str(data), "-m", "immediate", "-w", "stop"], check=True, capture_output=True, timeout=30)


SQL = Path(__file__).resolve().parents[1] / "docs/db/commercial_schema.sql"


def insert(connection, table, **values):
    columns = ",".join(values)
    binds = ",".join(":"+key for key in values)
    connection.execute(text(f"INSERT INTO app.{table} ({columns}) VALUES ({binds})"), values)


@pytest.fixture
def design(postgres):
    with postgres.begin() as connection:
        with connection.connection.driver_connection.cursor() as cursor:
            cursor.execute(SQL.read_text(), prepare=False)
    ids = SimpleNamespace(**{name:uuid4() for name in (
        "user_a","user_b","workspace_a","workspace_b","project_a","project_b",
        "session_a","session_b","revision_a","revision_b","artifact","artifact_version",
        "workflow","run","step","second_step","job","credential","plan")})
    content = '{"topic":"test"}'
    digest = hashlib.sha256(content.encode()).digest()
    with postgres.begin() as connection:
        insert(connection,"plan_versions",id=ids.plan,plan_code="fixture",version_no=1,
               currency="USD",price_minor=0,billing_interval="free",concurrent_worker_limit=1,
               storage_limit_bytes=1000000,session_limit=200)
        insert(connection,"workflow_versions",id=ids.workflow,name="fixture",version_no=1,definition='{"stages":["collect","review"]}')
        for suffix in ("a","b"):
            user, workspace, project, session, revision = (getattr(ids,name+"_"+suffix) for name in ("user","workspace","project","session","revision"))
            insert(connection,"users",id=user,email=f"student-{suffix}@example.test",status="active",email_verified_at=datetime.now(timezone.utc))
            insert(connection,"workspaces",id=workspace,owner_user_id=user,base_plan_version_id=ids.plan)
            insert(connection,"projects",id=project,workspace_id=workspace,name="Project "+suffix)
            insert(connection,"research_sessions",id=session,workspace_id=workspace,project_id=project,title="Research "+suffix)
            insert(connection,"research_revisions",id=revision,workspace_id=workspace,session_id=session,version_no=1,canonical_content=content,content_sha256=digest)
        insert(connection,"artifacts",id=ids.artifact,workspace_id=ids.workspace_a,session_id=ids.session_a,kind="protocol",stage_key="collect")
        insert(connection,"artifact_versions",id=ids.artifact_version,workspace_id=ids.workspace_a,session_id=ids.session_a,artifact_id=ids.artifact,input_revision_id=ids.revision_a,version_no=1,canonical_content=content,content_sha256=digest)
        insert(connection,"research_runs",id=ids.run,workspace_id=ids.workspace_a,requested_by=ids.user_a,session_id=ids.session_a,input_revision_id=ids.revision_a,workflow_version_id=ids.workflow,idempotency_key="one-request",request_sha256=digest,routing_policy="direct",plan_version_id=ids.plan)
        for identifier,stage in ((ids.step,"collect"),(ids.second_step,"review")):
            insert(connection,"run_steps",id=identifier,workspace_id=ids.workspace_a,run_id=ids.run,session_id=ids.session_a,input_revision_id=ids.revision_a,stage_key=stage)
        insert(connection,"jobs",id=ids.job,workspace_id=ids.workspace_a,run_id=ids.run,step_id=ids.step,queue_name="research")
        insert(connection,"provider_credentials",id=ids.credential,workspace_id=ids.workspace_a,owner_user_id=ids.user_a,provider="fixture",label="Test key",encrypted_secret=b"synthetic-ciphertext",key_version="fixture",secret_format_version=1)
    return postgres,ids


def as_api(connection, actor=None):
    connection.execute(text("SET LOCAL ROLE rlab_api"))
    if actor:
        connection.execute(text("SELECT set_config('app.actor_user_id',:actor,true)"),{"actor":str(actor)})


def test_design_ddl_and_rls_are_active(design):
    engine,ids = design
    with engine.begin() as connection:
        count = connection.scalar(text("SELECT count(*) FROM pg_tables WHERE schemaname='app'"))
        assert count == 48
        as_api(connection)
        assert connection.scalar(text("SELECT count(*) FROM app.projects")) == 0
        connection.execute(text("SELECT set_config('app.actor_user_id',:actor,true)"),{"actor":str(ids.user_a)})
        assert connection.execute(text("SELECT id FROM app.projects")).scalars().all() == [ids.project_a]
    with pytest.raises(ProgrammingError),engine.begin() as connection:
        as_api(connection,ids.user_a)
        insert(connection,"research_sessions",id=uuid4(),workspace_id=ids.workspace_b,title="Forbidden")
    with engine.begin() as connection:
        connection.execute(text("UPDATE app.users SET status='suspended' WHERE id=:id"),{"id":ids.user_a})
        as_api(connection,ids.user_a)
        assert connection.scalar(text("SELECT count(*) FROM app.projects")) == 0


def test_cross_workspace_foreign_keys_are_enforced_even_for_owner(design):
    engine,ids = design
    with pytest.raises(IntegrityError),engine.begin() as connection:
        insert(connection,"research_sessions",id=uuid4(),workspace_id=ids.workspace_a,project_id=ids.project_b,title="Wrong project")
    with pytest.raises(IntegrityError),engine.begin() as connection:
        insert(connection,"artifact_versions",id=uuid4(),workspace_id=ids.workspace_a,session_id=ids.session_a,artifact_id=ids.artifact,input_revision_id=ids.revision_b,version_no=2,canonical_content="{}",content_sha256=hashlib.sha256(b"{}").digest())


def test_hash_and_version_immutability(design):
    engine,ids = design
    with pytest.raises(IntegrityError),engine.begin() as connection:
        insert(connection,"research_revisions",id=uuid4(),workspace_id=ids.workspace_a,session_id=ids.session_a,version_no=2,canonical_content="{}",content_sha256=b"x"*32)
    with pytest.raises(IntegrityError),engine.begin() as connection:
        connection.execute(text("UPDATE app.artifact_versions SET canonical_content='changed' WHERE id=:id"),{"id":ids.artifact_version})
    with pytest.raises(ProgrammingError),engine.begin() as connection:
        as_api(connection,ids.user_a)
        connection.execute(text("SELECT encrypted_secret FROM app.provider_credentials"))
    with engine.begin() as connection:
        as_api(connection,ids.user_a)
        assert connection.scalar(text("SELECT label FROM app.provider_credentials")) == "Test key"


def test_duplicate_run_and_outbox_publication_are_blocked(design):
    engine,ids = design
    with pytest.raises(IntegrityError),engine.begin() as connection:
        insert(connection,"research_runs",id=uuid4(),workspace_id=ids.workspace_a,requested_by=ids.user_a,session_id=ids.session_a,input_revision_id=ids.revision_a,workflow_version_id=ids.workflow,idempotency_key="one-request",request_sha256=b"x"*32,routing_policy="direct",plan_version_id=ids.plan)
    job = uuid4()
    with pytest.raises(RuntimeError),engine.begin() as connection:
        insert(connection,"jobs",id=job,workspace_id=ids.workspace_a,run_id=ids.run,step_id=ids.second_step,queue_name="research")
        insert(connection,"dispatch_outbox",id=uuid4(),workspace_id=ids.workspace_a,job_id=job,dispatch_no=1,delivery_key=uuid4())
        raise RuntimeError("simulate transaction failure")
    with engine.begin() as connection:
        assert connection.scalar(text("SELECT count(*) FROM app.jobs WHERE id=:id"),{"id":job}) == 0
        assert connection.scalar(text("SELECT count(*) FROM app.dispatch_outbox WHERE job_id=:id"),{"id":job}) == 0
        insert(connection,"dispatch_outbox",id=uuid4(),workspace_id=ids.workspace_a,job_id=ids.job,dispatch_no=1,delivery_key=uuid4())
    with pytest.raises(IntegrityError),engine.begin() as connection:
        insert(connection,"dispatch_outbox",id=uuid4(),workspace_id=ids.workspace_a,job_id=ids.job,dispatch_no=1,delivery_key=uuid4())


def test_old_worker_fence_cannot_finish_reclaimed_job(design):
    engine,ids = design
    with engine.begin() as connection:
        connection.execute(text("UPDATE app.jobs SET state='running',attempt_count=1,fence_token=1,leased_by='worker-1',lease_until=now()+interval '1 minute' WHERE id=:id"),{"id":ids.job})
    with engine.begin() as connection:
        connection.execute(text("UPDATE app.jobs SET state='retry_wait',leased_by=NULL,lease_until=NULL,dispatch_no=2 WHERE id=:id"),{"id":ids.job})
        connection.execute(text("UPDATE app.jobs SET state='running',attempt_count=2,fence_token=2,leased_by='worker-2',lease_until=now()+interval '1 minute' WHERE id=:id"),{"id":ids.job})
    finish = text("UPDATE app.jobs SET state='succeeded',leased_by=NULL,lease_until=NULL WHERE id=:id AND state='running' AND fence_token=:fence AND lease_until>clock_timestamp() AND cancel_requested_at IS NULL RETURNING id")
    with engine.begin() as connection:
        assert connection.execute(finish,{"id":ids.job,"fence":1}).scalar() is None
        assert connection.execute(finish,{"id":ids.job,"fence":2}).scalar() == ids.job


def test_quota_reservation_is_atomic(design):
    engine,ids = design
    counter = uuid4()
    with engine.begin() as connection:
        insert(connection,"quota_counters",id=counter,workspace_id=ids.workspace_a,plan_version_id=ids.plan,resource="worker_slots",period_key="lifetime",limit_units=1)
    def reserve(_):
        with engine.begin() as connection:
            connection.execute(text("SET LOCAL ROLE rlab_worker"))
            row = connection.execute(text("UPDATE app.quota_counters SET reserved_units=reserved_units+1 WHERE id=:id AND reserved_units+consumed_units+1<=limit_units RETURNING id"),{"id":counter}).scalar()
            if row is None:
                return False
            insert(connection,"quota_reservations",id=uuid4(),workspace_id=ids.workspace_a,counter_id=counter,resource="worker_slots",operation_key=str(uuid4()),job_id=ids.job,units=1)
            return True
    with ThreadPoolExecutor(max_workers=4) as workers:
        assert sum(workers.map(reserve,range(4))) == 1


def invocation(connection,ids):
    attempt,call,submission = uuid4(),uuid4(),uuid4()
    insert(connection,"job_attempts",id=attempt,workspace_id=ids.workspace_a,job_id=ids.job,run_id=ids.run,attempt_no=1,fence_token=1,worker_id="fixture",state="running")
    insert(connection,"provider_invocations",id=call,workspace_id=ids.workspace_a,job_id=ids.job,run_id=ids.run,attempt_id=attempt,logical_request_key="one-call",request_sha256=b"x"*32,provider="fixture",selected_model="fixture",funding_source="byok",credential_id=ids.credential,credential_revision=1)
    insert(connection,"provider_submissions",id=submission,workspace_id=ids.workspace_a,invocation_id=call,job_id=ids.job,attempt_id=attempt,submission_no=1)
    return call,submission


def test_usage_reconciliation_does_not_double_count_or_treat_unknown_as_free(design):
    engine,ids = design
    with engine.begin() as connection:
        call,submission = invocation(connection,ids)
        for revision,cost in ((1,Decimal("0.1234567890")),(2,Decimal("0.2234567890"))):
            insert(connection,"usage_records",id=uuid4(),workspace_id=ids.workspace_a,invocation_id=call,submission_id=submission,revision_no=revision,cost_status="known",cost_amount=cost,currency="USD")
        assert connection.scalar(text("SELECT sum(cost_amount) FROM app.current_usage_records")) == Decimal("0.2234567890")
    for status,amount in (("known",None),("unknown",Decimal("0"))):
        with pytest.raises(IntegrityError),engine.begin() as connection:
            insert(connection,"usage_records",id=uuid4(),workspace_id=ids.workspace_a,invocation_id=call,submission_id=submission,revision_no=3,cost_status=status,cost_amount=amount,currency="USD")


def test_webhook_replay_and_api_billing_write_are_denied(design):
    engine,ids = design
    def webhook(connection):
        insert(connection,"billing_webhook_inbox",id=uuid4(),provider="fixture",external_event_id="evt-one",external_object_type="invoice",external_object_id="inv-one",body_sha256=b"x"*32,signature_verified_at=datetime.now(timezone.utc))
    with engine.begin() as connection:
        webhook(connection)
    with pytest.raises(IntegrityError),engine.begin() as connection:
        webhook(connection)
    with pytest.raises(ProgrammingError),engine.begin() as connection:
        as_api(connection,ids.user_a)
        webhook(connection)
    with pytest.raises(ProgrammingError),engine.begin() as connection:
        as_api(connection,ids.user_a)
        connection.execute(text("UPDATE app.plan_versions SET price_minor=1"))


def test_stale_attempt_cannot_publish_a_research_artifact(design):
    engine,ids = design
    old,new = uuid4(),uuid4()
    with engine.begin() as connection:
        connection.execute(text("UPDATE app.jobs SET state='running',attempt_count=1,fence_token=1,leased_by='worker-1',lease_until=now()+interval '1 minute' WHERE id=:id"),{"id":ids.job})
        insert(connection,"job_attempts",id=old,workspace_id=ids.workspace_a,run_id=ids.run,job_id=ids.job,attempt_no=1,fence_token=1,worker_id="worker-1",state="lost")
        connection.execute(text("UPDATE app.jobs SET state='retry_wait',leased_by=NULL,lease_until=NULL,dispatch_no=2 WHERE id=:id"),{"id":ids.job})
        connection.execute(text("UPDATE app.jobs SET state='running',attempt_count=2,fence_token=2,leased_by='worker-2',lease_until=now()+interval '1 minute' WHERE id=:id"),{"id":ids.job})
        insert(connection,"job_attempts",id=new,workspace_id=ids.workspace_a,run_id=ids.run,job_id=ids.job,attempt_no=2,fence_token=2,worker_id="worker-2",state="running")
    def artifact(connection,attempt):
        connection.execute(text("SET LOCAL ROLE rlab_worker"))
        insert(connection,"artifact_versions",id=uuid4(),workspace_id=ids.workspace_a,session_id=ids.session_a,artifact_id=ids.artifact,input_revision_id=ids.revision_a,version_no=2,canonical_content="{}",content_sha256=hashlib.sha256(b"{}").digest(),origin="worker",producer_run_id=ids.run,producer_attempt_id=attempt)
    with pytest.raises(IntegrityError),engine.begin() as connection:
        artifact(connection,old)
    with engine.begin() as connection:
        artifact(connection,new)
    with pytest.raises(IntegrityError),engine.begin() as connection:
        connection.execute(text("UPDATE app.job_attempts SET fence_token=3 WHERE id=:id"),{"id":new})


def test_ready_files_cannot_change_content_or_return_to_quarantine(design):
    engine,ids = design
    ready,quarantined,dataset = uuid4(),uuid4(),uuid4()
    with engine.begin() as connection:
        for identifier,state in ((ready,"ready"),(quarantined,"quarantined")):
            insert(connection,"stored_objects",id=identifier,workspace_id=ids.workspace_a,kind="dataset",bucket="private",object_key=f"workspaces/{ids.workspace_a}/{identifier}",sha256=b"x"*32,size_bytes=10,media_type="text/csv",state=state)
        insert(connection,"datasets",id=dataset,workspace_id=ids.workspace_a,object_id=quarantined,label="Unscanned")
    for statement in ("UPDATE app.stored_objects SET sha256=:digest WHERE id=:id","UPDATE app.stored_objects SET state='quarantined' WHERE id=:id"):
        with pytest.raises(IntegrityError),engine.begin() as connection:
            connection.execute(text(statement),{"id":ready,"digest":b"y"*32})
    with pytest.raises(IntegrityError),engine.begin() as connection:
        insert(connection,"research_revisions",id=uuid4(),workspace_id=ids.workspace_a,session_id=ids.session_a,version_no=2,dataset_id=dataset,canonical_content="{}",content_sha256=hashlib.sha256(b"{}").digest())


def test_payment_scope_currency_and_amount_are_protected(design):
    engine,ids = design
    customer,invoice,charge = uuid4(),uuid4(),uuid4()
    with engine.begin() as connection:
        insert(connection,"billing_customers",id=customer,workspace_id=ids.workspace_a,provider="fixture",external_customer_id="customer-a")
        insert(connection,"invoices",id=invoice,workspace_id=ids.workspace_a,customer_id=customer,provider="fixture",external_invoice_id="invoice-a",currency="USD",total_minor=100,state="paid",issued_at=datetime.now(timezone.utc))
        insert(connection,"payment_transactions",id=charge,workspace_id=ids.workspace_a,invoice_id=invoice,provider="fixture",external_transaction_id="charge-a",kind="charge",state="succeeded",currency="USD",amount_minor=100,occurred_at=datetime.now(timezone.utc))
    with pytest.raises(IntegrityError),engine.begin() as connection:
        insert(connection,"payment_transactions",id=uuid4(),workspace_id=ids.workspace_a,invoice_id=invoice,provider="fixture",external_transaction_id="refund-a",kind="refund",state="succeeded",currency="KRW",amount_minor=100,occurred_at=datetime.now(timezone.utc))
    with pytest.raises(IntegrityError),engine.begin() as connection:
        connection.execute(text("UPDATE app.payment_transactions SET amount_minor=1 WHERE id=:id"),{"id":charge})
    with pytest.raises(IntegrityError),engine.begin() as connection:
        insert(connection,"invoices",id=uuid4(),workspace_id=ids.workspace_b,customer_id=customer,provider="fixture",external_invoice_id="invoice-b",currency="USD",total_minor=100,state="paid",issued_at=datetime.now(timezone.utc))


def test_unknown_provider_response_blocks_automatic_resubmission(design):
    engine,ids = design
    with engine.begin() as connection:
        call,submission = invocation(connection,ids)
        connection.execute(text("UPDATE app.provider_submissions SET state='unknown' WHERE id=:id"),{"id":submission})
        attempt = connection.scalar(text("SELECT attempt_id FROM app.provider_submissions WHERE id=:id"),{"id":submission})
    with pytest.raises(IntegrityError),engine.begin() as connection:
        insert(connection,"provider_submissions",id=uuid4(),workspace_id=ids.workspace_a,invocation_id=call,job_id=ids.job,attempt_id=attempt,submission_no=2)


def test_identity_token_consumption_is_single_use(design):
    engine,ids = design
    token = uuid4()
    with engine.begin() as connection:
        connection.execute(text("SET LOCAL ROLE rlab_identity"))
        insert(connection,"auth_tokens",id=token,user_id=ids.user_a,purpose="verify_email",token_hash=b"x"*32,expires_at=datetime.now(timezone.utc)+timedelta(hours=1))
        consume = text("UPDATE app.auth_tokens SET consumed_at=clock_timestamp() WHERE id=:id AND consumed_at IS NULL AND expires_at>clock_timestamp() RETURNING id")
        assert connection.execute(consume,{"id":token}).scalar() == token
        assert connection.execute(consume,{"id":token}).scalar() is None


def test_byok_job_cannot_silently_switch_to_platform_funding(design):
    engine,ids = design
    with engine.begin() as connection:
        call,_ = invocation(connection,ids)
        attempt = connection.scalar(text("SELECT attempt_id FROM app.provider_invocations WHERE id=:id"),{"id":call})
    with pytest.raises(IntegrityError),engine.begin() as connection:
        connection.execute(text("UPDATE app.provider_invocations SET funding_source='platform',credential_id=NULL,credential_revision=NULL,platform_secret_alias='operator-secret' WHERE id=:id"),{"id":call})
    with pytest.raises(IntegrityError),engine.begin() as connection:
        insert(connection,"provider_invocations",id=uuid4(),workspace_id=ids.workspace_a,job_id=ids.job,run_id=ids.run,attempt_id=attempt,logical_request_key="second-call",request_sha256=b"x"*32,provider="fixture",selected_model="fixture",funding_source="platform",platform_secret_alias="operator-secret",funding_policy="platform_budgeted")


def test_budget_admission_blocks_excess_but_records_actual_overage(design):
    engine,_ = design
    window = uuid4()
    now = datetime.now(timezone.utc)
    with engine.begin() as connection:
        insert(connection,"platform_budget_windows",id=window,currency="USD",period_start=now,period_end=now+timedelta(days=1),limit_amount=Decimal("0.10"),reserved_amount=Decimal("0.09"))
        connection.execute(text("SET LOCAL ROLE rlab_worker"))
        reserve = text("UPDATE app.platform_budget_windows SET reserved_amount=reserved_amount+:amount WHERE id=:id AND spent_amount+reserved_amount+:amount<=limit_amount RETURNING id")
        assert connection.execute(reserve,{"id":window,"amount":Decimal("0.02")}).scalar() is None
        connection.execute(text("UPDATE app.platform_budget_windows SET reserved_amount=0,spent_amount=0.12 WHERE id=:id"),{"id":window})
        assert connection.execute(reserve,{"id":window,"amount":Decimal("0.01")}).scalar() is None


def test_research_worker_cannot_replace_user_keys_or_raise_budget_limits(design):
    engine,ids = design
    with pytest.raises(ProgrammingError),engine.begin() as connection:
        connection.execute(text("SET LOCAL ROLE rlab_worker"))
        connection.execute(text("UPDATE app.provider_credentials SET encrypted_secret=:secret WHERE id=:id"),{"id":ids.credential,"secret":b"replacement"})
    with pytest.raises(ProgrammingError),engine.begin() as connection:
        connection.execute(text("SET LOCAL ROLE rlab_worker"))
        connection.execute(text("UPDATE app.platform_budget_windows SET limit_amount=999999"))
