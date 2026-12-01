"""Contrato comum dos adapters de marketplace.

Um adapter traduz a API oficial de um marketplace para ``NormalizedItem`` e mapeia
falhas para ``MarketplaceError`` com um código estável. Regras do projeto:

- Só APIs oficiais/autorizadas. Nada de scraping.
- Nunca preencher um campo que a API não devolveu (ex.: avaliação, preço de lista):
  o valor fica ``None`` e o restante do sistema trata a ausência explicitamente.
- Cada adapter declara se já foi validado contra a API real (``verified_live``).
"""

from dataclasses import dataclass, field
from decimal import Decimal
from enum import StrEnum
from typing import Literal, Protocol


class IntegrationStatus(StrEnum):
    NOT_CONFIGURED = "not_configured"  # falta credencial/configuração
    PENDING_AUTHORIZATION = "pending_authorization"  # aguardando OAuth do usuário
    UNVERIFIED = "unverified"  # credencial salva, nunca testada com sucesso
    ACTIVE = "active"  # última verificação/uso OK
    DEGRADED = "degraded"  # funciona parcialmente (ex.: busca bloqueada, lookup ok)
    CREDENTIALS_EXPIRED = "credentials_expired"  # reautorização necessária
    ERROR = "error"  # falha não classificada


Availability = Literal["in_stock", "out_of_stock", "unknown"]


@dataclass(frozen=True)
class Capabilities:
    keyword_search: bool
    category_search: bool
    item_lookup: bool
    max_items_per_lookup: int
    max_results_per_search: int
    ratings: bool
    list_price: bool
    # "api": a API devolve o link com a tag de afiliado; "manual": gerado no portal oficial.
    affiliate_links: Literal["api", "manual"]


@dataclass(frozen=True)
class MarketplaceInfo:
    code: str
    name: str
    capabilities: Capabilities
    auth: Literal["client_credentials", "oauth_authorization_code"]
    verified_live: bool
    notes: list[str] = field(default_factory=list)


@dataclass(frozen=True)
class NormalizedItem:
    external_id: str
    title: str
    product_url: str | None
    image_url: str | None
    price: Decimal | None
    currency: str
    list_price: Decimal | None
    availability: Availability
    rating: Decimal | None = None
    rating_count: int | None = None
    category_id: str | None = None


class MarketplaceError(Exception):
    """Falha de integração com código estável (vai para sync_runs.error_code)."""

    code = "provider_error"
    retryable = False
    # Status a aplicar na conta quando este erro ocorre (None = não alterar).
    account_status: IntegrationStatus | None = IntegrationStatus.ERROR

    def __init__(self, message: str, *, detail: str | None = None):
        super().__init__(message)
        self.detail = detail


class NotConfiguredError(MarketplaceError):
    code = "not_configured"
    account_status = IntegrationStatus.NOT_CONFIGURED


class AuthenticationError(MarketplaceError):
    code = "authentication_failed"
    account_status = IntegrationStatus.CREDENTIALS_EXPIRED


class AccessDeniedError(MarketplaceError):
    """Credencial válida, mas sem permissão para o recurso (ex.: busca restrita)."""

    code = "access_denied"
    account_status = IntegrationStatus.DEGRADED


class RateLimitedError(MarketplaceError):
    code = "rate_limited"
    retryable = True
    account_status = None

    def __init__(self, message: str, *, retry_after: float | None = None,
                 detail: str | None = None):
        super().__init__(message, detail=detail)
        self.retry_after = retry_after


class QuotaExceededError(MarketplaceError):
    """Cota diária local atingida: protege a conta antes de o provedor bloquear."""

    code = "daily_quota_exceeded"
    account_status = None


class ProviderUnavailableError(MarketplaceError):
    code = "provider_unavailable"
    retryable = True
    account_status = None


class InvalidResponseError(MarketplaceError):
    code = "invalid_response"
    account_status = IntegrationStatus.ERROR


class MarketplaceClient(Protocol):
    info: MarketplaceInfo

    def check(self) -> None:
        """Valida credenciais com a chamada mais barata possível. Lança MarketplaceError."""

    def search(
        self, *, keywords: str | None, category_id: str | None, limit: int
    ) -> list[NormalizedItem]: ...

    def get_items(self, external_ids: list[str]) -> list[NormalizedItem]:
        """Itens não encontrados/inacessíveis são omitidos do retorno."""
        ...
