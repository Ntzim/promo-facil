"""Mercado Livre (APIs públicas oficiais, OAuth 2.0 authorization_code).

ATENÇÃO, NÃO VERIFICADO: o portal developers.mercadolivre.com.br recusou leitura
automatizada (HTTP 403) em 2026-11-30, então este adapter segue o contrato público
historicamente documentado:
- Autorização: https://auth.mercadolivre.com.br/authorization (response_type=code)
- Token: POST https://api.mercadolibre.com/oauth/token (authorization_code / refresh_token).
  O refresh token é de uso único: cada renovação devolve um novo, que precisa ser salvo.
- Busca: GET /sites/MLB/search?q=&category=&limit=&offset=
- Itens: GET /items?ids=ID1,ID2 (multiget, até 20), resposta [{code, body}]
- Conta: GET /users/me

Há relatos de que a busca pública (/sites/MLB/search) passou a responder 403 para
muitos apps. Nesse caso o adapter lança AccessDeniedError (conta fica "degraded") e a
captura por busca fica indisponível; a consulta por ID e a atualização de preços seguem.
Confirme no DevCenter os escopos do app antes de ativar.

Links de afiliado do ML são gerados no portal oficial do programa de afiliados
(sem API pública conhecida): importação manual na Sprint 3.
"""

from collections.abc import Callable
from datetime import UTC, datetime, timedelta
from decimal import Decimal, InvalidOperation
from typing import Any
from urllib.parse import urlencode

from pydantic import BaseModel, SecretStr

from app.core.config import get_settings
from app.integrations.http import IntegrationHttp, RatePolicy
from app.integrations.marketplaces.base import (
    AccessDeniedError,
    AuthenticationError,
    Capabilities,
    InvalidResponseError,
    MarketplaceError,
    MarketplaceInfo,
    NormalizedItem,
    NotConfiguredError,
)

AUTH_URL = "https://auth.mercadolivre.com.br/authorization"
TOKEN_URL = "https://api.mercadolibre.com/oauth/token"  # noqa: S105 — URL, não segredo
API = "https://api.mercadolibre.com"
SITE = "MLB"
MAX_IDS_PER_CALL = 20
MAX_SEARCH_PAGE = 50
ITEM_ATTRIBUTES = ("id,title,price,original_price,currency_id,available_quantity,status,"
                   "permalink,thumbnail,pictures,category_id")
# Limites oficiais não confirmados: política conservadora.
DEFAULT_POLICY = RatePolicy(min_interval_seconds=0.2)

INFO = MarketplaceInfo(
    code="mercadolivre",
    name="Mercado Livre",
    capabilities=Capabilities(
        keyword_search=True,
        category_search=True,
        item_lookup=True,
        max_items_per_lookup=MAX_IDS_PER_CALL,
        max_results_per_search=50,
        ratings=False,
        list_price=True,  # original_price, quando o anúncio tem preço promocional
        affiliate_links="manual",
    ),
    auth="oauth_authorization_code",
    verified_live=False,
    notes=[
        "Contrato não verificado: o portal de desenvolvedores bloqueou leitura automatizada.",
        "A busca pública pode estar restrita (HTTP 403) para o app; a consulta por ID segue.",
        "Links de afiliado são gerados no portal oficial do programa (importação manual).",
    ],
)


class MercadoLivreTokens(BaseModel):
    access_token: SecretStr
    refresh_token: SecretStr
    expires_at: datetime
    user_id: str


class PlatformApp(BaseModel):
    client_id: str
    client_secret: SecretStr
    redirect_uri: str


def platform_app() -> PlatformApp:
    s = get_settings()
    if not s.mercadolivre_configured:
        raise NotConfiguredError(
            "App do Mercado Livre da plataforma não configurado "
            "(MERCADOLIVRE_CLIENT_ID/SECRET/REDIRECT_URI)"
        )
    return PlatformApp(client_id=s.mercadolivre_client_id,  # type: ignore[arg-type]
                       client_secret=s.mercadolivre_client_secret,  # type: ignore[arg-type]
                       redirect_uri=s.mercadolivre_redirect_uri)  # type: ignore[arg-type]


def authorization_url(state: str) -> str:
    app = platform_app()
    return f"{AUTH_URL}?" + urlencode({
        "response_type": "code", "client_id": app.client_id,
        "redirect_uri": app.redirect_uri, "state": state,
    })


def _tokens_from(data: Any, fallback_user: str | None = None) -> MercadoLivreTokens:
    if not isinstance(data, dict) or not data.get("access_token") or not data.get("refresh_token"):
        raise InvalidResponseError("Resposta de token do Mercado Livre incompleta")
    return MercadoLivreTokens(
        access_token=data["access_token"],
        refresh_token=data["refresh_token"],
        expires_at=datetime.now(UTC) + timedelta(seconds=int(data.get("expires_in", 21600))),
        user_id=str(data.get("user_id") or fallback_user or ""),
    )


def _token_request(http: IntegrationHttp, form: dict) -> Any:
    try:
        return http.json("POST", TOKEN_URL, data=form,
                         headers={"Accept": "application/json"})
    except MarketplaceError as exc:
        if exc.code in ("provider_error", "access_denied"):
            # 400 invalid_grant: código/refresh inválido, expirado ou já usado.
            raise AuthenticationError("Autorização do Mercado Livre inválida ou expirada",
                                      detail=exc.detail) from exc
        raise


def exchange_code(code: str, http: IntegrationHttp | None = None) -> MercadoLivreTokens:
    app = platform_app()
    http = http or IntegrationHttp(provider="mercadolivre", throttle_key="mercadolivre:oauth",
                                   policy=None, max_retries=0)
    data = _token_request(http, {
        "grant_type": "authorization_code", "client_id": app.client_id,
        "client_secret": app.client_secret.get_secret_value(), "code": code,
        "redirect_uri": app.redirect_uri,
    })
    return _tokens_from(data)


def _decimal(value: Any) -> Decimal | None:
    if value is None:
        return None
    try:
        d = Decimal(str(value)).quantize(Decimal("0.01"))
    except (InvalidOperation, ValueError):
        return None
    return d if d > 0 else None


def _https(url: Any) -> str | None:
    if not isinstance(url, str) or not url:
        return None
    return "https://" + url[len("http://"):] if url.startswith("http://") else url


def parse_item(raw: dict) -> NormalizedItem | None:
    item_id, title = raw.get("id"), raw.get("title")
    if not item_id or not title:
        return None
    price = _decimal(raw.get("price"))
    original = _decimal(raw.get("original_price"))
    if original is not None and (price is None or original <= price):
        original = None
    status, qty = raw.get("status"), raw.get("available_quantity")
    if status in ("paused", "closed", "inactive") or qty == 0:
        availability = "out_of_stock"
    elif (status in (None, "active")) and isinstance(qty, int) and qty > 0 and price is not None:
        availability = "in_stock"
    else:
        availability = "unknown"
    pictures = raw.get("pictures") or []
    image = None
    if pictures and isinstance(pictures[0], dict):
        image = pictures[0].get("secure_url") or pictures[0].get("url")
    return NormalizedItem(
        external_id=str(item_id),
        title=str(title).strip(),
        product_url=_https(raw.get("permalink")),
        image_url=_https(image or raw.get("thumbnail")),
        price=price,
        currency=raw.get("currency_id") or "BRL",
        list_price=original,
        availability=availability,  # type: ignore[arg-type]
        category_id=raw.get("category_id"),
    )


class MercadoLivreClient:
    info = INFO

    def __init__(self, *, account_key: str, tokens: MercadoLivreTokens,
                 on_tokens_refreshed: Callable[[MercadoLivreTokens], None],
                 http: IntegrationHttp | None = None):
        self.tokens = tokens
        self._persist = on_tokens_refreshed
        self.http = http or IntegrationHttp(provider="mercadolivre",
                                            throttle_key=f"mercadolivre:{account_key}",
                                            policy=DEFAULT_POLICY)

    def _access_token(self) -> str:
        if self.tokens.expires_at - timedelta(minutes=5) <= datetime.now(UTC):
            app = platform_app()
            data = _token_request(self.http, {
                "grant_type": "refresh_token", "client_id": app.client_id,
                "client_secret": app.client_secret.get_secret_value(),
                "refresh_token": self.tokens.refresh_token.get_secret_value(),
            })
            self.tokens = _tokens_from(data, fallback_user=self.tokens.user_id)
            # Refresh token é de uso único: persistir imediatamente.
            self._persist(self.tokens)
        return self.tokens.access_token.get_secret_value()

    def _get(self, path: str, params: dict | None = None) -> Any:
        return self.http.json("GET", f"{API}{path}", params=params,
                              headers={"Authorization": f"Bearer {self._access_token()}"})

    def check(self) -> None:
        me = self._get("/users/me")
        if not isinstance(me, dict) or "id" not in me:
            raise InvalidResponseError("Resposta inesperada de /users/me")

    def search(self, *, keywords: str | None, category_id: str | None,
               limit: int) -> list[NormalizedItem]:
        params: dict[str, Any] = {"limit": min(limit, MAX_SEARCH_PAGE), "offset": 0}
        if keywords:
            params["q"] = keywords
        if category_id:
            params["category"] = category_id
        try:
            data = self._get(f"/sites/{SITE}/search", params)
        except AccessDeniedError as exc:
            raise AccessDeniedError(
                "A busca do Mercado Livre não está liberada para este app (HTTP 403). "
                "A consulta por ID continua disponível.", detail=exc.detail) from exc
        results = data.get("results") if isinstance(data, dict) else None
        if not isinstance(results, list):
            raise InvalidResponseError("Resposta de busca sem 'results'")
        return [i for i in map(parse_item, results) if i is not None][:limit]

    def get_items(self, external_ids: list[str]) -> list[NormalizedItem]:
        out: list[NormalizedItem] = []
        for i in range(0, len(external_ids), MAX_IDS_PER_CALL):
            chunk = external_ids[i : i + MAX_IDS_PER_CALL]
            data = self._get("/items", {"ids": ",".join(chunk), "attributes": ITEM_ATTRIBUTES})
            if not isinstance(data, list):
                raise InvalidResponseError("Resposta de multiget inesperada")
            for entry in data:
                if isinstance(entry, dict) and entry.get("code") == 200:
                    parsed = parse_item(entry.get("body") or {})
                    if parsed:
                        out.append(parsed)
        return out
