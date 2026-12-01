from datetime import UTC, datetime, time
from decimal import Decimal

import pytest

from app.services import affiliate_links as al
from app.services import messages as msg
from app.services.dispatch import in_window

# ---------------------------------------------------------------- tags e links


@pytest.mark.parametrize("raw", [
    "meuusuario:12345678",
    "matt:meuusuario:12345678",
    "https://www.mercadolivre.com.br/p/MLB1?matt_word=meuusuario&matt_tool=12345678&forceInApp=1",
    "matt_word=meuusuario&matt_tool=12345678",
])
def test_ml_tag_formats(raw):
    assert str(al.parse_ml_tag(raw)) == "meuusuario:12345678"


def test_ml_tag_rejects_showcase_link_with_helpful_message():
    with pytest.raises(al.AffiliateTagError, match="vitrine"):
        al.parse_ml_tag("https://www.mercadolivre.com.br/social/meuperfil")


@pytest.mark.parametrize("raw", ["12345678", "meuusuario", "https:12345", "a:b", ""])
def test_ml_tag_rejects_incomplete(raw):
    with pytest.raises(al.AffiliateTagError):
        al.parse_ml_tag(raw)


def test_build_amazon_link_and_validate():
    link = al.build_link(marketplace="amazon", external_id="B0ABCDEF12", product_url=None,
                         tag="minhaloja-20")
    assert link == "https://www.amazon.com.br/dp/B0ABCDEF12?tag=minhaloja-20"
    assert al.has_own_tag("amazon", link, "minhaloja-20")
    assert not al.has_own_tag("amazon", link, "outra-20")


def test_build_ml_link_drops_third_party_params():
    link = al.build_link(
        marketplace="mercadolivre", external_id="MLB123",
        product_url="https://produto.mercadolivre.com.br/MLB-123-x?matt_tool=999&utm_source=y",
        tag="eu:12345")
    assert link == "https://produto.mercadolivre.com.br/MLB-123-x?matt_word=eu&matt_tool=12345"
    assert al.has_own_tag("mercadolivre", link, "eu:12345")


def test_build_link_refuses_without_tag_or_unofficial_url():
    with pytest.raises(al.AffiliateTagError):
        al.build_link(marketplace="amazon", external_id="B0ABCDEF12", product_url=None, tag=None)
    with pytest.raises(al.AffiliateTagError):
        al.build_link(marketplace="mercadolivre", external_id="MLB1",
                      product_url="https://mercadolivre.com.br.evil.io/MLB-1", tag="eu:12345")
    assert not al.has_own_tag("amazon", "http://www.amazon.com.br/dp/X?tag=t-20", "t-20")


# ---------------------------------------------------------------- mensagens


def facts(**kw):
    base = dict(title="Fone Bluetooth X", marketplace="amazon", price=Decimal("199.90"),
                currency="BRL", link="https://www.amazon.com.br/dp/B0ABCDEF12?tag=minha_loja-20",
                checked_at=datetime(2026, 11, 30, 15, 0, tzinfo=UTC))
    base.update(kw)
    return msg.OfferFacts(**base)


def test_render_without_discount_drops_discount_lines():
    text = msg.render(msg.DEFAULT_TEMPLATE, facts())
    assert "R$ 199,90" in text
    assert "De " not in text and "OFF" not in text and "Menor preço" not in text
    assert "30/11 12:00" in text  # fuso de São Paulo
    assert "{" not in text


def test_render_with_validated_discount():
    text = msg.render(msg.DEFAULT_TEMPLATE, facts(reference_price=Decimal("249.90"),
                                                  discount_pct=Decimal("20.01"),
                                                  lowest_price_30d=Decimal("189.90")))
    assert "De ~R$ 249,90~ (20% OFF)" in text
    assert "Menor preço em 30 dias: R$ 189,90" in text


def test_money_format_thousands():
    assert msg.money(Decimal("1299.9")) == "R$ 1.299,90"


def test_unknown_variables_detected():
    assert msg.unknown_variables("{titulo} {cupom} {link} {x}") == ["cupom", "x"]


def test_telegram_html_escapes_and_keeps_urls_intact():
    text = "🔥 *A <b> & B*\n_nota_\nhttps://x.mercadolivre.com.br/a_b?matt_word=eu_1&matt_tool=2"
    out = msg.to_telegram_html(text)
    assert "<b>A &lt;b&gt; &amp; B</b>" in out
    assert "<i>nota</i>" in out
    assert "https://x.mercadolivre.com.br/a_b?matt_word=eu_1&amp;matt_tool=2" in out
    assert "<i>b?matt" not in out


# ---------------------------------------------------------------- janela


@pytest.mark.parametrize("now,start,end,expected", [
    (time(10), time(8), time(22), True),
    (time(23), time(8), time(22), False),
    (time(23), time(18), time(2), True),   # vira a meia-noite
    (time(1), time(18), time(2), True),
    (time(3), time(18), time(2), False),
    (time(3), time(0), time(0), True),     # janela igual = sempre
])
def test_window(now, start, end, expected):
    assert in_window(datetime(2026, 1, 1, now.hour, tzinfo=UTC), start, end) is expected
