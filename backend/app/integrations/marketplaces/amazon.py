"""Amazon Creators API (sucessora da PA-API 5).

Implementado a partir da documentação oficial (affiliate-program.amazon.com/creatorsapi,
lida em 2026-11-30):
- OAuth 2.0 client_credentials, scope ``creatorsapi::default``. Token de 1h.
  Endpoint por versão da credencial: 3.1 = NA (inclui BR), 3.2 = EU, 3.3 = FE.
- ``POST https://creatorsapi.amazon/catalog/v1/{getItems|searchItems}``, cabeçalhos
  ``Authorization: Bearer``, ``x-marketplace``. Máx. 10 itens por chamada.
- Limite inicial: 1 TPS e 8.640 chamadas/dia (escala com receita; 429 ao exceder).
- Acesso exige conta de Associados com vendas qualificadas recentes; sem vendas por
  30 dias o acesso é suspenso.
- A API **não** devolve avaliações de clientes: rating fica sempre None.

NÃO VALIDADO contra a API real (sem credenciais). Pontos a confirmar no 1º uso:
o valor de ``marketplace`` para o Brasil ("www.amazon.com.br", por analogia ao exemplo
"www.amazon.co.uk") e o nome do contêiner de resultado do getItems.
"""

import threading
import time
from decimal import Decimal, InvalidOperation
from typing import Any, Literal

from pydantic import BaseModel, Field, SecretStr

from app.integrations.http import IntegrationHttp, RatePolicy
from app.integrations.marketplaces.base import (
    AuthenticationError,
    Capabilities,
    InvalidResponseError,
    MarketplaceError,
    MarketplaceInfo,
    NormalizedItem,
    NotConfiguredError,
)

API_BASE = "https://creatorsapi.amazon/catalog/v1"
TOKEN_ENDPOINTS = {
    "3.1": "https://api.amazon.com/auth/o2/token",
    "3.2": "https://api.amazon.co.uk/auth/o2/token",
    "3.3": "https://api.amazon.co.jp/auth/o2/token",
}
RESOURCES = [
    "itemInfo.title",
    "images.primary.large",
    "offersV2.listings.price",
    "offersV2.listings.availability",
]
MAX_PER_CALL = 10
# Limite inicial documentado: 1 TPS / 8.640 TPD.
DEFAULT_POLICY = RatePolicy(min_interval_seconds=1.0, daily_quota=8640)

INFO = MarketplaceInfo(
    code="amazon",
    name="Amazon",
    capabilities=Capabilities(
        keyword_search=True,
        category_search=True,  # via browseNodeId
        item_lookup=True,
        max_items_per_lookup=MAX_PER_CALL,
        max_results_per_search=50,
        ratings=False,
        list_price=True,  # savingBasis, quando a Amazon informa
        affiliate_links="api",  # detailPageURL já vem com a partner tag
    ),
    auth="client_credentials",
    verified_live=False,
    notes=[
        "Requer acesso aprovado à Creators API (Associados com vendas qualificadas recentes).",
        "A API não fornece avaliações de clientes.",
        "Implementado pela documentação oficial; ainda não validado com credenciais reais.",
    ],
)


class AmazonCredentials(BaseModel):
    credential_id: str = Field(min_length=4, max_length=200)
    credential_secret: SecretStr = Field(min_length=4)
    version: Literal["3.1", "3.2", "3.3"] = "3.1"
    marketplace: str = Field(default="www.amazon.com.br", pattern=r"^www\.amazon\.[a-z.]+$")


# Cache de tokens em memória por conta (1h de validade; renovado 5 min antes).
_token_cache: dict[str, tuple[str, float]] = {}
_token_lock = threading.Lock()


def _money(node: Any) -> Decimal | None:
    try:
        amount = node["money"]["amount"]
    except (KeyError, TypeError):
        return None
    try:
        value = Decimal(str(amount)).quantize(Decimal("0.01"))
    except (InvalidOperation, ValueError):
        return None
    return value if value > 0 else None


def _currency(listing: dict) -> str | None:
    try:
        return listing["price"]["money"]["currency"]
    except (KeyError, TypeError):
        return None


_AVAILABILITY = {"IN_STOCK": "in_stock", "OUT_OF_STOCK": "out_of_stock"}


def parse_item(raw: dict) -> NormalizedItem | None:
    asin = raw.get("asin")
    title = ((raw.get("itemInfo") or {}).get("title") or {}).get("displayValue")
    if not asin or not title:
        return None
    listings = (raw.get("offersV2") or {}).get("listings") or []
    listing = listings[0] if listings else {}
    price_node = listing.get("price") or {}
    price = _money(price_node)
    list_price = _money(price_node.get("savingBasis")) if price_node else None
    if list_price is not None and price is not None and list_price <= price:
        list_price = None  # referência que não é maior que o preço não indica desconto
    availability = _AVAILABILITY.get(((listing.get("availability") or {}).get("type") or ""),
                                     "unknown")
    if price is None and availability == "in_stock":
        availability = "unknown"
    image = (((raw.get("images") or {}).get("primary") or {}).get("large") or {}).get("url")
    return NormalizedItem(
        external_id=asin,
        title=title.strip(),
        product_url=raw.get("detailPageURL"),
        image_url=image,
        price=price,
        currency=_currency(listing) or "BRL",
        list_price=list_price,
        availability=availability,  # type: ignore[arg-type]
        rating=None,
        rating_count=None,
    )


def _items(container: Any) -> list[dict]:
    if isinstance(container, dict):
        items = container.get("items")
        if isinstance(items, list):
            return items
    return []


class AmazonClient:
    info = INFO

    def __init__(self, *, account_key: str, credentials: AmazonCredentials,
                 partner_tag: str | None, http: IntegrationHttp | None = None):
        if not partner_tag:
            raise NotConfiguredError("Informe a partner tag (ID de rastreamento) da conta Amazon")
        self.account_key = account_key
        self.creds = credentials
        self.partner_tag = partner_tag
        self.http = http or IntegrationHttp(provider="amazon", throttle_key=f"amazon:{account_key}",
                                            policy=DEFAULT_POLICY)

    # ---------------------------------------------------------------- auth

    def _token(self) -> str:
        with _token_lock:
            cached = _token_cache.get(self.account_key)
            if cached and cached[1] - 300 > time.monotonic():
                return cached[0]
        try:
            data = self.http.json(
                "POST",
                TOKEN_ENDPOINTS[self.creds.version],
                json={
                    "grant_type": "client_credentials",
                    "client_id": self.creds.credential_id,
                    "client_secret": self.creds.credential_secret.get_secret_value(),
                    "scope": "creatorsapi::default",
                },
            )
        except MarketplaceError as exc:
            if exc.code in ("access_denied", "provider_error"):
                # 400/403 no endpoint de token = credencial inválida.
                raise AuthenticationError("Credenciais da Creators API recusadas",
                                          detail=exc.detail) from exc
            raise
        token = data.get("access_token") if isinstance(data, dict) else None
        if not token:
            raise InvalidResponseError("Resposta de token sem access_token")
        expires = float(data.get("expires_in", 3600))
        with _token_lock:
            _token_cache[self.account_key] = (token, time.monotonic() + expires)
        return token

    def _call(self, operation: str, body: dict) -> dict:
        payload = {**body, "partnerTag": self.partner_tag, "marketplace": self.creds.marketplace,
                   "resources": RESOURCES}
        data = self.http.json(
            "POST",
            f"{API_BASE}/{operation}",
            json=payload,
            headers={
                "Authorization": f"Bearer {self._token()}",
                "x-marketplace": self.creds.marketplace,
            },
        )
        if not isinstance(data, dict):
            raise InvalidResponseError("Resposta inesperada da Creators API")
        return data

    # ---------------------------------------------------------------- operações

    def check(self) -> None:
        self._call("searchItems", {"keywords": "livro", "itemCount": 1})

    def search(self, *, keywords: str | None, category_id: str | None,
               limit: int) -> list[NormalizedItem]:
        if not keywords:
            # A documentação exige keywords/actor/artist/author/brand/title na busca.
            raise MarketplaceError("A Amazon exige palavras-chave na busca",
                                   detail="searchItems sem keywords")
        results: list[NormalizedItem] = []
        page = 1
        while len(results) < limit and page <= 5:
            body: dict[str, Any] = {"keywords": keywords, "searchIndex": "All",
                                    "itemCount": MAX_PER_CALL, "itemPage": page}
            if category_id:
                body["browseNodeId"] = category_id
            raw_items = _items(self._call("searchItems", body).get("searchResult"))
            if not raw_items:
                break
            results.extend(i for i in map(parse_item, raw_items) if i is not None)
            if len(raw_items) < MAX_PER_CALL:
                break
            page += 1
        return results[:limit]

    def get_items(self, external_ids: list[str]) -> list[NormalizedItem]:
        out: list[NormalizedItem] = []
        for i in range(0, len(external_ids), MAX_PER_CALL):
            chunk = external_ids[i : i + MAX_PER_CALL]
            data = self._call("getItems", {"itemIds": chunk, "itemIdType": "ASIN"})
            out.extend(p for p in map(parse_item, _items(data.get("itemsResult"))) if p)
        return out


def reset_token_cache() -> None:
    with _token_lock:
        _token_cache.clear()
