"""Marketplaces, captura, preços e produtos ponta a ponta (API + Postgres/Redis reais).

As chamadas ao marketplace usam um cliente FALSO injetado via registry.set_client_override:
estes testes validam o nosso pipeline (dedupe, histórico, RLS, travas, status), não a API
externa.
"""

import uuid
from datetime import UTC, datetime, timedelta
from decimal import Decimal

import pytest
from sqlalchemy import create_engine, text

from app.integrations.marketplaces import amazon, registry
from app.integrations.marketplaces.base import AuthenticationError, NormalizedItem
from tests.integration.conftest import MIGRATIONS_URL, invite_and_accept, login, make_tenant

pytestmark = pytest.mark.integration

SECRET = "segredo-da-amazon-NAO-PODE-VAZAR"


class FakeClient:
    info = amazon.INFO

    def __init__(self):
        self.catalog: dict[str, NormalizedItem] = {}
        self.search_ids: list[str] = []
        self.error: Exception | None = None
        self.calls: list[str] = []

    def put(self, ext, price, *, list_price=None, availability="in_stock", title=None):
        self.catalog[ext] = NormalizedItem(
            external_id=ext, title=title or f"Produto {ext}",
            product_url=f"https://www.amazon.com.br/dp/{ext}?tag=t-20", image_url=None,
            price=Decimal(price) if price is not None else None, currency="BRL",
            list_price=Decimal(list_price) if list_price else None, availability=availability)

    def check(self):
        self.calls.append("check")
        if self.error:
            raise self.error

    def search(self, *, keywords, category_id, limit):
        self.calls.append("search")
        if self.error:
            raise self.error
        return [self.catalog[i] for i in self.search_ids][:limit]

    def get_items(self, ids):
        self.calls.append("get_items")
        if self.error:
            raise self.error
        return [self.catalog[i] for i in ids if i in self.catalog]


@pytest.fixture
def fake(it_env, monkeypatch):
    import base64
    import os

    from app.core.config import get_settings

    key = base64.b64encode(os.urandom(32)).decode()
    monkeypatch.setenv("CREDENTIALS_ENCRYPTION_KEYS", f"1:{key}")
    monkeypatch.setenv("CREDENTIALS_ENCRYPTION_ACTIVE_VERSION", "1")
    get_settings.cache_clear()
    client = FakeClient()
    registry.set_client_override(lambda account: client)
    yield client
    registry.set_client_override(None)


@pytest.fixture
def owner(api, fake):
    acc = make_tenant()
    return acc, login(api, acc.email)


def _amazon_account(api, headers, label="Principal"):
    r = api.post("/api/v1/marketplace-accounts/amazon", headers=headers, json={
        "label": label, "partner_tag": "minhatag-20", "credential_id": "cred-id-123",
        "credential_secret": SECRET})
    assert r.status_code == 201, r.text
    return r.json()


def _search(api, headers, account_id, **extra):
    body = {"marketplace_account_id": account_id, "name": "Fones", "keywords": "fone bluetooth",
            "max_results": 10, **extra}
    r = api.post("/api/v1/discovery/searches", headers=headers, json=body)
    assert r.status_code == 201, r.text
    return r.json()


# ---------------------------------------------------------------- contas


def test_marketplaces_catalog_is_honest_about_verification(api, owner):
    _, h = owner
    data = {m["code"]: m for m in api.get("/api/v1/marketplaces", headers=h).json()}
    assert data["amazon"]["verified_live"] is False
    assert data["mercadolivre"]["verified_live"] is False
    assert data["mercadolivre"]["platform_configured"] is False
    assert data["amazon"]["capabilities"]["ratings"] is False


def test_amazon_account_credentials_are_encrypted_and_never_returned(api, owner):
    _, h = owner
    acc = _amazon_account(api, h)
    assert acc["status"] == "unverified" and acc["has_credentials"] is True
    listed = api.get("/api/v1/marketplace-accounts", headers=h).text
    assert SECRET not in listed and "cred-id-123" not in listed
    eng = create_engine(MIGRATIONS_URL)
    try:
        with eng.connect() as c:
            c.execute(text("ALTER TABLE marketplace_accounts NO FORCE ROW LEVEL SECURITY"))
            blob = c.execute(text("SELECT credentials_enc FROM marketplace_accounts WHERE id=:i"),
                             {"i": acc["id"]}).scalar_one()
            c.rollback()
    finally:
        eng.dispose()
    assert SECRET.encode() not in blob and b"cred-id-123" not in blob


def test_account_without_crypto_key_fails_explicitly(api, owner, monkeypatch):
    from app.core.config import get_settings

    _, h = owner
    monkeypatch.delenv("CREDENTIALS_ENCRYPTION_KEYS")
    monkeypatch.delenv("CREDENTIALS_ENCRYPTION_ACTIVE_VERSION")
    get_settings.cache_clear()
    r = api.post("/api/v1/marketplace-accounts/amazon", headers=h, json={
        "label": "Conta X", "partner_tag": "tag-20", "credential_id": "cred-id",
        "credential_secret": "s3cr"})
    assert r.status_code == 503 and r.json()["error"] == "crypto_not_configured"


def test_check_account_updates_status(api, owner, fake):
    _, h = owner
    acc = _amazon_account(api, h)
    r = api.post(f"/api/v1/marketplace-accounts/{acc['id']}/check", headers=h)
    assert r.json()["status"] == "active"
    fake.error = AuthenticationError("Credenciais recusadas", detail="HTTP 401")
    r = api.post(f"/api/v1/marketplace-accounts/{acc['id']}/check", headers=h)
    assert r.json()["status"] == "credentials_expired"
    assert "recusadas" in r.json()["status_detail"]


def test_duplicate_label_conflicts(api, owner):
    _, h = owner
    _amazon_account(api, h)
    r = api.post("/api/v1/marketplace-accounts/amazon", headers=h, json={
        "label": "Principal", "partner_tag": "tag-20", "credential_id": "cred-x",
        "credential_secret": "s3cr"})
    assert r.status_code == 409


def test_mercadolivre_without_platform_app_is_explicitly_not_configured(api, owner):
    _, h = owner
    r = api.post("/api/v1/marketplace-accounts/mercadolivre", headers=h, json={"label": "Loja"})
    assert r.status_code == 201 and r.json()["status"] == "not_configured"
    r = api.post(f"/api/v1/marketplace-accounts/{r.json()['id']}/oauth/start", headers=h)
    assert r.status_code == 409 and r.json()["error"] == "integration_not_configured"


def test_mercadolivre_oauth_flow_with_single_use_state(api, owner, monkeypatch):
    from app.core.config import get_settings
    from app.integrations.marketplaces import mercadolivre

    _, h = owner
    for k, v in {"MERCADOLIVRE_CLIENT_ID": "app", "MERCADOLIVRE_CLIENT_SECRET": "sec",
                 "MERCADOLIVRE_REDIRECT_URI": "https://x.test/cb"}.items():
        monkeypatch.setenv(k, v)
    get_settings.cache_clear()
    monkeypatch.setattr(mercadolivre, "exchange_code", lambda code: mercadolivre.MercadoLivreTokens(
        access_token="a", refresh_token="r", expires_at=datetime.now(UTC) + timedelta(hours=6),
        user_id="777"))

    acc = api.post("/api/v1/marketplace-accounts/mercadolivre", headers=h,
                   json={"label": "Loja"}).json()
    assert acc["status"] == "pending_authorization"
    url = api.post(f"/api/v1/marketplace-accounts/{acc['id']}/oauth/start", headers=h).json()[
        "authorization_url"]
    state = url.split("state=")[1].split("&")[0]

    r = api.get("/api/v1/integrations/mercadolivre/callback",
                params={"code": "c0de", "state": state}, follow_redirects=False)
    assert r.status_code == 303 and "conectado=" in r.headers["location"]
    got = next(a for a in api.get("/api/v1/marketplace-accounts", headers=h).json()
               if a["id"] == acc["id"])
    assert got["status"] == "active" and got["external_account_id"] == "777"
    assert got["has_credentials"] is True

    r = api.get("/api/v1/integrations/mercadolivre/callback",
                params={"code": "c0de", "state": state}, follow_redirects=False)
    assert "erro=estado_invalido" in r.headers["location"]  # state é de uso único


def test_oauth_callback_with_unknown_state_is_rejected(api, it_env):
    r = api.get("/api/v1/integrations/mercadolivre/callback",
                params={"code": "x", "state": "inexistente"}, follow_redirects=False)
    assert r.status_code == 303 and "erro=estado_invalido" in r.headers["location"]


# ---------------------------------------------------------------- captura


def test_discovery_creates_offers_and_rerun_does_not_duplicate(api, owner, fake):
    _, h = owner
    acc = _amazon_account(api, h)
    s = _search(api, h, acc["id"])
    fake.put("B0AAAAAAA1", "100.00")
    fake.put("B0AAAAAAA2", "50.00")
    fake.search_ids = ["B0AAAAAAA1", "B0AAAAAAA2"]

    run = api.post("/api/v1/products/sync", headers=h, json={"search_id": s["id"]}).json()
    assert (run["status"], run["items_found"], run["items_new"]) == ("succeeded", 2, 2)

    fake.put("B0AAAAAAA1", "98.00")
    run2 = api.post("/api/v1/products/sync", headers=h, json={"search_id": s["id"]}).json()
    assert (run2["items_new"], run2["items_updated"]) == (0, 2)

    page = api.get("/api/v1/products", headers=h).json()
    assert page["total"] == 2
    p1 = next(i for i in page["items"] if i["external_id"] == "B0AAAAAAA1")
    assert p1["current_price"] == "98.00" and p1["price_status"] == "confirmed"
    assert p1["price_fresh"] is True
    detail = api.get(f"/api/v1/products/{p1['id']}", headers=h).json()
    assert [o["price"] for o in detail["history"]] == ["98.00", "100.00"]


def test_discovery_failure_is_recorded_and_updates_account(api, owner, fake):
    _, h = owner
    acc = _amazon_account(api, h)
    s = _search(api, h, acc["id"])
    fake.error = AuthenticationError("Credenciais recusadas", detail="amazon HTTP 401")
    run = api.post("/api/v1/products/sync", headers=h, json={"search_id": s["id"]}).json()
    assert run["status"] == "failed" and run["error_code"] == "authentication_failed"
    account = api.get("/api/v1/marketplace-accounts", headers=h).json()[0]
    assert account["status"] == "credentials_expired"
    runs = api.get("/api/v1/sync-runs", headers=h).json()
    assert runs[0]["error_code"] == "authentication_failed"


def test_discovery_with_unauthorized_account_is_skipped(api, owner, fake):
    _, h = owner
    ml = api.post("/api/v1/marketplace-accounts/mercadolivre", headers=h,
                  json={"label": "Loja"}).json()
    s = _search(api, h, ml["id"])
    run = api.post("/api/v1/products/sync", headers=h, json={"search_id": s["id"]}).json()
    assert run["status"] == "skipped" and run["error_code"] == "not_configured"
    assert fake.calls == []  # nenhuma chamada externa


def test_amazon_search_requires_keywords(api, owner):
    _, h = owner
    acc = _amazon_account(api, h)
    r = api.post("/api/v1/discovery/searches", headers=h, json={
        "marketplace_account_id": acc["id"], "name": "Cat", "category_id": "123"})
    assert r.status_code == 422 and r.json()["error"] == "keywords_required"


# ---------------------------------------------------------------- preço e desconto


def test_discount_only_with_traceable_reference(it_env, fake):
    """Usa o serviço direto para controlar o tempo das leituras."""
    from app.db.session import get_sessionmaker
    from app.models import MarketplaceAccount
    from app.services.catalog import ingest

    t = make_tenant()
    t0 = datetime.now(UTC) - timedelta(hours=60)
    with get_sessionmaker()() as s:
        s.set_context(tenant_id=t.tenant_id)
        account = MarketplaceAccount(id=uuid.uuid4(), tenant_id=t.tenant_id, marketplace="amazon",
                                     label="A", status="active")
        s.add(account)
        s.flush()

        def read(price, at, list_price=None):
            return ingest(s, account=account, source="discovery", now=at, item=NormalizedItem(
                external_id="B0DISCOUNT", title="X", product_url=None, image_url=None,
                price=Decimal(price), currency="BRL",
                list_price=Decimal(list_price) if list_price else None,
                availability="in_stock")).offer

        o = read("100.00", t0, list_price="150.00")
        assert o.price_status == "unverified" and o.discount_pct is None  # 1ª leitura
        o = read("100.00", t0 + timedelta(hours=26))
        assert o.price_status == "confirmed" and o.discount_pct is None  # sem queda
        o = read("80.00", t0 + timedelta(hours=52))
        assert o.reference_price_source == "observed_median_30d"
        assert o.reference_price == Decimal("100.00") and o.discount_pct == Decimal("20.00")
        o = read("20.00", t0 + timedelta(hours=53))
        assert o.price_status == "needs_review" and o.discount_pct is None  # queda suspeita
        s.commit()


# ---------------------------------------------------------------- importação manual


def test_import_product_by_url(api, owner, fake):
    _, h = owner
    acc = _amazon_account(api, h)
    fake.put("B0IMPORT01", "59.90")
    r = api.post("/api/v1/products", headers=h, json={
        "marketplace_account_id": acc["id"],
        "ref": "https://www.amazon.com.br/Produto/dp/B0IMPORT01/ref=x"})
    assert r.status_code == 201, r.text
    assert r.json()["offer"]["external_id"] == "B0IMPORT01"
    bad = api.post("/api/v1/products", headers=h, json={
        "marketplace_account_id": acc["id"], "ref": "https://amazon.com.br.evil.io/dp/B0IMPORT01"})
    assert bad.status_code == 422 and bad.json()["error"] == "invalid_product_ref"
    missing = api.post("/api/v1/products", headers=h, json={
        "marketplace_account_id": acc["id"], "ref": "B0NAOEXIST"})
    assert missing.status_code == 201 and missing.json()["offer"] is None
    assert missing.json()["run"]["status"] == "partial"


# ---------------------------------------------------------------- isolamento


def test_offers_isolated_but_product_identity_shared(api, fake):
    a, b = make_tenant(), make_tenant()
    ha = login(api, a.email)
    api.cookies.clear()
    hb = login(api, b.email)
    fake.put("B0SHARED01", "10.00")
    for h in (ha, hb):
        acc = _amazon_account(api, h)
        api.post("/api/v1/products", headers=h,
                 json={"marketplace_account_id": acc["id"], "ref": "B0SHARED01"})
    items_a = api.get("/api/v1/products", headers=ha).json()["items"]
    items_b = api.get("/api/v1/products", headers=hb).json()["items"]
    assert len(items_a) == len(items_b) == 1
    assert items_a[0]["id"] != items_b[0]["id"]  # ofertas separadas
    assert items_a[0]["product_id"] == items_b[0]["product_id"]  # identidade global única
    assert api.get(f"/api/v1/products/{items_b[0]['id']}", headers=ha).status_code == 404


# ---------------------------------------------------------------- automação e permissões


def test_automation_with_service_token_runs_due_searches_and_refresh(api, owner, fake):
    _, h = owner
    acc = _amazon_account(api, h)
    _search(api, h, acc["id"])
    fake.put("B0AUTO0001", "30.00")
    fake.search_ids = ["B0AUTO0001"]
    token = api.post("/api/v1/tenant/service-tokens", headers=h,
                     json={"name": "n8n", "role": "operator"}).json()["token"]
    svc = {"Authorization": f"Bearer {token}"}

    first = api.post("/api/v1/automation/discovery/run-due", headers=svc).json()
    assert first["status"] == "ok" and len(first["runs"]) == 1
    again = api.post("/api/v1/automation/discovery/run-due", headers=svc).json()
    assert again["runs"] == []  # próxima execução só após o intervalo

    # Força o preço a envelhecer e atualiza: item sumiu da API -> disponibilidade desconhecida.
    eng = create_engine(MIGRATIONS_URL)
    try:
        with eng.begin() as c:
            c.execute(text("ALTER TABLE offers NO FORCE ROW LEVEL SECURITY"))
            c.execute(text("UPDATE offers SET price_checked_at = now() - interval '1 day'"))
            c.execute(text("ALTER TABLE offers FORCE ROW LEVEL SECURITY"))
    finally:
        eng.dispose()
    fake.catalog.clear()
    res = api.post("/api/v1/automation/prices/refresh", headers=svc, json={"limit": 10}).json()
    assert res["runs"][0]["status"] == "partial"
    item = api.get("/api/v1/products", headers=h).json()["items"][0]
    assert item["availability"] == "unknown" and item["current_price"] is None


def test_concurrent_run_due_is_skipped_by_lock(api, owner):
    from app.core.ratelimit import get_redis

    acc, h = owner
    get_redis().set(f"lock:discovery:{acc.tenant_id}", b"1", ex=60)
    r = api.post("/api/v1/automation/discovery/run-due", headers=h).json()
    assert r["status"] == "skipped"


def test_viewer_can_read_but_not_write(api, owner):
    _, h = owner
    acc = _amazon_account(api, h)
    _, viewer = invite_and_accept(api, h, "viewer")
    assert api.get("/api/v1/products", headers=viewer).status_code == 200
    assert api.post("/api/v1/discovery/searches", headers=viewer, json={
        "marketplace_account_id": acc["id"], "name": "X", "keywords": "abc"}).status_code == 403
    assert api.post("/api/v1/marketplace-accounts/mercadolivre", headers=viewer,
                    json={"label": "L"}).status_code == 403
    assert api.post("/api/v1/automation/discovery/run-due", headers=viewer).status_code == 403


def test_deleting_account_cascades_searches_and_keeps_offers(api, owner, fake):
    _, h = owner
    acc = _amazon_account(api, h)
    _search(api, h, acc["id"])
    fake.put("B0KEEP0001", "10.00")
    api.post("/api/v1/products", headers=h,
             json={"marketplace_account_id": acc["id"], "ref": "B0KEEP0001"})
    assert api.delete(f"/api/v1/marketplace-accounts/{acc['id']}", headers=h).status_code == 204
    assert api.get("/api/v1/discovery/searches", headers=h).json() == []
    item = api.get("/api/v1/products", headers=h).json()["items"][0]
    assert item["marketplace_account_id"] is None
