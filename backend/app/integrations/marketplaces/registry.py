"""Construção de clientes de marketplace a partir de uma conta (credenciais cifradas).

As credenciais ficam em ``marketplace_accounts.credentials_enc`` (AES-GCM, AAD amarrado ao
id da conta) e só são decifradas aqui, em memória, no momento do uso.
"""

import json
import re
from collections.abc import Callable
from typing import Any
from urllib.parse import urlsplit

from pydantic import BaseModel, SecretStr

from app.core.crypto import get_keyring
from app.integrations.marketplaces import amazon, mercadolivre
from app.integrations.marketplaces.base import (
    MarketplaceClient,
    MarketplaceInfo,
    NotConfiguredError,
)
from app.models import MarketplaceAccount

MARKETPLACES: dict[str, MarketplaceInfo] = {
    "amazon": amazon.INFO,
    "mercadolivre": mercadolivre.INFO,
}

# Ponto de injeção para testes (cliente falso). Nunca usado em produção.
_override: Callable[[MarketplaceAccount], MarketplaceClient] | None = None


def set_client_override(fn: Callable[[MarketplaceAccount], MarketplaceClient] | None) -> None:
    global _override
    _override = fn


# ---------------------------------------------------------------- credenciais


def _aad(account: MarketplaceAccount) -> str:
    return f"marketplace_accounts:credentials:{account.id}"


def _reveal(model: BaseModel) -> dict[str, Any]:
    out: dict[str, Any] = {}
    for k, v in model:
        if isinstance(v, SecretStr):
            out[k] = v.get_secret_value()
        elif hasattr(v, "isoformat"):
            out[k] = v.isoformat()
        else:
            out[k] = v
    return out


def store_credentials(account: MarketplaceAccount, creds: BaseModel) -> None:
    keyring = get_keyring()
    account.credentials_enc = keyring.encrypt(json.dumps(_reveal(creds)).encode(), _aad(account))
    account.credentials_key_version = keyring.active_version


def load_credentials[T: BaseModel](account: MarketplaceAccount, model: type[T]) -> T:
    if account.credentials_enc is None:
        raise NotConfiguredError("Conta sem credenciais configuradas")
    raw = get_keyring().decrypt(account.credentials_enc, _aad(account))
    return model.model_validate(json.loads(raw))


# ---------------------------------------------------------------- clientes


def build_client(
    account: MarketplaceAccount,
    *,
    on_tokens_refreshed: Callable[[mercadolivre.MercadoLivreTokens], None] | None = None,
) -> MarketplaceClient:
    if _override is not None:
        return _override(account)
    key = str(account.id)
    if account.marketplace == "amazon":
        creds = load_credentials(account, amazon.AmazonCredentials)
        return amazon.AmazonClient(account_key=key, credentials=creds,
                                   partner_tag=account.affiliate_tag)
    if account.marketplace == "mercadolivre":
        mercadolivre.platform_app()  # falha explícita se o app da plataforma não existe
        tokens = load_credentials(account, mercadolivre.MercadoLivreTokens)
        return mercadolivre.MercadoLivreClient(
            account_key=key, tokens=tokens,
            on_tokens_refreshed=on_tokens_refreshed or (lambda _t: None),
        )
    raise NotConfiguredError(f"Marketplace não suportado: {account.marketplace}")


# ---------------------------------------------------------------- URLs de produto

# Só domínios oficiais. Encurtadores (amzn.to etc.) não são seguidos: exigiriam requisição
# a um destino arbitrário (risco de SSRF) e não são necessários.
_AMAZON_HOSTS = re.compile(r"^(www\.)?amazon\.com\.br$")
_ML_HOSTS = re.compile(r"^([a-z0-9-]+\.)?mercadolivre\.com\.br$")
_ASIN = re.compile(r"/(?:dp|gp/product|gp/aw/d)/([A-Z0-9]{10})(?:[/?]|$)")
_MLB = re.compile(r"\b(MLB)-?(\d{6,12})\b")


class ProductRefError(ValueError):
    pass


def parse_product_ref(marketplace: str, value: str) -> str:
    """Aceita um ID (ASIN / MLB…) ou uma URL oficial do produto; devolve o ID externo."""
    value = value.strip()
    if marketplace == "amazon":
        if re.fullmatch(r"[A-Z0-9]{10}", value):
            return value
        url = _https_url(value)
        if not _AMAZON_HOSTS.match(url.hostname or ""):
            raise ProductRefError("Use um link de amazon.com.br ou o ASIN do produto")
        m = _ASIN.search(url.path + "/")
        if not m:
            raise ProductRefError("Não encontrei o ASIN no link (formato /dp/XXXXXXXXXX)")
        return m.group(1)
    if marketplace == "mercadolivre":
        m = re.fullmatch(r"MLB-?(\d{6,12})", value, re.IGNORECASE)
        if m:
            return f"MLB{m.group(1)}"
        url = _https_url(value)
        if not _ML_HOSTS.match(url.hostname or ""):
            raise ProductRefError("Use um link de mercadolivre.com.br ou o código MLB")
        m2 = _MLB.search(url.path.upper())
        if not m2:
            raise ProductRefError("Não encontrei o código MLB no link")
        return f"MLB{m2.group(2)}"
    raise ProductRefError("Marketplace não suportado")


def _https_url(value: str):
    try:
        url = urlsplit(value)
    except ValueError as exc:
        raise ProductRefError("Link inválido") from exc
    if url.scheme != "https" or url.username or url.password or url.port not in (None, 443):
        raise ProductRefError("O link precisa ser https e sem credenciais/porta")
    return url
