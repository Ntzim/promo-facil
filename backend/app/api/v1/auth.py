"""Autenticação.

O access token (JWT, 15 min) volta no corpo e deve ficar só em memória no frontend.
O refresh token vai em cookie HttpOnly, SameSite=Strict, restrito ao path /api/v1/auth.
"""

import uuid
from typing import Annotated

from fastapi import APIRouter, Cookie, Depends, Request, Response, status
from pydantic import BaseModel, EmailStr, Field
from sqlalchemy import select

from app.api.deps import Ctx, DbSession, RequestMeta, request_meta, require_user
from app.api.errors import ApiError
from app.core.config import get_settings
from app.core.ratelimit import RateLimiter
from app.models import Tenant, TenantMembership, User
from app.services import auth as auth_service

router = APIRouter(prefix="/auth", tags=["auth"])

REFRESH_COOKIE = "pf_refresh"
COOKIE_PATH = "/api/v1/auth"
Meta = Annotated[RequestMeta, Depends(request_meta)]


class LoginIn(BaseModel):
    email: EmailStr
    password: str = Field(min_length=1, max_length=128)
    tenant_id: uuid.UUID | None = None


class RegisterIn(BaseModel):
    tenant_name: str = Field(min_length=2, max_length=120)
    tenant_slug: str = Field(pattern=r"^[a-z0-9][a-z0-9-]{1,48}[a-z0-9]$")
    full_name: str = Field(min_length=2, max_length=120)
    email: EmailStr
    password: str = Field(min_length=1, max_length=128)


class AcceptInvitationIn(BaseModel):
    token: str = Field(min_length=10, max_length=200)
    full_name: str = Field(min_length=2, max_length=120)
    password: str = Field(min_length=1, max_length=128)


class TokenOut(BaseModel):
    access_token: str
    token_type: str = "bearer"  # noqa: S105 — tipo do token, não segredo
    expires_in: int
    tenant_id: uuid.UUID


class TenantRef(BaseModel):
    id: uuid.UUID
    name: str
    slug: str


class MeOut(BaseModel):
    user_id: uuid.UUID
    email: str
    full_name: str
    tenant: TenantRef
    role: str
    permissions: list[str]
    memberships: list[TenantRef]


def _set_refresh_cookie(response: Response, raw: str) -> None:
    s = get_settings()
    response.set_cookie(
        REFRESH_COOKIE, raw, max_age=s.refresh_token_ttl_days * 86400, path=COOKIE_PATH,
        httponly=True, secure=s.cookie_secure, samesite="strict",
    )


def _clear_refresh_cookie(response: Response) -> None:
    s = get_settings()
    response.delete_cookie(REFRESH_COOKIE, path=COOKIE_PATH, httponly=True,
                           secure=s.cookie_secure, samesite="strict")


def _session_response(response: Response, sess: auth_service.Session) -> TokenOut:
    _set_refresh_cookie(response, sess.refresh_token)
    response.headers["Cache-Control"] = "no-store"
    return TokenOut(access_token=sess.access_token, expires_in=sess.expires_in,
                    tenant_id=sess.tenant_id)


@router.post("/login", response_model=TokenOut)
def login(body: LoginIn, request: Request, response: Response, db: DbSession, meta: Meta):
    ip = request.client.host if request.client else "unknown"
    sess = auth_service.login(db, email=body.email, password=body.password,
                              tenant_id=body.tenant_id, client_ip=ip, meta=meta)
    return _session_response(response, sess)


@router.post("/refresh", response_model=TokenOut)
def refresh(
    response: Response, db: DbSession, meta: Meta,
    pf_refresh: Annotated[str | None, Cookie()] = None,
):
    try:
        sess = auth_service.refresh(db, raw_token=pf_refresh, meta=meta)
    except ApiError:
        # Cookie inválido não deve ficar sendo reenviado.
        _clear_refresh_cookie(response)
        raise
    return _session_response(response, sess)


@router.post("/logout", status_code=status.HTTP_204_NO_CONTENT)
def logout(
    response: Response, db: DbSession, meta: Meta,
    pf_refresh: Annotated[str | None, Cookie()] = None,
) -> Response:
    auth_service.logout(db, raw_token=pf_refresh, meta=meta)
    response.status_code = status.HTTP_204_NO_CONTENT
    _clear_refresh_cookie(response)
    return response


@router.post("/register", response_model=TokenOut, status_code=status.HTTP_201_CREATED)
def register(body: RegisterIn, request: Request, response: Response, db: DbSession, meta: Meta):
    if not get_settings().registration_enabled:
        raise ApiError(403, "registration_disabled", "Cadastro aberto está desativado")
    tenant, user = auth_service.register_tenant(
        db, tenant_name=body.tenant_name, slug=body.tenant_slug, email=body.email,
        full_name=body.full_name, password=body.password, meta=meta,
    )
    ip = request.client.host if request.client else "unknown"
    sess = auth_service.login(db, email=body.email, password=body.password,
                              tenant_id=tenant.id, client_ip=ip, meta=meta)
    return _session_response(response, sess)


_accept_limiter = RateLimiter("invite_accept", limit=10, window_seconds=900)


@router.post("/invitations/accept", status_code=status.HTTP_201_CREATED)
def accept_invitation(body: AcceptInvitationIn, request: Request, db: DbSession, meta: Meta):
    ip = request.client.host if request.client else "unknown"
    if _accept_limiter.is_blocked(ip):
        raise ApiError(429, "too_many_attempts", "Muitas tentativas. Aguarde alguns minutos.")
    _accept_limiter.hit(ip)
    tenant_id = auth_service.accept_invitation(
        db, raw_token=body.token, full_name=body.full_name, password=body.password, meta=meta
    )
    return {"tenant_id": tenant_id}


@router.get("/me", response_model=MeOut, dependencies=[Depends(require_user)])
def me(ctx: Ctx):
    p, db = ctx.principal, ctx.session
    user = db.get(User, p.user_id)
    tenants = db.execute(
        select(Tenant.id, Tenant.name, Tenant.slug)
        .join(TenantMembership, TenantMembership.tenant_id == Tenant.id)
        .where(TenantMembership.user_id == p.user_id, TenantMembership.status == "active",
               Tenant.status == "active")
        .order_by(Tenant.name)
    ).mappings().all()
    current = next(t for t in tenants if t["id"] == p.tenant_id)
    return MeOut(
        user_id=user.id, email=user.email, full_name=user.full_name,
        tenant=TenantRef(**current), role=p.role_code,
        permissions=sorted(p.permissions), memberships=[TenantRef(**t) for t in tenants],
    )
