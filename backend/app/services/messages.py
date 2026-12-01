"""Renderização das mensagens de oferta (WhatsApp e Telegram).

Variáveis disponíveis no modelo: {titulo} {preco} {preco_de} {desconto} {loja} {link}
{menor_preco_30d} {verificado_em}.

Regras:
- Uma linha que usa variável vazia é REMOVIDA inteira. Ex.: sem desconto validado, a linha
  "De {preco_de} ({desconto} OFF)" some; nunca sai "De  ( OFF)" nem desconto inventado.
- {preco_de}/{desconto} só existem com desconto validado pela inteligência de preços.
- Formatação no estilo WhatsApp (*negrito*, _itálico_, ~riscado~). Para o Telegram, convertemos
  para HTML sem tocar nos links (links com "_" quebravam a formatação; lição do pega-oferta).
"""

import html
import re
from dataclasses import dataclass
from datetime import datetime
from decimal import Decimal
from zoneinfo import ZoneInfo

DEFAULT_TEMPLATE = (
    "🔥 *{titulo}*\n"
    "\n"
    "💰 *{preco}*\n"
    "📉 De ~{preco_de}~ ({desconto} OFF)\n"
    "📊 Menor preço em 30 dias: {menor_preco_30d}\n"
    "🛒 {loja}: {link}\n"
    "\n"
    "_Link de afiliado: posso receber comissão pelas compras. "
    "Preço verificado em {verificado_em} e sujeito a alteração._"
)
VARIABLES = ("titulo", "preco", "preco_de", "desconto", "loja", "link", "menor_preco_30d",
             "verificado_em")
_VAR = re.compile(r"\{([a-z_0-9]+)\}")
_URL = re.compile(r"https?://\S+")
STORE_NAMES = {"amazon": "Amazon", "mercadolivre": "Mercado Livre"}
TITLE_MAX = 140


@dataclass(frozen=True)
class OfferFacts:
    """Fatos validados que podem entrar na mensagem. Nada fora disto é escrito."""

    title: str
    marketplace: str
    price: Decimal
    currency: str
    link: str
    checked_at: datetime
    reference_price: Decimal | None = None
    discount_pct: Decimal | None = None
    lowest_price_30d: Decimal | None = None


def money(value: Decimal) -> str:
    s = f"{value:,.2f}"  # 1,234.56
    return "R$ " + s.replace(",", "X").replace(".", ",").replace("X", ".")


def unknown_variables(template: str) -> list[str]:
    return sorted({v for v in _VAR.findall(template) if v not in VARIABLES})


def _values(f: OfferFacts, tz: str) -> dict[str, str]:
    title = " ".join(f.title.split())
    if len(title) > TITLE_MAX:
        title = title[: TITLE_MAX - 1].rstrip() + "…"
    has_discount = f.discount_pct is not None and f.reference_price is not None
    lowest = (money(f.lowest_price_30d)
              if f.lowest_price_30d is not None and f.lowest_price_30d < f.price else "")
    return {
        "titulo": title,
        "preco": money(f.price),
        "preco_de": money(f.reference_price) if has_discount else "",  # type: ignore[arg-type]
        "desconto": f"{f.discount_pct:.0f}%" if has_discount else "",
        "loja": STORE_NAMES.get(f.marketplace, f.marketplace),
        "link": f.link,
        "menor_preco_30d": lowest,
        "verificado_em": f.checked_at.astimezone(ZoneInfo(tz)).strftime("%d/%m %H:%M"),
    }


def render(template: str, facts: OfferFacts, *, tz: str = "America/Sao_Paulo") -> str:
    values = _values(facts, tz)
    lines = []
    for line in template.splitlines():
        names = _VAR.findall(line)
        if any(not values.get(n) for n in names):
            continue  # variável vazia/desconhecida: a linha inteira sai
        lines.append(_VAR.sub(lambda m: values[m.group(1)], line))
    text = "\n".join(lines)
    text = re.sub(r"\n{3,}", "\n\n", text).strip()
    return text


_FORMAT = [
    (re.compile(r"\*([^*\n]+)\*"), "b"),
    (re.compile(r"(?<![A-Za-z0-9])_([^_\n]+)_(?![A-Za-z0-9])"), "i"),
    (re.compile(r"~([^~\n]+)~"), "s"),
]


def to_telegram_html(text: str) -> str:
    """Converte a formatação estilo WhatsApp em HTML do Telegram, sem mexer nos links."""
    out: list[str] = []
    pos = 0
    for m in _URL.finditer(text):
        out.append(_format_segment(text[pos : m.start()]))
        out.append(html.escape(m.group(0), quote=False))
        pos = m.end()
    out.append(_format_segment(text[pos:]))
    return "".join(out)


def _format_segment(segment: str) -> str:
    s = html.escape(segment, quote=False)
    for pattern, tag in _FORMAT:
        s = pattern.sub(lambda m, t=tag: f"<{t}>{m.group(1)}</{t}>", s)
    return s
