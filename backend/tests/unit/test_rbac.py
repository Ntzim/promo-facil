import uuid

import pytest

from app.api.deps import Principal
from app.api.errors import ApiError
from app.models import Role
from app.services.access import ensure_can_assign, ensure_can_manage

RANKS = {"owner": 100, "admin": 80, "operator": 50, "viewer": 10}


def _p(role: str) -> Principal:
    return Principal(kind="user", tenant_id=uuid.uuid4(), user_id=uuid.uuid4(), role_code=role,
                     role_rank=RANKS[role], permissions=frozenset())


def _r(code: str) -> Role:
    return Role(code=code, name=code, rank=RANKS[code])


@pytest.mark.parametrize("target", ["owner", "admin", "operator", "viewer"])
def test_owner_can_assign_and_manage_any_role(target):
    ensure_can_assign(_p("owner"), _r(target))
    ensure_can_manage(_p("owner"), RANKS[target])


@pytest.mark.parametrize("target", ["owner", "admin"])
def test_admin_cannot_assign_or_manage_equal_or_higher(target):
    with pytest.raises(ApiError) as e:
        ensure_can_assign(_p("admin"), _r(target))
    assert e.value.code == "role_not_assignable"
    with pytest.raises(ApiError):
        ensure_can_manage(_p("admin"), RANKS[target])


@pytest.mark.parametrize("target", ["operator", "viewer"])
def test_admin_can_assign_lower_roles(target):
    ensure_can_assign(_p("admin"), _r(target))
    ensure_can_manage(_p("admin"), RANKS[target])


def test_unauthenticated_routes_return_401_with_standard_error(client):
    r = client.get("/api/v1/tenant")
    assert r.status_code == 401
    assert r.json()["error"] == "unauthorized"
    assert r.headers["WWW-Authenticate"] == "Bearer"


def test_garbage_bearer_token_is_401(client):
    r = client.get("/api/v1/auth/me", headers={"Authorization": "Bearer abc.def.ghi"})
    assert r.status_code == 401
    assert r.json()["error"] == "invalid_token"


def test_malformed_service_token_is_401(client):
    r = client.get("/api/v1/tenant", headers={"Authorization": "Bearer pfs_naovalido"})
    assert r.status_code == 401


def test_register_disabled_by_default(client):
    r = client.post("/api/v1/auth/register", json={
        "tenant_name": "Teste", "tenant_slug": "teste", "full_name": "Fulano",
        "email": "a@exemplo.com", "password": "Correta-Cavalo-42"})
    assert r.status_code == 403
    assert r.json()["error"] == "registration_disabled"
