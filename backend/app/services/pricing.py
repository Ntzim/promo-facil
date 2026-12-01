"""Inteligência de preços: consistência, referência, desconto validado e atualidade.

Regras (o "porquê" de cada uma está no docs/PRODUCT_REQUIREMENTS.md, PRC-1..4):

1. **Consistência:** a 1ª leitura de um preço é ``unverified``. Uma leitura seguinte com
   variação menor que ``review_pct`` em relação à anterior o torna ``confirmed``. Variação
   igual ou maior vira ``needs_review`` até uma nova leitura confirmar o novo patamar.
2. **Referência de preço** (nunca inventada), em ordem de preferência:
   a) ``observed_median_30d``: mediana dos preços que NÓS observamos nos últimos 30 dias,
      exigindo ao menos 2 leituras anteriores separadas por 24h ou mais;
   b) ``api_list_price``: preço de lista/"de" informado pela API oficial do marketplace.
   Preferimos (a) porque preços de lista costumam ser inflados.
3. **Desconto validado:** só com preço ``confirmed``, item em estoque, referência maior que
   o preço atual e desconto de pelo menos 1%. Caso contrário, ``discount_pct`` = None.
4. **Atualidade:** preço verificado há mais de ``max_age`` não pode ser divulgado.
"""

from dataclasses import dataclass
from datetime import datetime, timedelta
from decimal import ROUND_HALF_UP, Decimal
from statistics import median

WINDOW = timedelta(days=30)
MIN_SPAN = timedelta(hours=24)
MIN_DISCOUNT = Decimal("1")
CONFIRM_TOLERANCE_PCT = Decimal("1")


@dataclass(frozen=True)
class Observation:
    price: Decimal | None
    availability: str
    observed_at: datetime


@dataclass(frozen=True)
class Assessment:
    price_status: str
    reference_price: Decimal | None
    reference_source: str | None
    discount_pct: Decimal | None
    lowest_price_30d: Decimal | None
    change_pct: Decimal | None  # variação vs. última leitura com preço (com sinal)


def _pct(a: Decimal, b: Decimal) -> Decimal:
    """Variação percentual de b para a, 2 casas."""
    return ((a - b) / b * 100).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)


def assess(
    *,
    price: Decimal | None,
    list_price: Decimal | None,
    availability: str,
    now: datetime,
    previous: list[Observation],
    review_pct: int,
) -> Assessment:
    """``previous``: leituras anteriores (qualquer ordem), SEM a leitura atual."""
    recent = [o for o in previous if o.price is not None and now - o.observed_at <= WINDOW]
    recent.sort(key=lambda o: o.observed_at, reverse=True)
    last = recent[0] if recent else None

    change: Decimal | None = None
    if price is None or last is None or last.price is None:
        status = "unverified"
    else:
        change = _pct(price, last.price)
        status = "needs_review" if abs(change) >= review_pct else "confirmed"

    lowest = min([o.price for o in recent if o.price] + ([price] if price else []), default=None)

    reference: Decimal | None = None
    source: str | None = None
    if len(recent) >= 2 and recent[0].observed_at - recent[-1].observed_at >= MIN_SPAN:
        reference = Decimal(median([o.price for o in recent if o.price])).quantize(
            Decimal("0.01"), rounding=ROUND_HALF_UP)
        source = "observed_median_30d"
    elif list_price is not None:
        reference, source = list_price, "api_list_price"

    discount: Decimal | None = None
    if (
        status == "confirmed"
        and availability == "in_stock"
        and price is not None
        and reference is not None
        and reference > price
    ):
        d = (-_pct(price, reference))
        if MIN_DISCOUNT <= d < 100:
            discount = d
    # Sem desconto válido, não exibimos a referência como "de" (evita leitura enganosa).
    if discount is None and source == "api_list_price" and (reference or 0) <= (price or 0):
        reference, source = None, None

    return Assessment(
        price_status=status,
        reference_price=reference if discount is not None or source else None,
        reference_source=source,
        discount_pct=discount,
        lowest_price_30d=lowest,
        change_pct=change,
    )


def is_fresh(price_checked_at: datetime | None, now: datetime, max_age_minutes: int) -> bool:
    return price_checked_at is not None and now - price_checked_at <= timedelta(
        minutes=max_age_minutes)


def is_duplicate_reading(last: Observation | None, price: Decimal | None, availability: str,
                         now: datetime, within: timedelta = timedelta(minutes=10)) -> bool:
    """Mesma leitura repetida em poucos minutos não vira nova linha de histórico."""
    return (
        last is not None
        and last.price == price
        and last.availability == availability
        and now - last.observed_at < within
    )
