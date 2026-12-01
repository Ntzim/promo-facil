"""Garantias do banco: papéis, RLS, grants, migrations e ausência de drift."""

import uuid
from urllib.parse import urlsplit, urlunsplit

import pytest
import redis
from alembic.autogenerate import compare_metadata
from alembic.runtime.migration import MigrationContext
from alembic.script import ScriptDirectory
from sqlalchemy import create_engine, text
from sqlalchemy.exc import DBAPIError, OperationalError, ProgrammingError

from tests.integration.conftest import DB_URL, MIGRATIONS_URL, REDIS_URL, make_tenant

pytestmark = pytest.mark.integration


@pytest.fixture(scope="module")
def engine(migrated_db):
    eng = create_engine(DB_URL)
    yield eng
    eng.dispose()


def _ctx(conn, tenant_id=None, user_id=None):
    conn.execute(
        text("SELECT set_config('app.tenant_id', :t, true), set_config('app.user_id', :u, true)"),
        {"t": str(tenant_id or ""), "u": str(user_id or "")},
    )


# ---------------------------------------------------------------- papéis e grants


def test_app_role_is_not_superuser_and_cannot_bypass_rls(engine):
    with engine.connect() as c:
        row = c.execute(
            text("SELECT rolsuper, rolbypassrls FROM pg_roles WHERE rolname = current_user")
        ).one()
    assert tuple(row) == (False, False)


def test_app_role_cannot_create_tables(engine):
    with engine.connect() as c, pytest.raises(ProgrammingError, match="permission denied"):
        c.execute(text("CREATE TABLE should_fail (id int)"))


def test_app_role_cannot_connect_to_n8n_database():
    eng = create_engine(DB_URL.rsplit("/", 1)[0] + "/n8n")
    try:
        with pytest.raises(OperationalError, match="permission denied"), eng.connect():
            pass
    finally:
        eng.dispose()


@pytest.mark.parametrize(
    "stmt",
    [
        "UPDATE roles SET rank = 1000",
        "INSERT INTO permissions (code, description) VALUES ('x:y', 'x')",
        "DELETE FROM role_permissions",
        "UPDATE subscription_plans SET price_brl = 0",
        "DELETE FROM users",
        "UPDATE audit_logs SET action = 'x'",
        "DELETE FROM audit_logs",
        "DELETE FROM tenants",
        "UPDATE publications SET status = 'sent'",
        "DELETE FROM publications",
        "UPDATE price_history SET price = 1",
        "UPDATE products SET external_id = 'x'",
    ],
)
def test_app_role_write_restrictions(engine, stmt):
    with engine.connect() as c, pytest.raises(ProgrammingError, match="permission denied"):
        c.execute(text(stmt))


# ---------------------------------------------------------------- migrations


def test_migrations_at_head(engine, migrated_db):
    head = ScriptDirectory.from_config(migrated_db).get_current_head()
    with engine.connect() as c:
        assert c.execute(text("SELECT version_num FROM alembic_version")).scalar_one() == head


def test_models_match_migrations_no_drift(migrated_db):
    import app.models  # noqa: F401
    from app.db.base import Base

    eng = create_engine(MIGRATIONS_URL)
    try:
        with eng.connect() as c:
            diff = compare_metadata(
                MigrationContext.configure(c, opts={"compare_type": True}), Base.metadata
            )
    finally:
        eng.dispose()
    assert diff == [], f"models e migrations divergem: {diff}"


# ---------------------------------------------------------------- RLS


def test_every_tenant_table_has_forced_rls_and_policy(engine):
    with engine.connect() as c:
        rows = c.execute(text("""
            SELECT cl.relname, cl.relrowsecurity, cl.relforcerowsecurity,
                   (SELECT count(*) FROM pg_policies p WHERE p.tablename = cl.relname) AS policies
            FROM pg_class cl JOIN pg_namespace n ON n.oid = cl.relnamespace
            WHERE n.nspname = 'public' AND cl.relkind = 'r'
              AND (EXISTS (SELECT 1 FROM information_schema.columns col
                           WHERE col.table_schema = 'public' AND col.table_name = cl.relname
                             AND col.column_name = 'tenant_id')
                   OR cl.relname = 'tenants')
        """)).all()
    assert rows, "nenhuma tabela tenant-scoped encontrada"
    bad = [r.relname for r in rows if not (r.relrowsecurity and r.relforcerowsecurity
                                           and r.policies > 0)]
    assert bad == [], f"tabelas sem RLS forçado/política: {bad}"


TENANT_TABLES = ["tenants", "tenant_memberships", "subscriptions", "refresh_tokens",
                 "invitations", "service_tokens", "audit_logs", "marketplace_accounts", "offers",
                 "price_history", "discovery_searches", "sync_runs", "channels",
                 "channel_destinations", "dispatch_settings", "publications"]


@pytest.mark.parametrize("table", TENANT_TABLES)
def test_without_context_no_rows_are_visible(it_env, engine, table):
    make_tenant()
    with engine.connect() as c:
        assert c.execute(text(f"SELECT count(*) FROM {table}")).scalar_one() == 0  # noqa: S608


def test_tenant_context_sees_only_own_rows(it_env, engine):
    a, b = make_tenant(), make_tenant()
    with engine.connect() as c:
        _ctx(c, a.tenant_id)
        tenants = c.execute(text("SELECT id FROM tenants")).scalars().all()
        members = c.execute(text("SELECT tenant_id FROM tenant_memberships")).scalars().all()
        subs = c.execute(text("SELECT tenant_id FROM subscriptions")).scalars().all()
    assert tenants == [a.tenant_id]
    assert set(members) == {a.tenant_id}
    assert set(subs) == {a.tenant_id}
    assert b.tenant_id not in tenants


def test_cannot_write_rows_for_another_tenant(it_env, engine):
    a, b = make_tenant(), make_tenant()
    with engine.connect() as c:
        _ctx(c, a.tenant_id)
        with pytest.raises(DBAPIError, match="row-level security"):
            c.execute(
                text("INSERT INTO subscriptions (tenant_id, plan_id, status) "
                     "SELECT :b, id, 'trialing' FROM subscription_plans LIMIT 1"),
                {"b": b.tenant_id},
            )


def test_cannot_move_row_to_another_tenant(it_env, engine):
    a, b = make_tenant(), make_tenant()
    with engine.connect() as c:
        _ctx(c, a.tenant_id)
        with pytest.raises(DBAPIError, match="row-level security"):
            c.execute(text("UPDATE tenant_memberships SET tenant_id = :b"), {"b": b.tenant_id})


def test_update_of_other_tenant_affects_zero_rows(it_env, engine):
    a, b = make_tenant(), make_tenant()
    with engine.connect() as c:
        _ctx(c, a.tenant_id)
        res = c.execute(text("UPDATE tenants SET name = 'hackeado' WHERE id = :b"),
                        {"b": b.tenant_id})
        assert res.rowcount == 0


def test_user_context_sees_own_memberships_across_tenants_but_not_others(it_env, engine):
    a = make_tenant()
    other = make_tenant()
    with engine.connect() as c:
        _ctx(c, user_id=a.user_id)
        rows = c.execute(text("SELECT user_id FROM tenant_memberships")).scalars().all()
    assert rows == [a.user_id]
    assert other.user_id not in rows


def test_tenant_context_is_scoped_to_transaction(it_env, engine):
    tenant = uuid.uuid4()
    with engine.connect() as c:
        assert c.execute(text("SELECT app_current_tenant_id()")).scalar_one() is None
        c.commit()
        with c.begin():
            _ctx(c, tenant)
            assert c.execute(text("SELECT app_current_tenant_id()")).scalar_one() == tenant
        assert c.execute(text("SELECT app_current_tenant_id()")).scalar_one() is None


def test_session_context_survives_commit(it_env):
    """O listener after_begin reaplica o contexto em cada nova transação da sessão."""
    from app.db.session import get_sessionmaker

    a = make_tenant()
    with get_sessionmaker()() as s:
        s.set_context(tenant_id=a.tenant_id)
        assert s.execute(text("SELECT count(*) FROM tenants")).scalar_one() == 1
        s.commit()
        assert s.execute(text("SELECT app_current_tenant_id()")).scalar_one() == a.tenant_id
        assert s.execute(text("SELECT count(*) FROM tenants")).scalar_one() == 1


# ---------------------------------------------------------------- Redis


def test_redis_responds_and_requires_auth():
    assert redis.Redis.from_url(REDIS_URL).ping() is True
    parts = urlsplit(REDIS_URL)
    no_auth = urlunsplit(parts._replace(netloc=parts.netloc.rsplit("@", 1)[1]))
    with pytest.raises(redis.exceptions.AuthenticationError):
        redis.Redis.from_url(no_auth).ping()
