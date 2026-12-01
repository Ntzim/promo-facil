"""Ponto de entrada da API PromoFacil."""

import logging
import re
import time
import uuid

from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse
from starlette.middleware.base import BaseHTTPMiddleware, RequestResponseEndpoint
from starlette.responses import Response

from app import __version__
from app.api.errors import ApiError, api_error_handler
from app.api.v1.router import api_router
from app.core.config import get_settings
from app.core.logging import configure_logging, request_id_ctx

logger = logging.getLogger("promofacil.http")

REQUEST_ID_HEADER = "X-Request-ID"
# Aceita request_id vindo do proxy apenas se for seguro (evita log injection).
_SAFE_REQUEST_ID = re.compile(r"^[A-Za-z0-9\-_.]{8,64}$")


class RequestContextMiddleware(BaseHTTPMiddleware):
    async def dispatch(self, request: Request, call_next: RequestResponseEndpoint) -> Response:
        incoming = request.headers.get(REQUEST_ID_HEADER, "")
        request_id = incoming if _SAFE_REQUEST_ID.match(incoming) else uuid.uuid4().hex
        request.state.request_id = request_id
        token = request_id_ctx.set(request_id)
        start = time.perf_counter()
        try:
            response = await call_next(request)
        finally:
            request_id_ctx.reset(token)
        response.headers[REQUEST_ID_HEADER] = request_id
        response.headers["X-Content-Type-Options"] = "nosniff"
        response.headers["Referrer-Policy"] = "no-referrer"
        # Log de acesso sem query string (pode conter dados sensíveis).
        token = request_id_ctx.set(request_id)
        logger.info(
            "request",
            extra={
                "method": request.method,
                "path": request.url.path,
                "status": response.status_code,
                "duration_ms": round((time.perf_counter() - start) * 1000, 1),
            },
        )
        request_id_ctx.reset(token)
        return response


def create_app() -> FastAPI:
    settings = get_settings()
    configure_logging(settings.log_level)

    app = FastAPI(
        title=settings.app_name,
        version=__version__,
        docs_url="/docs" if settings.docs_enabled else None,
        redoc_url=None,
        openapi_url="/openapi.json" if settings.docs_enabled else None,
    )
    app.add_middleware(RequestContextMiddleware)
    app.add_exception_handler(ApiError, api_error_handler)  # type: ignore[arg-type]

    @app.exception_handler(Exception)
    async def unhandled_exception(request: Request, exc: Exception) -> JSONResponse:
        # Nunca devolver stack trace ou mensagem interna ao cliente.
        rid = getattr(request.state, "request_id", None) or uuid.uuid4().hex
        ctx = request_id_ctx.set(rid)
        logger.exception("erro não tratado", extra={"path": request.url.path})
        request_id_ctx.reset(ctx)
        return JSONResponse(
            status_code=500,
            content={"error": "internal_error", "request_id": rid},
        )

    app.include_router(api_router)
    return app


app = create_app()
