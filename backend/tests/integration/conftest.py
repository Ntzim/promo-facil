"""Testes de integração contra Postgres e Redis reais (docker compose).

Variáveis:
- PF_IT_DATABASE_URL            papel promofacil_app no banco promofacil_test
- PF_IT_MIGRATIONS_DATABASE_URL papel promofacil_owner no banco promofacil_test
- PF_IT_REDIS_URL               Redis (use um DB separado, ex.: /15, pois é limpo)
- PF_IT_API_URL / PF_IT_N8N_URL opcionais: testes de fumaça da stack em execução

Sem as três primeiras, tudo aqui é pulado. A cada execução o banco de teste é
reconstruído (downgrade base + upgrade head), o que também testa a reversibilidade.
"""

import os
import uuid
from dataclasses import dataclass

import pytest

DB_URL = os.environ.get("PF_IT_DATABASE_URL")
MIGRATIONS_URL = os.environ.get("PF_IT_MIGRATIONS_DATABASE_URL")
REDIS_URL = os.environ.get("PF_IT_REDIS_URL")
API_URL = os.environ.get("PF_IT_API_URL")
N8N_URL = os.environ.get("PF_IT_N8N_URL")
HAS_DB = bool(DB_URL and MIGRATIONS_URL and REDIS_URL)

PASSWORD = "Senha-de-Teste-123"


def pytest_collection_modifyitems(config, items):
    for item in items:
        if "stack" in item.keywords and not (API_URL and N8N_URL):
            item.add_marker(pytest.mark.skip(reason="defina PF_IT_API_URL e PF_IT_N8N_URL"))
        elif "integration" in item.keywords and not HAS_DB:
            item.add_marker(pytest.mark.skip(
                reason="defina PF_IT_DATABASE_URL, PF_IT_MIGRATIONS_DATABASE_URL e PF_IT_REDIS_URL"
            ))


def _clear_caches() -> None:
    from app.core.config import get_settings
    from app.core.ratelimit import get_redis
    from app.db.session import get_engine, get_sessionmaker

    for fn in (get_settings, get_engine, get_sessionmaker, get_redis):
        fn.cache_clear()


@pytest.fixture(scope="session")
def migrated_db():
    from alembic import command
    from alembic.config import Config

    os.environ["MIGRATIONS_DATABASE_URL"] = MIGRATIONS_URL
    cfg = Config(os.path.join(os.path.dirname(__file__), "..", "..", "alembic.ini"))
    command.downgrade(cfg, "base")
    command.upgrade(cfg, "head")
    return cfg


@pytest.fixture
def it_env(migrated_db, monkeypatch):
    """Aponta a aplicação para o banco/Redis de teste."""
    monkeypatch.setenv("DATABASE_URL", DB_URL)
    monkeypatch.setenv("REDIS_URL", REDIS_URL)
    monkeypatch.setenv("LOGIN_MAX_ATTEMPTS", "3")
    _clear_caches()
    from app.core.ratelimit import get_redis

    get_redis().flushdb()
    yield
    from app.db.session import get_engine

    get_engine().dispose()
    _clear_caches()


@pytest.fixture
def api(it_env):
    from fastapi.testclient import TestClient

    from app.main import create_app

    with TestClient(create_app(), raise_server_exceptions=False) as c:
        yield c


@dataclass
class Account:
    tenant_id: uuid.UUID
    user_id: uuid.UUID
    email: str
    slug: str


def make_tenant(plan: str = "business", slug: str | None = None) -> Account:
    from app.api.deps import RequestMeta
    from app.db.session import get_sessionmaker
    from app.services.auth import register_tenant

    slug = slug or f"t-{uuid.uuid4().hex[:10]}"
    email = f"owner-{uuid.uuid4().hex[:8]}@exemplo.com"
    with get_sessionmaker()() as s:
        tenant, user = register_tenant(
            s, tenant_name=f"Tenant {slug}", slug=slug, email=email, full_name="Dono Teste",
            password=PASSWORD, plan_code=plan, meta=RequestMeta("test", None),
        )
    return Account(tenant.id, user.id, email, slug)


def make_tenant_with_email(email: str) -> Account:
    from app.api.deps import RequestMeta
    from app.db.session import get_sessionmaker
    from app.services.auth import register_tenant

    slug = f"t-{uuid.uuid4().hex[:10]}"
    with get_sessionmaker()() as s:
        tenant, user = register_tenant(
            s, tenant_name=f"Tenant {slug}", slug=slug, email=email, full_name="Dono Teste",
            password=PASSWORD, plan_code="business", meta=RequestMeta("test", None),
        )
    return Account(tenant.id, user.id, user.email, slug)


def login(client, email: str, password: str = PASSWORD, tenant_id=None) -> dict[str, str]:
    body = {"email": email, "password": password}
    if tenant_id:
        body["tenant_id"] = str(tenant_id)
    r = client.post("/api/v1/auth/login", json=body)
    assert r.status_code == 200, r.text
    return {"Authorization": f"Bearer {r.json()['access_token']}"}


def invite_and_accept(client, owner_headers, role: str, email: str | None = None,
                      password: str = PASSWORD) -> tuple[str, dict[str, str]]:
    email = email or f"m-{uuid.uuid4().hex[:8]}@exemplo.com"
    r = client.post("/api/v1/tenant/invitations", headers=owner_headers,
                    json={"email": email, "role": role})
    assert r.status_code == 201, r.text
    r2 = client.post("/api/v1/auth/invitations/accept",
                     json={"token": r.json()["token"], "full_name": "Membro", "password": password})
    assert r2.status_code == 201, r2.text
    client.cookies.clear()
    return email, login(client, email, password, tenant_id=r2.json()["tenant_id"])
