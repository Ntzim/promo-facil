import pytest

from app.integrations.marketplaces.registry import ProductRefError, parse_product_ref


@pytest.mark.parametrize(
    "value,expected",
    [
        ("B0ABCDEF12", "B0ABCDEF12"),
        ("https://www.amazon.com.br/Fone-X/dp/B0ABCDEF12/ref=sr_1_1?k=fone", "B0ABCDEF12"),
        ("https://amazon.com.br/dp/B0ABCDEF12", "B0ABCDEF12"),
        ("https://www.amazon.com.br/gp/product/B0ABCDEF12?tag=x", "B0ABCDEF12"),
    ],
)
def test_amazon_refs(value, expected):
    assert parse_product_ref("amazon", value) == expected


@pytest.mark.parametrize(
    "value,expected",
    [
        ("MLB1234567890", "MLB1234567890"),
        ("mlb-1234567890", "MLB1234567890"),
        ("https://produto.mercadolivre.com.br/MLB-1234567890-air-fryer-_JM", "MLB1234567890"),
        ("https://www.mercadolivre.com.br/air-fryer/p/MLB98765432", "MLB98765432"),
    ],
)
def test_mercadolivre_refs(value, expected):
    assert parse_product_ref("mercadolivre", value) == expected


@pytest.mark.parametrize(
    "marketplace,value",
    [
        ("amazon", "http://www.amazon.com.br/dp/B0ABCDEF12"),  # sem https
        ("amazon", "https://www.amazon.com.br.evil.com/dp/B0ABCDEF12"),  # host falso
        ("amazon", "https://amzn.to/3abcdef"),  # encurtador não é seguido
        ("amazon", "https://user:pw@www.amazon.com.br/dp/B0ABCDEF12"),
        ("amazon", "https://www.amazon.com.br:8443/dp/B0ABCDEF12"),
        ("amazon", "https://www.amazon.com.br/s?k=fone"),  # sem ASIN
        ("mercadolivre", "https://mercadolivre.com.br.evil.com/MLB-1234567890"),
        ("mercadolivre", "https://www.mercadolibre.com.ar/MLA-1234567890"),
        ("mercadolivre", "javascript:alert(1)"),
        ("shopee", "https://shopee.com.br/x"),
    ],
)
def test_rejects_unsafe_or_foreign_refs(marketplace, value):
    with pytest.raises(ProductRefError):
        parse_product_ref(marketplace, value)
