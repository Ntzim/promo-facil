"""Leitura de dados públicos da página do produto (sem API).

⚠️ Raspagem de página: pode violar os termos das lojas. Em especial, o Acordo Operacional do
Amazon Associados exige que preços exibidos venham da API oficial. Recurso opcional, usado por
decisão do operador; o preço fica marcado com origem "page" para nunca ser confundido com
preço de API.

Salvaguardas:
- Só domínios oficiais (allowlist) e só https; redirecionamentos seguidos apenas dentro da
  allowlist (evita SSRF e redirecionamento malicioso).
- Resposta limitada a 3 MB, timeout curto e ritmo mínimo por loja (Redis).
- Página de bloqueio/captcha vira erro explícito, nunca dado inventado.
- Sem estoque declarado na página, a disponibilidade fica "unknown" (o envio continua barrado).

Extração inspirada no scraper-og do pega-oferta (MIT): JSON-LD Product, metatags OpenGraph e
de preço, com parse de preço no formato brasileiro.
"""

import json
import re
from decimal import Decimal, InvalidOperation
from html import unescape
from urllib.parse import urljoin, urlsplit

import httpx

from app.integrations.http import RatePolicy, _throttle
from app.integrations.marketplaces.base import (
    AccessDeniedError,
    InvalidResponseError,
    MarketplaceError,
    NormalizedItem,
    ProviderUnavailableError,
)
from app.integrations.marketplaces.registry import ProductRefError, parse_product_ref

MAX_BYTES = 3 * 1024 * 1024
MAX_REDIRECTS = 3
HOSTS = {
    "amazon": re.compile(r"^(www\.)?amazon\.com\.br$"),
    "mercadolivre": re.compile(r"^([a-z0-9-]+\.)?mercadolivre\.com\.br$"),
}
HEADERS = {
    "User-Agent": ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
                   "(KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36"),
    "Accept": "text/html,application/xhtml+xml",
    "Accept-Language": "pt-BR,pt;q=0.9",
}
POLICY = RatePolicy(min_interval_seconds=3.0, daily_quota=2000)
_BLOCK_MARKERS = ("captcha", "robot check", "api-services-support@amazon.com",
                  "account-verification", "/gz/account-verification")


def detect_marketplace(url: str) -> str:
    u = urlsplit(url)
    if u.scheme != "https" or u.username or u.password or u.port not in (None, 443):
        raise ProductRefError("O link precisa ser https, sem usuário/senha nem porta")
    host = (u.hostname or "").lower()
    for mk, rx in HOSTS.items():
        if rx.match(host):
            return mk
    raise ProductRefError("Só links de amazon.com.br ou mercadolivre.com.br")


def parse_price(raw: str | float | int | None) -> Decimal | None:
    """Aceita 1.299,90 / 1299.90 / 1299 / R$ 49,90."""
    if raw is None:
        return None
    s = re.sub(r"[^\d.,]", "", str(raw))
    if not s:
        return None
    if re.search(r",\d{1,2}$", s):
        s = s.replace(".", "").replace(",", ".")
    elif s.count(".") > 1 or re.search(r"\.\d{3}$", s) and "," not in s and len(s) > 4:
        s = s.replace(".", "")
    s = s.replace(",", "")
    try:
        d = Decimal(s).quantize(Decimal("0.01"))
    except InvalidOperation:
        return None
    return d if d > 0 else None


def _meta(html: str, *names: str) -> str | None:
    for name in names:
        for pattern in (
            rf'<meta[^>]+(?:property|name|itemprop)=["\']{re.escape(name)}["\'][^>]*content=["\']([^"\']+)["\']',
            rf'<meta[^>]+content=["\']([^"\']+)["\'][^>]*(?:property|name|itemprop)=["\']{re.escape(name)}["\']',
        ):
            m = re.search(pattern, html, re.I)
            if m:
                return unescape(m.group(1)).strip()
    return None


def _json_ld_products(html: str) -> list[dict]:
    out: list[dict] = []
    for block in re.findall(r'<script[^>]+application/ld\+json[^>]*>(.*?)</script>', html,
                            re.I | re.S):
        try:
            data = json.loads(block.strip())
        except ValueError:
            continue
        stack = data if isinstance(data, list) else [data]
        while stack:
            node = stack.pop()
            if isinstance(node, dict):
                if "@graph" in node and isinstance(node["@graph"], list):
                    stack.extend(node["@graph"])
                t = node.get("@type")
                if t == "Product" or (isinstance(t, list) and "Product" in t):
                    out.append(node)
            elif isinstance(node, list):
                stack.extend(node)
    return out


def extract(html: str, marketplace: str, external_id: str, url: str) -> NormalizedItem:
    lower = html[:20000].lower()
    if any(m in lower for m in _BLOCK_MARKERS):
        raise AccessDeniedError("A loja bloqueou a leitura automática desta página (captcha)",
                                detail="page_blocked")
    title = price = image = None
    currency = "BRL"
    availability = "unknown"
    for product in _json_ld_products(html):
        title = title or product.get("name")
        img = product.get("image")
        image = image or (img[0] if isinstance(img, list) and img else img if isinstance(img, str) else None)
        offers = product.get("offers")
        for offer in (offers if isinstance(offers, list) else [offers]):
            if not isinstance(offer, dict):
                continue
            price = price or parse_price(offer.get("price") or offer.get("lowPrice"))
            currency = offer.get("priceCurrency") or currency
            avail = str(offer.get("availability") or "")
            if "InStock" in avail:
                availability = "in_stock"
            elif "OutOfStock" in avail or "SoldOut" in avail:
                availability = "out_of_stock"
    title = title or _meta(html, "og:title", "twitter:title")
    image = image or _meta(html, "og:image")
    price = price or parse_price(_meta(html, "product:price:amount", "price", "og:price:amount"))
    if not title:
        raise InvalidResponseError("Não encontrei o título do produto na página")
    if availability == "in_stock" and price is None:
        availability = "unknown"
    return NormalizedItem(
        external_id=external_id, title=unescape(str(title)).strip()[:300],
        product_url=url, image_url=image if isinstance(image, str) and image.startswith("https://") else None,
        price=price, currency=str(currency)[:3].upper() or "BRL", list_price=None,
        availability=availability,  # type: ignore[arg-type]
    )


def read_product_page(url: str, client: httpx.Client | None = None,
                      throttle: bool = True) -> tuple[str, NormalizedItem]:
    """Devolve (marketplace, item). Lança ProductRefError ou MarketplaceError."""
    marketplace = detect_marketplace(url)
    external_id = parse_product_ref(marketplace, url)
    own = client is None
    client = client or httpx.Client(timeout=10.0, headers=HEADERS, follow_redirects=False)
    try:
        current = url
        for _ in range(MAX_REDIRECTS + 1):
            if throttle:
                _throttle(f"page:{marketplace}", POLICY)
            try:
                with client.stream("GET", current) as resp:
                    if resp.is_redirect:
                        nxt = urljoin(current, resp.headers.get("location", ""))
                        detect_marketplace(nxt)  # redirecionamento fora da allowlist: recusa
                        current = nxt
                        continue
                    if resp.status_code in (403, 429, 503):
                        raise AccessDeniedError("A loja recusou a leitura da página",
                                                detail=f"page HTTP {resp.status_code}")
                    if resp.status_code >= 400:
                        raise MarketplaceError("Página do produto indisponível",
                                               detail=f"page HTTP {resp.status_code}")
                    body = bytearray()
                    for chunk in resp.iter_bytes():
                        body.extend(chunk)
                        if len(body) > MAX_BYTES:
                            raise InvalidResponseError("Página grande demais")
                    html = body.decode(resp.encoding or "utf-8", errors="replace")
                    return marketplace, extract(html, marketplace, external_id, current)
            except httpx.HTTPError as exc:
                raise ProviderUnavailableError("Falha de rede ao ler a página",
                                               detail=type(exc).__name__) from exc
        raise MarketplaceError("Redirecionamentos demais", detail="page redirects")
    finally:
        if own:
            client.close()
