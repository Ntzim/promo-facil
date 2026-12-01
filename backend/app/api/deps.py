"""Dependências de autenticação, contexto de tenant e RBAC.

Toda rota autenticada recebe um ``RequestContext`` com a sessão já ligada ao tenant
do principal (RLS ativo). Papel e permissões são lidos do banco a cada requisição,
então remover ou rebaixar um membro tem efeito imediato, sem esperar o JWT expirar.
"""

import uuid
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from typing import Annotated, Literal

from fastapi import Depends, Request
from sqlalchemy import select, update

from app.api.errors import forbidden, unauthorized
from app.core.security import (
    SERVICE_PREFIX,
    decode_access_token,
    hash_ip,
    hash_token,
    parse_opaque_token,
)
from app.db.session import TenantSession, get_db
from app.models import Permission, Role, ServiceToken, Tenant, TenantMembership, User
from app.models.identity import role_permissions

DbSession = Annotated[TenantSession, Depends(get_db)]

# last_used_at de token de serviço só é atualizado se mais velho que isto (evita escrita por req).
_TOKEN_TOUCH_INTERVAL = timedelta(minutes=5)


@dataclass(frozen=True)
class Principal:
    kind: Literal["user", "service_token"]
    tenant_id: uuid.UUID
    role_code: str
    role_rank: int
    permissions: frozenset[str]
    user_id: uuid.UUID | None = None
    service_token_id: uuid.UUID | None = None

    @property
    def actor_id(self) -> uuid.UUID | None:
        return self.user_id or self.service_token_id

    @property
    def is_owner(self) -> bool:
        return self.role_code == "owner"


@dataclass
class RequestMeta:
    request_id: str | None
    ip_hash: str | None


@dataclass
class RequestContext:
    session: TenantSession
    principal: Principal
    meta: RequestMeta = field(default_factory=lambda: RequestMeta(None, None))


def request_meta(request: Request) -> RequestMeta:
    ip = request.client.host if request.client else None
    return RequestMeta(getattr(request.state, "request_id", None), hash_ip(ip))


def _bearer(request: Request) -> str | None:
    header = request.headers.get("Authorization", "")
    scheme, _, token = header.partition(" ")
    return token.strip() if scheme.lower() == "bearer" and token.strip() else None


def _permissions_for(session: TenantSession, role_id: uuid.UUID) -> frozenset[str]:
    rows = session.scalars(
        select(Permission.code)
        .join(role_permissions, role_permissions.c.permission_id == Permission.id)
        .where(role_permissions.c.role_id == role_id)
    )
    return frozenset(rows)


def _user_principal(session: TenantSession, token: str) -> Principal:
    claims = decode_access_token(token)
    if claims is None:
        raise unauthorized("invalid_token", "Token inválido ou expirado")
    session.set_context(tenant_id=claims.tenant_id, user_id=claims.user_id)
    row = session.execute(
        select(Role.id, Role.code, Role.rank)
        .select_from(TenantMembership)
        .join(Role, Role.id == TenantMembership.role_id)
        .join(User, User.id == TenantMembership.user_id)
        .join(Tenant, Tenant.id == TenantMembership.tenant_id)
        .where(
            TenantMembership.tenant_id == claims.tenant_id,
            TenantMembership.user_id == claims.user_id,
            TenantMembership.status == "active",
            User.status == "active",
            Tenant.status == "active",
        )
    ).one_or_none()
    if row is None:
        raise unauthorized("access_revoked", "Acesso a este tenant não está mais ativo")
    return Principal(
        kind="user",
        tenant_id=claims.tenant_id,
        user_id=claims.user_id,
        role_code=row.code,
        role_rank=row.rank,
        permissions=_permissions_for(session, row.id),
    )


def _service_principal(session: TenantSession, token: str) -> Principal:
    tenant_id = parse_opaque_token(token, SERVICE_PREFIX)
    if tenant_id is None:
        raise unauthorized("invalid_token", "Token inválido")
    session.set_context(tenant_id=tenant_id)
    now = datetime.now(UTC)
    row = session.execute(
        select(ServiceToken.id, ServiceToken.last_used_at, Role.id.label("role_id"), Role.code,
               Role.rank)
        .join(Role, Role.id == ServiceToken.role_id)
        .join(Tenant, Tenant.id == ServiceToken.tenant_id)
        .where(
            ServiceToken.token_hash == hash_token(token),
            ServiceToken.revoked_at.is_(None),
            (ServiceToken.expires_at.is_(None)) | (ServiceToken.expires_at > now),
            Tenant.status == "active",
        )
    ).one_or_none()
    if row is None:
        raise unauthorized("invalid_token", "Token inválido, revogado ou expirado")
    if row.last_used_at is None or now - row.last_used_at > _TOKEN_TOUCH_INTERVAL:
        session.execute(
            update(ServiceToken).where(ServiceToken.id == row.id).values(last_used_at=now)
        )
        session.commit()
    return Principal(
        kind="service_token",
        tenant_id=tenant_id,
        service_token_id=row.id,
        role_code=row.code,
        role_rank=row.rank,
        permissions=_permissions_for(session, row.role_id),
    )


def get_context(request: Request, session: DbSession) -> RequestContext:
    token = _bearer(request)
    if token is None:
        raise unauthorized()
    if token.startswith(f"{SERVICE_PREFIX}_"):
        principal = _service_principal(session, token)
    else:
        principal = _user_principal(session, token)
    return RequestContext(session=session, principal=principal, meta=request_meta(request))


Ctx = Annotated[RequestContext, Depends(get_context)]


def require_permission(*codes: str) -> Callable[[RequestContext], RequestContext]:
    def checker(ctx: Ctx) -> RequestContext:
        missing = [c for c in codes if c not in ctx.principal.permissions]
        if missing:
            raise forbidden()
        return ctx

    return checker


def require_user(ctx: Ctx) -> RequestContext:
    """Rotas que só fazem sentido para pessoas (não para tokens de serviço)."""
    if ctx.principal.kind != "user":
        raise forbidden("user_required", "Disponível apenas para usuários")
    return ctx
