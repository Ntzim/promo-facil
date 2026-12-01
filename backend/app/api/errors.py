"""Formato único de erro da API: {"error": <código estável>, "message": <texto>, "request_id"}.

O frontend deve decidir pelo ``error`` (estável), não pela ``message`` (texto pt-BR).
"""

from fastapi import Request
from fastapi.responses import JSONResponse


class ApiError(Exception):
    def __init__(
        self, status_code: int, code: str, message: str, headers: dict[str, str] | None = None
    ):
        super().__init__(message)
        self.status_code, self.code, self.message, self.headers = (
            status_code,
            code,
            message,
            headers,
        )


def unauthorized(code: str = "unauthorized", message: str = "Não autenticado") -> ApiError:
    return ApiError(401, code, message, headers={"WWW-Authenticate": "Bearer"})


def forbidden(code: str = "forbidden", message: str = "Sem permissão para esta ação") -> ApiError:
    return ApiError(403, code, message)


def not_found(message: str = "Recurso não encontrado") -> ApiError:
    return ApiError(404, "not_found", message)


def conflict(code: str, message: str) -> ApiError:
    return ApiError(409, code, message)


async def api_error_handler(request: Request, exc: ApiError) -> JSONResponse:
    return JSONResponse(
        status_code=exc.status_code,
        content={
            "error": exc.code,
            "message": exc.message,
            "request_id": getattr(request.state, "request_id", None),
        },
        headers=exc.headers,
    )
