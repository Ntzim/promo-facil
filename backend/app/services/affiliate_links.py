"""Montagem e validação de links de afiliado.

Portado e adaptado do pega-oferta (MIT, github.com/matheusmongarde/pega-oferta,
src/lib/afiliado.ts): formato da tag do Mercado Livre (matt_word + matt_tool), detecção de
tag colada errada (link da vitrine), lista fixa de domínios oficiais.

Diferença deliberada: aqui o link é MONTADO a partir do produto (marketplace + ID, vindos da
API oficial ou do import do próprio usuário). Não reescrevemos links de terceiros trocando
a tag de outro afiliado pela nossa.
"""

import re
from dataclasses import dataclass
from urllib.parse import parse_qs, urlencode, urlsplit, urlunsplit

OFFICIAL_HOSTS = {
    "amazon": ("amazon.com.br",),
    "mercadolivre": ("mercadolivre.com.br", "mercadolibre.com"),
}
_ML_WORD = re.compile(r"^[A-Za-z0-9._-]{2,60}$")
_ML_TOOL = re.compile(r"^\d{3,20}$")
_AMAZON_TAG = re.compile(r"^[A-Za-z0-9_-]{3,64}$")


class AffiliateTagError(ValueError):
    pass


@dataclass(frozen=True)
class MlTag:
    word: str
    tool: str

    def __str__(self) -> str:
        return f"{self.word}:{self.tool}"


def parse_ml_tag(value: str | None) -> MlTag:
    """Aceita "usuario:123", "matt:usuario:123" ou a URL longa do Gerador de Links do ML."""
    raw = (value or "").strip()
    if not raw:
        raise AffiliateTagError("Informe a tag do Mercado Livre (usuario:ID)")
    word = tool = ""
    if re.search(r"matt_(word|tool)=", raw, re.I):
        query = urlsplit(raw).query if raw.startswith("http") else raw.split("?", 1)[-1]
        params = parse_qs(query)
        word = (params.get("matt_word") or [""])[0].strip()
        tool = (params.get("matt_tool") or [""])[0].strip()
    elif ":" in raw and not raw.lower().startswith("http"):
        parts = [p.strip() for p in raw.split(":") if p.strip()]
        if parts and parts[0].lower() == "matt":
            parts = parts[1:]
        word, tool = (parts + ["", ""])[:2]
    if _ML_WORD.match(word) and _ML_TOOL.match(tool):
        return MlTag(word, tool)
    if "/social/" in raw.lower() and "matt_" not in raw.lower():
        raise AffiliateTagError(
            "Esse é o link da sua vitrine do Mercado Livre, não a sua tag. No Gerador de Links "
            "do ML, gere o link de um produto e cole a URL longa (com matt_word= e matt_tool=), "
            "ou digite usuario:ID.")
    raise AffiliateTagError(
        "Tag do Mercado Livre incompleta: precisa do usuário (matt_word) e do ID numérico "
        "(matt_tool). Cole a URL longa do Gerador de Links ou digite usuario:ID.")


def normalize_tag(marketplace: str, value: str | None) -> str:
    """Valida e normaliza a tag para o formato salvo. Lança AffiliateTagError."""
    if marketplace == "mercadolivre":
        return str(parse_ml_tag(value))
    if marketplace == "amazon":
        v = (value or "").strip()
        if not _AMAZON_TAG.match(v):
            raise AffiliateTagError("Partner tag da Amazon inválida (ex.: minhaloja-20)")
        return v
    raise AffiliateTagError("Marketplace não suportado")


def _official(marketplace: str, host: str | None) -> bool:
    h = (host or "").lower().rstrip(".")
    return any(h == d or h.endswith(f".{d}") for d in OFFICIAL_HOSTS.get(marketplace, ()))


def build_link(*, marketplace: str, external_id: str, product_url: str | None,
               tag: str | None) -> str:
    """Link oficial do produto com a tag da conta. Lança AffiliateTagError se não der."""
    if not tag:
        raise AffiliateTagError("A conta deste produto não tem tag de afiliado configurada")
    if marketplace == "amazon":
        normalize_tag("amazon", tag)
        if not re.fullmatch(r"[A-Z0-9]{10}", external_id):
            raise AffiliateTagError("ASIN inválido")
        return f"https://www.amazon.com.br/dp/{external_id}?{urlencode({'tag': tag})}"
    if marketplace == "mercadolivre":
        ml = parse_ml_tag(tag)
        if not product_url:
            raise AffiliateTagError("Produto sem link oficial do Mercado Livre")
        u = urlsplit(product_url)
        if u.scheme != "https" or not _official("mercadolivre", u.hostname):
            raise AffiliateTagError("Link do produto não é de domínio oficial do Mercado Livre")
        # Descarta qualquer query (inclusive rastreio de terceiros) e aplica só a nossa tag.
        query = urlencode({"matt_word": ml.word, "matt_tool": ml.tool})
        return urlunsplit(("https", u.netloc, u.path, query, ""))
    raise AffiliateTagError("Marketplace não suportado")


def has_own_tag(marketplace: str, url: str, tag: str) -> bool:
    """Confere que o link final é oficial e carrega a NOSSA tag (portão antes do envio)."""
    u = urlsplit(url)
    if u.scheme != "https" or not _official(marketplace, u.hostname):
        return False
    params = parse_qs(u.query)
    if marketplace == "amazon":
        return params.get("tag") == [tag]
    if marketplace == "mercadolivre":
        try:
            ml = parse_ml_tag(tag)
        except AffiliateTagError:
            return False
        return params.get("matt_word") == [ml.word] and params.get("matt_tool") == [ml.tool]
    return False
