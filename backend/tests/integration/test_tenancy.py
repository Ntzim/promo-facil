"""Isolamento entre tenants, RBAC, convites, membros e tokens de serviço via API."""

import uuid

import pytest

from tests.integration.conftest import PASSWORD, invite_and_accept, login, make_tenant

pytestmark = pytest.mark.integration


@pytest.fixture
def two_tenants(api):
    a, b = make_tenant(), make_tenant()
    ha = login(api, a.email)
    api.cookies.clear()
    hb = login(api, b.email)
    api.cookies.clear()
    return a, ha, b, hb


# ---------------------------------------------------------------- isolamento


def test_tenant_sees_only_own_data(api, two_tenants):
    a, ha, b, hb = two_tenants
    assert api.get("/api/v1/tenant", headers=ha).json()["id"] == str(a.tenant_id)
    members_a = api.get("/api/v1/tenant/members", headers=ha).json()
    assert [m["email"] for m in members_a] == [a.email]
    logs_a = api.get("/api/v1/tenant/audit-logs", headers=ha).json()
    assert logs_a and all(entry["actor_id"] != str(b.user_id) for entry in logs_a)


def test_cannot_manage_member_of_another_tenant(api, two_tenants):
    a, ha, b, hb = two_tenants
    _, member_h = invite_and_accept(api, hb, "viewer")
    target = next(m for m in api.get("/api/v1/tenant/members", headers=hb).json()
                  if m["role"] == "viewer")
    r = api.patch(f"/api/v1/tenant/members/{target['id']}", headers=ha,
                  json={"status": "disabled"})
    assert r.status_code == 404
    r = api.delete(f"/api/v1/tenant/members/{target['id']}", headers=ha)
    assert r.status_code == 404
    assert api.get("/api/v1/auth/me", headers=member_h).status_code == 200


def test_cannot_revoke_invitation_or_token_of_another_tenant(api, two_tenants):
    a, ha, b, hb = two_tenants
    inv = api.post("/api/v1/tenant/invitations", headers=hb,
                   json={"email": "x@exemplo.com", "role": "viewer"}).json()
    tok = api.post("/api/v1/tenant/service-tokens", headers=hb, json={"name": "n8n"}).json()
    assert api.delete(f"/api/v1/tenant/invitations/{inv['id']}", headers=ha).status_code == 404
    assert api.delete(f"/api/v1/tenant/service-tokens/{tok['id']}",
                      headers=ha).status_code == 404


def test_invitation_token_with_forged_tenant_is_rejected(api, two_tenants):
    a, ha, b, hb = two_tenants
    token = api.post("/api/v1/tenant/invitations", headers=ha,
                     json={"email": "y@exemplo.com", "role": "viewer"}).json()["token"]
    forged = token.replace(a.tenant_id.hex, b.tenant_id.hex)
    r = api.post("/api/v1/auth/invitations/accept",
                 json={"token": forged, "full_name": "Yara", "password": PASSWORD})
    assert r.status_code == 400 and r.json()["error"] == "invalid_invitation"


# ---------------------------------------------------------------- convites e papéis


def test_invitation_flow_and_operator_permissions(api, two_tenants):
    a, ha, *_ = two_tenants
    email, op = invite_and_accept(api, ha, "operator")
    me = api.get("/api/v1/auth/me", headers=op).json()
    assert me["role"] == "operator" and me["tenant"]["id"] == str(a.tenant_id)
    assert api.get("/api/v1/tenant/members", headers=op).status_code == 200
    r = api.post("/api/v1/tenant/invitations", headers=op,
                 json={"email": "z@exemplo.com", "role": "viewer"})
    assert r.status_code == 403
    assert api.get("/api/v1/tenant/service-tokens", headers=op).status_code == 403
    assert api.get("/api/v1/tenant/audit-logs", headers=op).status_code == 403
    assert api.patch("/api/v1/tenant", headers=op, json={"name": "Novo"}).status_code == 403


def test_invitation_cannot_be_reused(api, two_tenants):
    a, ha, *_ = two_tenants
    token = api.post("/api/v1/tenant/invitations", headers=ha,
                     json={"email": "w@exemplo.com", "role": "viewer"}).json()["token"]
    body = {"token": token, "full_name": "Wanda", "password": PASSWORD}
    assert api.post("/api/v1/auth/invitations/accept", json=body).status_code == 201
    assert api.post("/api/v1/auth/invitations/accept", json=body).status_code == 400


def test_reinvite_replaces_previous_token(api, two_tenants):
    a, ha, *_ = two_tenants
    t1 = api.post("/api/v1/tenant/invitations", headers=ha,
                  json={"email": "r@exemplo.com", "role": "viewer"}).json()["token"]
    t2 = api.post("/api/v1/tenant/invitations", headers=ha,
                  json={"email": "r@exemplo.com", "role": "operator"}).json()["token"]
    bad = api.post("/api/v1/auth/invitations/accept",
                   json={"token": t1, "full_name": "Rita", "password": PASSWORD})
    assert bad.status_code == 400
    ok = api.post("/api/v1/auth/invitations/accept",
                  json={"token": t2, "full_name": "Rita", "password": PASSWORD})
    assert ok.status_code == 201
    assert len(api.get("/api/v1/tenant/invitations", headers=ha).json()) == 0


def test_inviting_existing_member_conflicts(api, two_tenants):
    a, ha, *_ = two_tenants
    r = api.post("/api/v1/tenant/invitations", headers=ha,
                 json={"email": a.email, "role": "viewer"})
    assert r.status_code == 409 and r.json()["error"] == "already_member"


def test_admin_hierarchy_rules(api, two_tenants):
    a, ha, *_ = two_tenants
    _, admin = invite_and_accept(api, ha, "admin")
    r = api.post("/api/v1/tenant/invitations", headers=admin,
                 json={"email": "o@exemplo.com", "role": "owner"})
    assert r.status_code == 403 and r.json()["error"] == "role_not_assignable"
    owner_m = next(m for m in api.get("/api/v1/tenant/members", headers=ha).json()
                   if m["role"] == "owner")
    r = api.patch(f"/api/v1/tenant/members/{owner_m['id']}", headers=admin,
                  json={"status": "disabled"})
    assert r.status_code == 403 and r.json()["error"] == "member_not_manageable"
    assert api.post("/api/v1/tenant/invitations", headers=admin,
                    json={"email": "v@exemplo.com", "role": "viewer"}).status_code == 201


def test_cannot_manage_self(api, two_tenants):
    a, ha, *_ = two_tenants
    me = next(m for m in api.get("/api/v1/tenant/members", headers=ha).json()
              if m["email"] == a.email)
    r = api.patch(f"/api/v1/tenant/members/{me['id']}", headers=ha, json={"role": "viewer"})
    assert r.status_code == 403 and r.json()["error"] == "self_management"


def test_disabling_member_revokes_access_immediately(api, two_tenants):
    a, ha, *_ = two_tenants
    email, member = invite_and_accept(api, ha, "operator")
    refresh_cookie = api.cookies.get("pf_refresh")
    m = next(x for x in api.get("/api/v1/tenant/members", headers=ha).json()
             if x["email"] == email)
    assert api.patch(f"/api/v1/tenant/members/{m['id']}", headers=ha,
                     json={"status": "disabled"}).status_code == 204
    r = api.get("/api/v1/auth/me", headers=member)
    assert r.status_code == 401 and r.json()["error"] == "access_revoked"
    api.cookies.clear()
    assert api.post("/api/v1/auth/refresh",
                    cookies={"pf_refresh": refresh_cookie}).status_code == 401


def test_role_change_applies_immediately(api, two_tenants):
    a, ha, *_ = two_tenants
    email, member = invite_and_accept(api, ha, "admin")
    assert api.get("/api/v1/tenant/service-tokens", headers=member).status_code == 200
    m = next(x for x in api.get("/api/v1/tenant/members", headers=ha).json()
             if x["email"] == email)
    api.patch(f"/api/v1/tenant/members/{m['id']}", headers=ha, json={"role": "viewer"})
    assert api.get("/api/v1/tenant/service-tokens", headers=member).status_code == 403


def test_remove_member(api, two_tenants):
    a, ha, *_ = two_tenants
    email, member = invite_and_accept(api, ha, "viewer")
    m = next(x for x in api.get("/api/v1/tenant/members", headers=ha).json()
             if x["email"] == email)
    assert api.delete(f"/api/v1/tenant/members/{m['id']}", headers=ha).status_code == 204
    assert api.get("/api/v1/auth/me", headers=member).status_code == 401
    actions = [e["action"] for e in api.get("/api/v1/tenant/audit-logs", headers=ha).json()]
    assert "member.removed" in actions


def test_plan_limit_on_users(api):
    acc = make_tenant(plan="starter")  # starter: 1 usuário
    h = login(api, acc.email)
    r = api.post("/api/v1/tenant/invitations", headers=h,
                 json={"email": "p@exemplo.com", "role": "viewer"})
    assert r.status_code == 403 and r.json()["error"] == "plan_limit_reached"


# ---------------------------------------------------------------- tokens de serviço


def test_service_token_lifecycle(api, two_tenants):
    a, ha, *_ = two_tenants
    created = api.post("/api/v1/tenant/service-tokens", headers=ha,
                       json={"name": "n8n produção", "role": "operator"}).json()
    raw = created["token"]
    assert raw.startswith(f"pfs_{a.tenant_id.hex}_")
    svc = {"Authorization": f"Bearer {raw}"}

    assert api.get("/api/v1/tenant", headers=svc).json()["id"] == str(a.tenant_id)
    # rotas só para pessoas
    assert api.get("/api/v1/auth/me", headers=svc).status_code == 403
    assert api.post("/api/v1/tenant/invitations", headers=svc,
                    json={"email": "s@exemplo.com", "role": "viewer"}).status_code == 403

    listed = api.get("/api/v1/tenant/service-tokens", headers=ha).json()
    assert "token" not in listed[0] and listed[0]["last_used_at"] is not None

    assert api.delete(f"/api/v1/tenant/service-tokens/{created['id']}",
                      headers=ha).status_code == 204
    assert api.get("/api/v1/tenant", headers=svc).status_code == 401


def test_service_token_cannot_be_owner(api, two_tenants):
    a, ha, *_ = two_tenants
    r = api.post("/api/v1/tenant/service-tokens", headers=ha, json={"name": "x", "role": "owner"})
    assert r.status_code == 422


def test_unknown_ids_return_404(api, two_tenants):
    a, ha, *_ = two_tenants
    rid = uuid.uuid4()
    assert api.delete(f"/api/v1/tenant/members/{rid}", headers=ha).status_code == 404
    assert api.delete(f"/api/v1/tenant/invitations/{rid}", headers=ha).status_code == 404
    assert api.delete(f"/api/v1/tenant/service-tokens/{rid}", headers=ha).status_code == 404


def test_update_tenant_name_is_audited(api, two_tenants):
    a, ha, *_ = two_tenants
    r = api.patch("/api/v1/tenant", headers=ha, json={"name": "Operação Principal"})
    assert r.status_code == 200 and r.json()["name"] == "Operação Principal"
    assert r.json()["plan"]["code"] == "business"
    actions = [e["action"] for e in api.get("/api/v1/tenant/audit-logs", headers=ha).json()]
    assert "tenant.updated" in actions and "auth.login_succeeded" in actions
