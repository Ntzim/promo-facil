"""Testes dos adapters com HTTP simulado (httpx.MockTransport).

ATENÇÃO: as respostas abaixo são SINTÉTICAS, montadas a partir dos formatos descritos na
documentação (Amazon Creators API, lida em 2026-11-30) e do contrato público histórico do
Mercado Livre. Elas verificam a tradução e o tratamento de erros, NÃO provam que a API
real responde assim. A validação real depende de credenciais (ver docs/MARKETPLACES.md).
"""

import json
from datetime import UTC, datetime, timedelta
from decimal import Decimal

import httpx
import pytest

from app.integrations.http import IntegrationHttp
from app.integrations.marketplaces import amazon, mercadolivre
from app.integrations.marketplaces.base import (
    AccessDeniedError,
    AuthenticationError,
    MarketplaceError,
    NotConfiguredError,
    ProviderUnavailableError,
)

# ---------------------------------------------------------------- helpers


def http_with(handler) -> tuple[IntegrationHttp, list[httpx.Request]]:
    calls: list[httpx.Request] = []

    def wrapped(request: httpx.Request) -> httpx.Response:
        calls.append(request)
        return handler(request)

    client = httpx.Client(transport=httpx.MockTransport(wrapped))
    return IntegrationHttp(provider="test", throttle_key="t", policy=None, client=client,
                           sleep=lambda _s: None), calls


def amz_item(asin="B0TESTE001", price=199.9, basis=249.9, availability="IN_STOCK"):
    listing = {"price": {"money": {"amount": price, "currency": "BRL"}},
               "availability": {"type": availability}}
    if basis is not None:
        listing["price"]["savingBasis"] = {"money": {"amount": basis, "currency": "BRL"},
                                           "savingBasisType": "LIST_PRICE"}
    return {
        "asin": asin,
        "detailPageURL": f"https://www.amazon.com.br/dp/{asin}?tag=minhatag-20",
        "itemInfo": {"title": {"displayValue": "Fone Bluetooth X"}},
        "images": {"primary": {"large": {"url": "https://m.media-amazon.com/x.jpg"}}},
        "offersV2": {"listings": [listing]},
        "customerReviews": None,
    }


def amazon_client(handler):
    amazon.reset_token_cache()
    http, calls = http_with(handler)
    creds = amazon.AmazonCredentials(credential_id="cred-id", credential_secret="cred-secret")
    return amazon.AmazonClient(account_key="acc-1", credentials=creds,
                               partner_tag="minhatag-20", http=http), calls


def token_ok(request):
    return httpx.Response(200, json={"access_token": "tok-123", "token_type": "bearer",
                                     "expires_in": 3600})


# ---------------------------------------------------------------- Amazon


def test_amazon_parse_item_maps_documented_fields():
    item = amazon.parse_item(amz_item())
    assert item.external_id == "B0TESTE001"
    assert item.title == "Fone Bluetooth X"
    assert item.price == Decimal("199.90")
    assert item.list_price == Decimal("249.90")
    assert item.availability == "in_stock"
    assert item.rating is None  # a API não fornece avaliações
    assert "tag=minhatag-20" in item.product_url


def test_amazon_parse_ignores_list_price_not_higher_and_unknown_availability():
    item = amazon.parse_item(amz_item(price=100, basis=90, availability="PREORDER"))
    assert item.list_price is None
    assert item.availability == "unknown"
    assert amazon.parse_item({"asin": "X"}) is None  # sem título: descartado


def test_amazon_search_uses_oauth_token_headers_and_body():
    def handler(req: httpx.Request):
        if req.url.host == "api.amazon.com":
            body = json.loads(req.content)
            assert body == {"grant_type": "client_credentials", "client_id": "cred-id",
                            "client_secret": "cred-secret", "scope": "creatorsapi::default"}
            return token_ok(req)
        assert str(req.url) == "https://creatorsapi.amazon/catalog/v1/searchItems"
        assert req.headers["Authorization"] == "Bearer tok-123"
        assert req.headers["x-marketplace"] == "www.amazon.com.br"
        body = json.loads(req.content)
        assert body["partnerTag"] == "minhatag-20" and body["keywords"] == "fone"
        assert "offersV2.listings.price" in body["resources"]
        return httpx.Response(200, json={"searchResult": {"items": [amz_item()]}})

    client, calls = amazon_client(handler)
    items = client.search(keywords="fone", category_id=None, limit=5)
    assert [i.external_id for i in items] == ["B0TESTE001"]
    client.search(keywords="fone", category_id=None, limit=5)
    assert sum(1 for c in calls if c.url.host == "api.amazon.com") == 1  # token em cache


def test_amazon_search_paginates_until_limit():
    def handler(req):
        if req.url.host == "api.amazon.com":
            return token_ok(req)
        page = json.loads(req.content)["itemPage"]
        return httpx.Response(200, json={"searchResult": {"items": [
            amz_item(asin=f"B0PAGE{page}{i:03d}") for i in range(10)]}})

    client, _ = amazon_client(handler)
    assert len(client.search(keywords="x", category_id=None, limit=25)) == 25


def test_amazon_get_items_chunks_by_10_and_skips_errors():
    def handler(req):
        if req.url.host == "api.amazon.com":
            return token_ok(req)
        ids = json.loads(req.content)["itemIds"]
        assert len(ids) <= 10
        return httpx.Response(200, json={
            "itemsResult": {"items": [amz_item(asin=i) for i in ids[:-1]]},
            "errors": [{"code": "ItemNotAccessible", "message": ids[-1]}],
        })

    client, calls = amazon_client(handler)
    out = client.get_items([f"B0ITEM{n:04d}" for n in range(12)])
    assert len(out) == 10  # 12 pedidos, 2 lotes, 1 erro por lote
    assert sum(1 for c in calls if c.url.host == "creatorsapi.amazon") == 2


def test_amazon_bad_credentials_raise_authentication_error():
    client, _ = amazon_client(lambda req: httpx.Response(401, json={"error": "invalid_client"}))
    with pytest.raises(AuthenticationError):
        client.search(keywords="x", category_id=None, limit=1)


def test_amazon_retries_429_then_succeeds():
    state = {"n": 0}

    def handler(req):
        if req.url.host == "api.amazon.com":
            return token_ok(req)
        state["n"] += 1
        if state["n"] == 1:
            return httpx.Response(429, headers={"Retry-After": "1"})
        return httpx.Response(200, json={"searchResult": {"items": []}})

    client, _ = amazon_client(handler)
    assert client.search(keywords="x", category_id=None, limit=1) == []
    assert state["n"] == 2


def test_amazon_gives_up_after_retries_on_5xx():
    def handler(req):
        if req.url.host == "api.amazon.com":
            return token_ok(req)
        return httpx.Response(503)

    client, calls = amazon_client(handler)
    with pytest.raises(ProviderUnavailableError):
        client.get_items(["B0TESTE001"])
    assert sum(1 for c in calls if c.url.host == "creatorsapi.amazon") == 3  # 1 + 2 retries


def test_amazon_requires_partner_tag_and_keywords():
    creds = amazon.AmazonCredentials(credential_id="cred-id", credential_secret="cred-secret")
    with pytest.raises(NotConfiguredError):
        amazon.AmazonClient(account_key="a", credentials=creds, partner_tag=None)
    client, _ = amazon_client(token_ok)
    with pytest.raises(MarketplaceError):
        client.search(keywords=None, category_id="123", limit=1)


def test_amazon_secret_not_in_repr():
    creds = amazon.AmazonCredentials(credential_id="cred-id", credential_secret="super-secreto")
    assert "super-secreto" not in repr(creds)


# ---------------------------------------------------------------- Mercado Livre


def ml_item(item_id="MLB1234567890", price=150.0, original=200.0, status="active", qty=5):
    return {"id": item_id, "title": "Air Fryer 4L", "price": price, "original_price": original,
            "currency_id": "BRL", "available_quantity": qty, "status": status,
            "permalink": "http://produto.mercadolivre.com.br/MLB-1234567890-air-fryer",
            "thumbnail": "http://http2.mlstatic.com/x.jpg", "category_id": "MLB1234",
            "pictures": [{"secure_url": "https://http2.mlstatic.com/big.jpg"}]}


@pytest.fixture
def ml_platform(monkeypatch):
    from app.core.config import get_settings

    monkeypatch.setenv("MERCADOLIVRE_CLIENT_ID", "app-id")
    monkeypatch.setenv("MERCADOLIVRE_CLIENT_SECRET", "app-secret")
    monkeypatch.setenv("MERCADOLIVRE_REDIRECT_URI", "https://exemplo.com/cb")
    get_settings.cache_clear()
    yield
    get_settings.cache_clear()


def ml_tokens(expired=False):
    delta = timedelta(hours=-1) if expired else timedelta(hours=5)
    return mercadolivre.MercadoLivreTokens(access_token="acc-old", refresh_token="ref-old",
                                           expires_at=datetime.now(UTC) + delta, user_id="42")


def test_ml_parse_item_availability_and_prices():
    i = mercadolivre.parse_item(ml_item())
    assert (i.price, i.list_price, i.availability) == (Decimal("150.00"), Decimal("200.00"),
                                                       "in_stock")
    assert i.product_url.startswith("https://")
    assert i.image_url == "https://http2.mlstatic.com/big.jpg"
    assert mercadolivre.parse_item(ml_item(status="paused")).availability == "out_of_stock"
    assert mercadolivre.parse_item(ml_item(qty=0)).availability == "out_of_stock"
    assert mercadolivre.parse_item(ml_item(original=100)).list_price is None


def test_ml_authorization_url_requires_platform_app(monkeypatch):
    from app.core.config import get_settings

    for k in ("MERCADOLIVRE_CLIENT_ID", "MERCADOLIVRE_CLIENT_SECRET", "MERCADOLIVRE_REDIRECT_URI"):
        monkeypatch.delenv(k, raising=False)
    get_settings.cache_clear()
    with pytest.raises(NotConfiguredError):
        mercadolivre.authorization_url("s")
    get_settings.cache_clear()


def test_ml_authorization_url(ml_platform):
    url = mercadolivre.authorization_url("estado123")
    assert url.startswith("https://auth.mercadolivre.com.br/authorization?")
    assert "client_id=app-id" in url and "state=estado123" in url
    assert "redirect_uri=https%3A%2F%2Fexemplo.com%2Fcb" in url


def test_ml_search_and_multiget(ml_platform):
    def handler(req):
        assert req.headers["Authorization"] == "Bearer acc-old"
        if req.url.path == "/sites/MLB/search":
            assert req.url.params["q"] == "air fryer"
            return httpx.Response(200, json={"results": [ml_item(), {"id": None}]})
        if req.url.path == "/items":
            ids = req.url.params["ids"].split(",")
            return httpx.Response(200, json=[{"code": 200, "body": ml_item(item_id=ids[0])},
                                             {"code": 404, "body": {"error": "not_found"}}])
        raise AssertionError(req.url)

    http, _ = http_with(handler)
    client = mercadolivre.MercadoLivreClient(account_key="a", tokens=ml_tokens(),
                                             on_tokens_refreshed=lambda t: None, http=http)
    assert len(client.search(keywords="air fryer", category_id=None, limit=10)) == 1
    assert [i.external_id for i in client.get_items(["MLB1", "MLB2"])] == ["MLB1"]


def test_ml_search_403_is_explicit_access_denied(ml_platform):
    http, _ = http_with(lambda req: httpx.Response(403, json={"message": "forbidden"}))
    client = mercadolivre.MercadoLivreClient(account_key="a", tokens=ml_tokens(),
                                             on_tokens_refreshed=lambda t: None, http=http)
    with pytest.raises(AccessDeniedError) as exc:
        client.search(keywords="x", category_id=None, limit=1)
    assert "consulta por ID" in str(exc.value)


def test_ml_refreshes_expired_token_and_persists_new_refresh_token(ml_platform):
    saved = []

    def handler(req):
        if req.url.path == "/oauth/token":
            form = dict(x.split("=") for x in req.content.decode().split("&"))
            assert form["grant_type"] == "refresh_token" and form["refresh_token"] == "ref-old"
            return httpx.Response(200, json={"access_token": "acc-new",
                                             "refresh_token": "ref-new", "expires_in": 21600,
                                             "user_id": 42})
        assert req.headers["Authorization"] == "Bearer acc-new"
        return httpx.Response(200, json={"id": 42})

    http, _ = http_with(handler)
    client = mercadolivre.MercadoLivreClient(account_key="a", tokens=ml_tokens(expired=True),
                                             on_tokens_refreshed=saved.append, http=http)
    client.check()
    assert saved and saved[0].refresh_token.get_secret_value() == "ref-new"


def test_ml_invalid_grant_on_refresh_is_authentication_error(ml_platform):
    http, _ = http_with(lambda req: httpx.Response(400, json={"error": "invalid_grant"}))
    client = mercadolivre.MercadoLivreClient(account_key="a", tokens=ml_tokens(expired=True),
                                             on_tokens_refreshed=lambda t: None, http=http)
    with pytest.raises(AuthenticationError):
        client.check()
