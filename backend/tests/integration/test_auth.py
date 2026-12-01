"""Fluxos de autenticação ponta a ponta (API em processo + Postgres/Redis reais)."""

import pytest

from tests.integration.conftest import PASSWORD, login, make_tenant, make_tenant_with_email

pytestmark = pytest.mark.integration


def _login_raw(api, email, password=PASSWORD, **extra):
    return api.post("/api/v1/auth/login", json={"email": email, "password": password, **extra})


def test_login_returns_access_token_and_secure_refresh_cookie(api):
    acc = make_tenant()
    r = _login_raw(api, acc.email)
    assert r.status_code == 200
    body = r.json()
    assert body["token_type"] == "bearer" and body["expires_in"] == 900
    assert body["tenant_id"] == str(acc.tenant_id)
    cookie = r.headers["set-cookie"]
    assert "pf_refresh=pfr_" in cookie
    assert "HttpOnly" in cookie
    assert "SameSite=strict" in cookie or "SameSite=Strict" in cookie
    assert "Path=/api/v1/auth" in cookie
    assert r.headers["Cache-Control"] == "no-store"


def test_me_returns_owner_with_all_permissions(api):
    acc = make_tenant()
    r = api.get("/api/v1/auth/me", headers=login(api, acc.email))
    assert r.status_code == 200
    me = r.json()
    assert me["email"] == acc.email
    assert me["role"] == "owner"
    assert me["tenant"]["slug"] == acc.slug
    assert "members:invite" in me["permissions"]


def test_email_is_case_insensitive(api):
    acc = make_tenant()
    assert _login_raw(api, acc.email.upper()).status_code == 200


def test_wrong_password_and_unknown_email_give_identical_errors(api):
    acc = make_tenant()
    r1 = _login_raw(api, acc.email, "senha-errada-123")
    r2 = _login_raw(api, "ninguem@exemplo.com", "senha-errada-123")
    assert r1.status_code == r2.status_code == 401
    assert r1.json()["error"] == r2.json()["error"] == "invalid_credentials"
    assert r1.json()["message"] == r2.json()["message"]


def test_login_rate_limited_after_max_attempts(api):
    acc = make_tenant()
    for _ in range(3):  # LOGIN_MAX_ATTEMPTS=3 nos testes
        assert _login_raw(api, acc.email, "senha-errada-123").status_code == 401
    r = _login_raw(api, acc.email)  # até a senha certa é bloqueada durante a janela
    assert r.status_code == 429
    assert r.json()["error"] == "too_many_attempts"


def test_failed_login_is_audited_without_email_in_clear(api, it_env):
    from sqlalchemy import text

    from app.db.session import get_engine

    acc = make_tenant()
    _login_raw(api, acc.email, "senha-errada-123")
    with get_engine().connect() as c:
        # audit sem tenant não é legível pelo app (RLS), então conferimos via owner.
        assert c.execute(text("SELECT count(*) FROM audit_logs")).scalar_one() == 0
    from sqlalchemy import create_engine

    from tests.integration.conftest import MIGRATIONS_URL

    eng = create_engine(MIGRATIONS_URL)
    try:
        with eng.connect() as c:
            c.execute(text("ALTER TABLE audit_logs NO FORCE ROW LEVEL SECURITY"))
            details = c.execute(text(
                "SELECT details::text FROM audit_logs WHERE action = 'auth.login_failed' "
                "ORDER BY created_at DESC LIMIT 1")).scalar_one()
            c.rollback()  # desfaz o NO FORCE
    finally:
        eng.dispose()
    assert acc.email not in details
    assert "email_fp" in details


def test_refresh_rotates_token(api):
    acc = make_tenant()
    _login_raw(api, acc.email)
    first = api.cookies.get("pf_refresh")
    r = api.post("/api/v1/auth/refresh")
    assert r.status_code == 200
    second = api.cookies.get("pf_refresh")
    assert second and second != first
    assert api.get("/api/v1/auth/me",
                   headers={"Authorization": f"Bearer {r.json()['access_token']}"}
                   ).status_code == 200


def test_refresh_token_reuse_revokes_whole_family(api):
    acc = make_tenant()
    _login_raw(api, acc.email)
    stolen = api.cookies.get("pf_refresh")
    assert api.post("/api/v1/auth/refresh").status_code == 200
    legit = api.cookies.get("pf_refresh")

    api.cookies.clear()
    r = api.post("/api/v1/auth/refresh", cookies={"pf_refresh": stolen})
    assert r.status_code == 401
    assert r.json()["error"] == "refresh_reused"

    api.cookies.clear()
    r = api.post("/api/v1/auth/refresh", cookies={"pf_refresh": legit})
    assert r.status_code == 401  # a família toda foi revogada


def test_logout_revokes_refresh_and_clears_cookie(api):
    acc = make_tenant()
    _login_raw(api, acc.email)
    token = api.cookies.get("pf_refresh")
    r = api.post("/api/v1/auth/logout")
    assert r.status_code == 204
    assert 'pf_refresh=""' in r.headers["set-cookie"] or "Max-Age=0" in r.headers["set-cookie"]
    api.cookies.clear()
    assert api.post("/api/v1/auth/refresh", cookies={"pf_refresh": token}).status_code == 401


def test_logout_without_cookie_is_idempotent(api):
    assert api.post("/api/v1/auth/logout").status_code == 204


def test_refresh_with_forged_tenant_prefix_fails(api):
    a, b = make_tenant(), make_tenant()
    _login_raw(api, a.email)
    token = api.cookies.get("pf_refresh")
    forged = token.replace(a.tenant_id.hex, b.tenant_id.hex)
    api.cookies.clear()
    r = api.post("/api/v1/auth/refresh", cookies={"pf_refresh": forged})
    assert r.status_code == 401


def test_register_flow_when_enabled(api, monkeypatch):
    from app.core.config import get_settings

    monkeypatch.setenv("REGISTRATION_ENABLED", "true")
    get_settings.cache_clear()
    payload = {"tenant_name": "Loja Nova", "tenant_slug": "loja-nova-xyz", "full_name": "Ana",
               "email": "ana-reg@exemplo.com", "password": PASSWORD}
    r = api.post("/api/v1/auth/register", json=payload)
    assert r.status_code == 201, r.text
    assert api.post("/api/v1/auth/register", json=payload).json()["error"] == "email_taken"
    r = api.post("/api/v1/auth/register", json={**payload, "email": "outra@exemplo.com"})
    assert r.status_code == 409 and r.json()["error"] == "slug_taken"
    r = api.post("/api/v1/auth/register",
                 json={**payload, "email": "x@exemplo.com", "tenant_slug": "x-y-z",
                       "password": "fraca"})
    assert r.status_code == 422 and r.json()["error"] == "weak_password"


def test_user_in_two_tenants_chooses_tenant_at_login(api):
    from tests.integration.conftest import invite_and_accept

    a, b = make_tenant(), make_tenant()
    owner_b = login(api, b.email)
    api.cookies.clear()
    # dono de A é convidado para B como operador (usa a senha que já tem)
    invite_and_accept(api, owner_b, "operator", email=a.email)

    h_b = login(api, a.email, tenant_id=b.tenant_id)
    me = api.get("/api/v1/auth/me", headers=h_b).json()
    assert me["tenant"]["id"] == str(b.tenant_id)
    assert me["role"] == "operator"
    assert {m["id"] for m in me["memberships"]} == {str(a.tenant_id), str(b.tenant_id)}

    h_a = login(api, a.email, tenant_id=a.tenant_id)
    assert api.get("/api/v1/auth/me", headers=h_a).json()["role"] == "owner"

    outsider = make_tenant()
    r = _login_raw(api, a.email, tenant_id=str(outsider.tenant_id))
    assert r.status_code == 403


def test_bootstrap_rejects_email_the_api_would_reject(it_env):
    """Regressão: a CLI criava owner com domínio reservado (.local) que não conseguia logar."""
    from app.api.errors import ApiError

    with pytest.raises(ApiError) as exc:
        make_tenant_with_email("dono@empresa.local")
    assert exc.value.code == "invalid_email"


def test_cli_bootstrap_creates_owner_that_can_login(api, monkeypatch, capsys):
    from app.cli import main

    monkeypatch.setenv("PF_BOOTSTRAP_PASSWORD", PASSWORD)
    rc = main(["bootstrap", "--tenant-name", "Via CLI", "--slug", "via-cli",
               "--email", "Cli.Owner@Exemplo.com", "--full-name", "Dono CLI"])
    assert rc == 0, capsys.readouterr().err
    assert api.get("/api/v1/auth/me", headers=login(api, "cli.owner@exemplo.com")).json()[
        "role"] == "owner"
    assert main(["bootstrap", "--tenant-name", "X", "--slug", "x-cli",
                 "--email", "invalido@x.local", "--full-name", "X"]) == 1
