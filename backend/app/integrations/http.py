"""HTTP para integrações: timeout, retry com backoff, controle de taxa e cota diária.

- Retry só em erros transitórios (429, 5xx, falha de rede), no máximo ``max_retries``,
  respeitando ``Retry-After`` (com teto, para não segurar a requisição do usuário).
- Throttle por conta via Redis (intervalo mínimo entre chamadas), compartilhado entre
  processos. Se o Redis falhar, segue sem throttle (com log), como no rate limit de login.
- Cota diária opcional por conta (ex.: Amazon 8.640/dia no 1º mês).
- Nunca loga corpo de requisição/resposta nem cabeçalhos (podem conter tokens).
"""

import logging
import time
from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, datetime

import httpx
import redis

from app.core.config import get_settings
from app.core.ratelimit import get_redis
from app.integrations.marketplaces.base import (
    AccessDeniedError,
    AuthenticationError,
    InvalidResponseError,
    MarketplaceError,
    ProviderUnavailableError,
    QuotaExceededError,
    RateLimitedError,
)

logger = logging.getLogger(__name__)

MAX_RETRY_WAIT_SECONDS = 10.0


@dataclass(frozen=True)
class RatePolicy:
    min_interval_seconds: float  # ex.: 1.0 => no máximo 1 chamada/s por conta
    daily_quota: int | None = None


def _throttle(key: str, policy: RatePolicy) -> None:
    try:
        r = get_redis()
        if policy.daily_quota is not None:
            day = datetime.now(UTC).strftime("%Y%m%d")
            qkey = f"quota:{key}:{day}"
            used = r.incr(qkey)
            if used == 1:
                r.expire(qkey, 2 * 86400)
            if used > policy.daily_quota:
                raise QuotaExceededError(
                    "Cota diária de chamadas atingida para esta conta",
                    detail=f"limite={policy.daily_quota}",
                )
        # Reserva de "slot": SET NX com expiração = intervalo mínimo; se ocupado, espera.
        slot = f"throttle:{key}"
        ttl_ms = max(1, int(policy.min_interval_seconds * 1000))
        deadline = time.monotonic() + MAX_RETRY_WAIT_SECONDS
        while not r.set(slot, b"1", nx=True, px=ttl_ms):
            if time.monotonic() > deadline:
                raise RateLimitedError("Fila local de chamadas saturada", retry_after=1.0)
            time.sleep(min(policy.min_interval_seconds, 0.25))
    except redis.RedisError as exc:
        logger.error("throttle indisponível (seguindo sem)", extra={"error": type(exc).__name__})


def _retry_after(resp: httpx.Response) -> float | None:
    value = resp.headers.get("Retry-After")
    try:
        return float(value) if value is not None else None
    except ValueError:
        return None


def raise_for_status(resp: httpx.Response, provider: str) -> None:
    """Mapeia status HTTP para MarketplaceError. O corpo nunca vai para a mensagem pública."""
    status = resp.status_code
    if status < 400:
        return
    detail = f"{provider} HTTP {status}"
    if status == 401:
        raise AuthenticationError("Credenciais recusadas pelo marketplace", detail=detail)
    if status == 403:
        raise AccessDeniedError("O marketplace negou acesso a este recurso", detail=detail)
    if status == 429:
        raise RateLimitedError("Limite de chamadas do marketplace atingido",
                               retry_after=_retry_after(resp), detail=detail)
    if status >= 500:
        raise ProviderUnavailableError("Marketplace indisponível no momento", detail=detail)
    raise MarketplaceError("Requisição recusada pelo marketplace", detail=detail)


class IntegrationHttp:
    def __init__(
        self,
        *,
        provider: str,
        throttle_key: str,
        policy: RatePolicy | None,
        client: httpx.Client | None = None,
        max_retries: int = 2,
        sleep: Callable[[float], None] = time.sleep,
    ):
        self.provider = provider
        self.throttle_key = throttle_key
        self.policy = policy
        self.max_retries = max_retries
        self._sleep = sleep
        self._client = client or httpx.Client(
            timeout=get_settings().integration_http_timeout_seconds,
            headers={"User-Agent": "PromoFacil/0.1 (+integracao-oficial)"},
            follow_redirects=False,
        )

    def request(self, method: str, url: str, **kwargs) -> httpx.Response:
        attempt = 0
        while True:
            if self.policy is not None:
                _throttle(self.throttle_key, self.policy)
            try:
                resp = self._client.request(method, url, **kwargs)
                raise_for_status(resp, self.provider)
                return resp
            except httpx.TimeoutException as exc:
                err: MarketplaceError = ProviderUnavailableError(
                    "Tempo esgotado ao contatar o marketplace", detail=type(exc).__name__)
            except httpx.TransportError as exc:
                err = ProviderUnavailableError(
                    "Falha de rede ao contatar o marketplace", detail=type(exc).__name__)
            except MarketplaceError as exc:
                err = exc
            if not err.retryable or attempt >= self.max_retries:
                raise err
            attempt += 1
            wait = getattr(err, "retry_after", None) or (0.5 * 2**attempt)
            self._sleep(min(wait, MAX_RETRY_WAIT_SECONDS))

    def json(self, method: str, url: str, **kwargs) -> dict | list:
        resp = self.request(method, url, **kwargs)
        try:
            return resp.json()
        except ValueError as exc:
            raise InvalidResponseError("Resposta do marketplace não é JSON válido",
                                       detail=f"{self.provider} HTTP {resp.status_code}") from exc
