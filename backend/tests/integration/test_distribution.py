"""Distribuição ponta a ponta (API + Postgres/Redis reais) com envio e marketplace FALSOS."""

import base64
import os
import uuid
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from zoneinfo import ZoneInfo

import pytest
from sqlalchemy import create_engine, text

from app.integrations.channels.base import ChannelError, SendResult
from app.integrations.marketplaces import amazon, registry
from app.integrations.marketplaces.base import NormalizedItem
from app.services import channels as channel_service
from app.services import dispatch
from tests.integration.conftest import MIGRATIONS_URL, invite_and_accept, login, make_tenant

pytestmark = pytest.mark.integration


class FakeMarketplace:
    info = amazon.INFO

    def __init__(self):
        self.items: dict[str, NormalizedItem] = {}

    def put(self, ext, price, list_price=None):
        self.items[ext] = NormalizedItem(
            external_id=ext, title=f"Produto {ext}", product_url=None,
            image_url="https://m.media-amazon.com/x.jpg", price=Decimal(price), currency="BRL",
            list_price=Decimal(list_price) if list_price else None, availability="in_stock")

    def check(self):
        pass

    def search(self, *, keywords, category_id, limit):
        return list(self.items.values())[:limit]

    def get_items(self, ids):
        return [self.items[i] for i in ids if i in self.items]


class FakeTelegram:
    def get_me(self):
        return {"username": "promo_bot"}

    def get_chat(self, chat_id):
        if chat_id == "@nao_existe":
            raise ChannelError("telegram_error", "chat not found")
        return {"id": -1001234, "title": "Grupo de Ofertas"}


@pytest.fixture
def env(api, it_env, monkeypatch):
    from app.core.config import get_settings

    monkeypatch.setenv("CREDENTIALS_ENCRYPTION_KEYS", "1:" + base64.b64encode(os.urandom(32)).decode())
    monkeypatch.setenv("CREDENTIALS_ENCRYPTION_ACTIVE_VERSION", "1")
    get_settings.cache_clear()
    market = FakeMarketplace()
    registry.set_client_override(lambda account: market)
    monkeypatch.setattr(channel_service, "TelegramClient", lambda token: FakeTelegram())
    monkeypatch.setattr(channel_service, "telegram_client", lambda ch: FakeTelegram())
    sent: list[tuple[str, str]] = []
    state = {"fail": None}

    def sender(channel, dest, text_, image):
        if state["fail"]:
            raise state["fail"]
        sent.append((dest.external_id, text_))
        return SendResult(external_message_id=str(len(sent)))

    dispatch.set_sender_override(sender)
    acc = make_tenant()
    h = login(api, acc.email)
    yield {"api": api, "h": h, "market": market, "sent": sent, "state": state, "tenant": acc}
    registry.set_client_override(None)
    dispatch.set_sender_override(None)


def _setup(env, tag=True, ext="B0DISPAT01", price="100.00"):
    api, h = env["api"], env["h"]
    acc = api.post("/api/v1/marketplace-accounts/amazon", headers=h, json={
        "label": f"Conta {uuid.uuid4().hex[:6]}", "partner_tag": "minhaloja-20",
        "credential_id": "cred-id", "credential_secret": "segredo"}).json()
    if not tag:
        _sql("UPDATE marketplace_accounts SET affiliate_tag = NULL WHERE id = :i", i=acc["id"])
    env["market"].put(ext, price)
    offer = api.post("/api/v1/products", headers=h, json={
        "marketplace_account_id": acc["id"], "ref": ext}).json()["offer"]
    ch = api.post("/api/v1/channels/telegram", headers=h, json={
        "name": f"Bot {uuid.uuid4().hex[:6]}",
        "bot_token": "123456789:" + "A" * 35}).json()
    dest = api.post(f"/api/v1/channels/{ch['id']}/destinations", headers=h,
                    json={"external_id": "@grupo"}).json()
    return offer, ch, dest


def _sql(stmt, table="marketplace_accounts", **params):
    eng = create_engine(MIGRATIONS_URL)
    try:
        with eng.begin() as c:
            for t in ("marketplace_accounts", "offers", "dispatch_settings", "publications"):
                c.execute(text(f"ALTER TABLE {t} NO FORCE ROW LEVEL SECURITY"))
            c.execute(text(stmt), params)
            for t in ("marketplace_accounts", "offers", "dispatch_settings", "publications"):
                c.execute(text(f"ALTER TABLE {t} FORCE ROW LEVEL SECURITY"))
    finally:
        eng.dispose()


def _settings(env, **changes):
    api, h = env["api"], env["h"]
    s = api.get("/api/v1/dispatch-settings", headers=h).json()
    s.update(changes)
    r = api.put("/api/v1/dispatch-settings", headers=h, json=s)
    assert r.status_code == 200, r.text
    return r.json()


def _dispatch(env, offer, dest, respect=True):
    r = env["api"].post("/api/v1/publications/dispatch", headers=env["h"], json={
        "offer_id": offer["id"], "destination_ids": [dest["id"]], "respect_limits": respect})
    assert r.status_code == 200, r.text
    return r.json()["results"][0]


def _all_day_window(env, **extra):
    return _settings(env, window_start="00:00:00", window_end="00:00:00", **extra)


# ---------------------------------------------------------------- canais


def test_telegram_channel_and_destination(env):
    _, ch, dest = _setup(env)
    assert ch["status"] == "active" and ch["external_id"] == "@promo_bot"
    assert dest["name"] == "Grupo de Ofertas" and dest["external_id"] == "-1001234"
    r = env["api"].post(f"/api/v1/channels/{ch['id']}/destinations", headers=env["h"],
                        json={"external_id": "@nao_existe"})
    assert r.status_code == 422


def test_whatsapp_requires_exact_risk_acknowledgement(env):
    api, h = env["api"], env["h"]
    r = api.post("/api/v1/channels/whatsapp", headers=h,
                 json={"name": "Zap", "risk_acknowledgement": "ok"})
    assert r.status_code == 422 and r.json()["error"] == "risk_not_acknowledged"
    terms = api.get("/api/v1/channels/whatsapp/risk-terms", headers=h).json()["text"]
    r = api.post("/api/v1/channels/whatsapp", headers=h,
                 json={"name": "Zap", "risk_acknowledgement": terms})
    assert r.status_code == 201
    body = r.json()
    assert body["unofficial"] is True
    # Serviço de WhatsApp não está no ar nos testes: o canal fica em erro explícito.
    assert body["status"] == "error"


# ---------------------------------------------------------------- portão e modo teste


def test_preview_and_test_mode_simulates_without_sending(env):
    offer, _, dest = _setup(env)
    _all_day_window(env)
    p = env["api"].get(f"/api/v1/publications/preview/{offer['id']}", headers=env["h"]).json()
    assert p["ok"] and p["test_mode"] is True
    assert "tag=minhaloja-20" in p["link"] and "OFF" not in p["whatsapp"]
    out = _dispatch(env, offer, dest)
    assert out["status"] == "simulated" and out["reason_code"] == "test_mode"
    assert env["sent"] == []


def test_sent_when_test_mode_off_and_duplicates_blocked(env):
    offer, _, dest = _setup(env)
    _all_day_window(env, test_mode=False, min_interval_seconds=0)
    assert _dispatch(env, offer, dest)["status"] == "sent"
    assert len(env["sent"]) == 1 and "tag=minhaloja-20" in env["sent"][0][1]
    # mesmo dia: duplicidade nunca é ignorável, nem no manual (e nada é reenviado)
    assert _dispatch(env, offer, dest)["reason_code"] == "duplicate"
    assert _dispatch(env, offer, dest, respect=False)["reason_code"] == "duplicate"
    assert len(env["sent"]) == 1
    # envio de 2 dias atrás: cai na regra de repetição (ignorável no manual)
    _sql("UPDATE publications SET created_at = now() - interval '2 days', "
         "dedupe_key = dedupe_key || '-old' WHERE status = 'sent'")
    assert _dispatch(env, offer, dest)["reason_code"] == "recently_published"
    assert _dispatch(env, offer, dest, respect=False)["status"] == "sent"
    assert len(env["sent"]) == 2
    pubs = env["api"].get("/api/v1/publications", headers=env["h"]).json()
    assert [p["status"] for p in pubs].count("sent") == 2


def test_missing_affiliate_tag_blocks(env):
    offer, _, dest = _setup(env, tag=False)
    _all_day_window(env)
    out = _dispatch(env, offer, dest, respect=False)
    assert out["status"] == "blocked" and out["reason_code"] == "missing_affiliate_tag"


def test_stale_price_blocks_even_when_ignoring_limits(env):
    offer, _, dest = _setup(env)
    _all_day_window(env)
    _sql("UPDATE offers SET price_checked_at = now() - interval '3 hours' WHERE id = :i",
         i=offer["id"])
    out = _dispatch(env, offer, dest, respect=False)
    assert out["reason_code"] == "price_stale"


def test_interval_daily_limit_and_window(env):
    offer, ch, dest = _setup(env, ext="B0INTERVA1")
    env["market"].put("B0INTERVA2", "50.00")
    acc_id = offer["marketplace_account_id"]
    offer2 = env["api"].post("/api/v1/products", headers=env["h"], json={
        "marketplace_account_id": acc_id, "ref": "B0INTERVA2"}).json()["offer"]
    _all_day_window(env, min_interval_seconds=600)
    assert _dispatch(env, offer, dest)["status"] == "simulated"
    assert _dispatch(env, offer2, dest)["reason_code"] == "interval"
    assert _dispatch(env, offer2, dest, respect=False)["status"] == "simulated"

    _settings(env, min_interval_seconds=0, daily_limit=2)
    env["market"].put("B0INTERVA3", "60.00")
    offer3 = env["api"].post("/api/v1/products", headers=env["h"], json={
        "marketplace_account_id": acc_id, "ref": "B0INTERVA3"}).json()["offer"]
    assert _dispatch(env, offer3, dest)["reason_code"] == "daily_limit"

    local = datetime.now(UTC).astimezone(ZoneInfo("America/Sao_Paulo"))
    start = (local + timedelta(hours=2)).strftime("%H:00:00")
    end = (local + timedelta(hours=3)).strftime("%H:00:00")
    _settings(env, daily_limit=100, window_start=start, window_end=end)
    assert _dispatch(env, offer3, dest)["reason_code"] == "outside_window"


def test_send_failure_recorded_and_channel_marked(env):
    offer, ch, dest = _setup(env)
    _all_day_window(env, test_mode=False)
    env["state"]["fail"] = ChannelError("telegram_unauthorized", "Token do bot inválido")
    out = _dispatch(env, offer, dest)
    assert out["status"] == "failed" and out["reason_code"] == "telegram_unauthorized"
    chans = env["api"].get("/api/v1/channels", headers=env["h"]).json()
    assert next(c for c in chans if c["id"] == ch["id"])["status"] == "error"
    # canal em erro: próximos envios são barrados sem tentar
    env["state"]["fail"] = None
    assert _dispatch(env, offer, dest)["reason_code"] == "channel_inactive"


def test_template_with_unknown_variable_rejected(env):
    s = env["api"].get("/api/v1/dispatch-settings", headers=env["h"]).json()
    s["message_template"] = "Oferta: {titulo} com {cupom_magico} {link}"
    r = env["api"].put("/api/v1/dispatch-settings", headers=env["h"], json=s)
    assert r.status_code == 422 and r.json()["error"] == "unknown_variables"


# ---------------------------------------------------------------- piloto automático


def test_autopilot_respects_rules_and_interval(env):
    offer, ch, dest = _setup(env, ext="B0AUTOPIL1", price="100.00")
    api, h = env["api"], env["h"]
    # 2ª leitura confirma o preço (o piloto só usa preço confirmado)
    env["market"].put("B0AUTOPIL1", "99.00")
    api.post("/api/v1/products", headers=h, json={
        "marketplace_account_id": offer["marketplace_account_id"], "ref": "B0AUTOPIL1"})
    _all_day_window(env, min_interval_seconds=600)
    api.patch(f"/api/v1/destinations/{dest['id']}", headers=h,
              json={"auto_enabled": True, "max_price": "50.00"})
    r = api.post("/api/v1/automation/publications/run", headers=h).json()
    assert r["results"] == []  # nenhuma oferta até R$ 50

    api.patch(f"/api/v1/destinations/{dest['id']}", headers=h, json={"max_price": None})
    r = api.post("/api/v1/automation/publications/run", headers=h).json()
    assert [x["status"] for x in r["results"]] == ["simulated"]
    r2 = api.post("/api/v1/automation/publications/run", headers=h).json()
    assert r2["results"][0]["status"] == "waiting" and r2["results"][0]["reason_code"] == "interval"


# ---------------------------------------------------------------- tag do ML, página, permissões


def test_mercadolivre_affiliate_tag_validation(env):
    api, h = env["api"], env["h"]
    ml = api.post("/api/v1/marketplace-accounts/mercadolivre", headers=h,
                  json={"label": "Loja"}).json()
    r = api.put(f"/api/v1/marketplace-accounts/{ml['id']}/affiliate-tag", headers=h,
                json={"affiliate_tag": "https://www.mercadolivre.com.br/social/meuperfil"})
    assert r.status_code == 422 and "vitrine" in r.json()["message"]
    r = api.put(f"/api/v1/marketplace-accounts/{ml['id']}/affiliate-tag", headers=h, json={
        "affiliate_tag": "https://x.mercadolivre.com.br/p?matt_word=eu&matt_tool=123456"})
    assert r.status_code == 200 and r.json()["affiliate_tag"] == "eu:123456"


def test_import_from_page(env, monkeypatch):
    from app.integrations import page_reader

    def fake_read(url):
        return "mercadolivre", NormalizedItem(
            external_id="MLB1234567890", title="Air Fryer", product_url=url, image_url=None,
            price=Decimal("299.90"), currency="BRL", list_price=None, availability="in_stock")

    monkeypatch.setattr(page_reader, "read_product_page", fake_read)
    r = env["api"].post("/api/v1/products/from-page", headers=env["h"], json={
        "url": "https://produto.mercadolivre.com.br/MLB-1234567890-air-fryer-_JM"})
    assert r.status_code == 201, r.text
    detail = env["api"].get(f"/api/v1/products/{r.json()['offer']['id']}", headers=env["h"]).json()
    assert detail["history"][0]["source"] == "page"
    bad = env["api"].post("/api/v1/products/from-page", headers=env["h"],
                          json={"url": "https://evil.com/MLB-1234567890"})
    assert bad.status_code == 422


def test_viewer_cannot_dispatch_or_manage_channels(env):
    offer, ch, dest = _setup(env)
    _, viewer = invite_and_accept(env["api"], env["h"], "viewer")
    api = env["api"]
    assert api.get("/api/v1/publications", headers=viewer).status_code == 200
    assert api.post("/api/v1/publications/dispatch", headers=viewer, json={
        "offer_id": offer["id"], "destination_ids": [dest["id"]]}).status_code == 403
    assert api.post("/api/v1/channels/telegram", headers=viewer, json={
        "name": "X", "bot_token": "123456789:" + "B" * 35}).status_code == 403
    assert api.post("/api/v1/automation/publications/run", headers=viewer).status_code == 403


def test_channels_isolated_between_tenants(env):
    _, ch, dest = _setup(env)
    other = make_tenant()
    env["api"].cookies.clear()
    ho = login(env["api"], other.email)
    assert env["api"].get("/api/v1/channels", headers=ho).json() == []
    r = env["api"].patch(f"/api/v1/destinations/{dest['id']}", headers=ho, json={"active": False})
    assert r.status_code == 404
