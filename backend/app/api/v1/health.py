"""Health checks.

- ``/live``: o processo está de pé (sem dependências). Usado pelo Docker/orquestrador.
- ``/ready``: dependências críticas respondem (Postgres com migrations aplicadas, Redis).
  Retorna 503 se qualquer componente falhar. Detalhes de erro NÃO são expostos —
  apenas o tipo da falha; a mensagem completa vai para o log (com redação).
"""

import logging
import time
from collections.abc import Callable
from dataclasses import dataclass
from typing import Annotated, Literal

import redis
from fastapi import APIRouter, Depends, Response, status
from pydantic import BaseModel
from sqlalchemy import text

from app.core.config import get_settings
from app.db.session import get_engine

logger = logging.getLogger(__name__)
router = APIRouter(prefix="/health", tags=["health"])

ComponentStatus = Literal["ok", "error"]


class ComponentResult(BaseModel):
    status: ComponentStatus
    latency_ms: float
    detail: str | None = None


class LiveResponse(BaseModel):
    status: Literal["ok"]


class ReadyResponse(BaseModel):
    status: Literal["ok", "degraded"]
    components: dict[str, ComponentResult]


@dataclass(frozen=True)
class HealthCheck:
    name: str
    probe: Callable[[], str | None]  # retorna detalhe opcional; lança exceção em falha


def check_database() -> str:
    """SELECT 1 + revisão do Alembic (falha se migrations não foram aplicadas)."""
    with get_engine().connect() as conn:
        conn.execute(text("SET LOCAL statement_timeout = 2000"))
        conn.execute(text("SELECT 1"))
        revision = conn.execute(text("SELECT version_num FROM alembic_version")).scalar_one()
    return f"migration={revision}"


def check_redis() -> None:
    settings = get_settings()
    client = redis.Redis.from_url(
        settings.redis_url.get_secret_value(),
        socket_timeout=settings.health_check_timeout_seconds,
        socket_connect_timeout=settings.health_check_timeout_seconds,
    )
    try:
        if not client.ping():
            raise RuntimeError("PING sem PONG")
    finally:
        client.close()


def get_health_checks() -> list[HealthCheck]:
    return [HealthCheck("database", check_database), HealthCheck("redis", check_redis)]


def _run(check: HealthCheck) -> ComponentResult:
    start = time.perf_counter()
    try:
        detail = check.probe()
        result_status: ComponentStatus = "ok"
    except Exception as exc:  # noqa: BLE001 — health check deve capturar qualquer falha
        logger.warning("health check falhou", extra={"component": check.name, "error": repr(exc)})
        detail = type(exc).__name__
        result_status = "error"
    latency = round((time.perf_counter() - start) * 1000, 1)
    return ComponentResult(status=result_status, latency_ms=latency, detail=detail)


@router.get("/live", response_model=LiveResponse)
def live() -> LiveResponse:
    return LiveResponse(status="ok")


@router.get(
    "/ready",
    response_model=ReadyResponse,
    responses={503: {"model": ReadyResponse, "description": "Alguma dependência indisponível"}},
)
def ready(
    response: Response, checks: Annotated[list[HealthCheck], Depends(get_health_checks)]
) -> ReadyResponse:
    components = {c.name: _run(c) for c in checks}
    healthy = all(c.status == "ok" for c in components.values())
    if not healthy:
        response.status_code = status.HTTP_503_SERVICE_UNAVAILABLE
    return ReadyResponse(status="ok" if healthy else "degraded", components=components)
