"""Leitor de página e cliente do Telegram com HTTP simulado.

As páginas abaixo são HTML SINTÉTICO mínimo, para testar a extração. Páginas reais mudam e
podem bloquear leitura automática; isso só se confirma rodando contra a loja.
"""

import json
from decimal import Decimal

import httpx
import pytest

from app.integrations import page_reader as pr
from app.integrations.channels.base import ChannelError, safe_image_url
from app.integrations.channels.telegram import TelegramClient
from app.integrations.marketplaces.base import AccessDeniedError, InvalidResponseError
from app.integrations.marketplaces.registry import ProductRefError

URL = "https://produto.mercadolivre.com.br/MLB-1234567890-air-fryer-_JM"


def page(product: dict | None = None, extra_head: str = "") -> str:
    ld = f'<script type="application/ld+json">{json.dumps(product)}</script>' if product else ""
    return f"<html><head>{extra_head}{ld}</head><body>ok</body></html>"


@pytest.mark.parametrize("raw,expected", [
    ("1.299,90", "1299.90"), ("R$ 49,90", "49.90"), ("1299.90", "1299.90"), ("1299", "1299.00"),
    ("1.299", "1299.00"), ("", None), ("0", None),
])
def test_parse_price(raw, expected):
    assert pr.parse_price(raw) == (Decimal(expected) if expected else None)


def test_extract_from_json_ld():
    html = page({"@type": "Product", "name": "Air Fryer 4L", "image": ["https://http2.mlstatic.com/a.jpg"],
                 "offers": {"price": "299.90", "priceCurrency": "BRL",
                            "availability": "https://schema.org/InStock"}})
    item = pr.extract(html, "mercadolivre", "MLB1234567890", URL)
    assert (item.title, item.price, item.availability) == ("Air Fryer 4L", Decimal("299.90"),
                                                           "in_stock")
    assert item.list_price is None  # página não é fonte de "preço de", nunca inventado


def test_extract_falls_back_to_meta_and_unknown_availability():
    head = ('<meta property="og:title" content="Fone &amp; Cia">'
            '<meta property="product:price:amount" content="89,90">')
    item = pr.extract(page(extra_head=head), "mercadolivre", "MLB1", URL)
    assert item.title == "Fone & Cia" and item.price == Decimal("89.90")
    assert item.availability == "unknown"


def test_extract_detects_block_page_and_missing_title():
    with pytest.raises(AccessDeniedError):
        pr.extract("<html><title>Robot Check</title>captcha</html>", "amazon", "B0X", URL)
    with pytest.raises(InvalidResponseError):
        pr.extract("<html></html>", "mercadolivre", "MLB1", URL)


@pytest.mark.parametrize("url", [
    "http://produto.mercadolivre.com.br/MLB-123",
    "https://evil.com/MLB-1234567890",
    "https://amazon.com.br.evil.io/dp/B0ABCDEF12",
    "https://user:pw@www.amazon.com.br/dp/B0ABCDEF12",
])
def test_detect_marketplace_rejects(url):
    with pytest.raises(ProductRefError):
        pr.detect_marketplace(url)


def test_read_page_refuses_redirect_outside_allowlist():
    def handler(req):
        return httpx.Response(302, headers={"location": "https://169.254.169.254/latest"})

    client = httpx.Client(transport=httpx.MockTransport(handler), follow_redirects=False)
    with pytest.raises(ProductRefError):
        pr.read_product_page(URL, client=client, throttle=False)


def test_read_page_follows_allowed_redirect():
    html = page({"@type": "Product", "name": "X", "offers": {"price": "10,00",
                                                            "availability": "InStock"}})

    def handler(req):
        if req.url.path.startswith("/MLB-1234567890"):
            return httpx.Response(301, headers={"location": "https://www.mercadolivre.com.br/x/p/MLB1234567890"})
        return httpx.Response(200, text=html)

    client = httpx.Client(transport=httpx.MockTransport(handler), follow_redirects=False)
    mk, item = pr.read_product_page(URL, client=client, throttle=False)
    assert mk == "mercadolivre" and item.external_id == "MLB1234567890"
    assert item.price == Decimal("10.00")


# ---------------------------------------------------------------- Telegram


def tg(handler):
    return TelegramClient("123:abc", client=httpx.Client(transport=httpx.MockTransport(handler)))


def test_telegram_photo_with_short_caption():
    def handler(req):
        assert req.url.path.endswith("/sendPhoto")
        body = json.loads(req.content)
        assert body["parse_mode"] == "HTML" and body["photo"].startswith("https://m.media-amazon")
        return httpx.Response(200, json={"ok": True, "result": {"message_id": 7}})

    assert tg(handler).send("-100", "oi", "https://m.media-amazon.com/x.jpg").external_message_id == "7"


def test_telegram_long_caption_or_unsafe_image_sends_text():
    paths = []

    def handler(req):
        paths.append(req.url.path.rsplit("/", 1)[-1])
        return httpx.Response(200, json={"ok": True, "result": {"message_id": 1}})

    client = tg(handler)
    client.send("-100", "x" * 1100, "https://m.media-amazon.com/x.jpg")
    client.send("-100", "curto", "https://evil.com/x.jpg")
    assert paths == ["sendMessage", "sendMessage"]


def test_telegram_errors_are_classified():
    with pytest.raises(ChannelError) as e:
        tg(lambda r: httpx.Response(401, json={"ok": False, "description": "Unauthorized"})).get_me()
    assert e.value.code == "telegram_unauthorized"
    with pytest.raises(ChannelError) as e:
        tg(lambda r: httpx.Response(400, json={"ok": False, "description": "chat not found"})
           ).get_chat("x")
    assert e.value.code == "telegram_error" and "chat not found" in str(e.value)


def test_safe_image_url():
    assert safe_image_url("https://http2.mlstatic.com/a.jpg")
    assert safe_image_url("http://http2.mlstatic.com/a.jpg") is None
    assert safe_image_url("https://127.0.0.1/a.jpg") is None
    assert safe_image_url("https://mlstatic.com.evil.io/a.jpg") is None
