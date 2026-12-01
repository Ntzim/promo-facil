"""Tenant corrente: dados, membros, convites, tokens de serviço e auditoria."""

import uuid
from datetime import datetime
from decimal import Decimal
from typing import Annotated, Any, Literal

from fastapi import APIRouter, Depends, Query, status
from pydantic import BaseModel, ConfigDict, EmailStr, Field
from sqlalchemy import select

from app.api.deps import RequestContext, require_permission, require_user
from app.api.errors import not_found
from app.models import AuditLog, Subscription, SubscriptionPlan, Tenant
from app.services import audit, team

router = APIRouter(prefix="/tenant", tags=["tenant"])

RoleCode = Literal["owner", "admin", "operator", "viewer"]


def perm(*codes: str):
    return Annotated[RequestContext, Depends(require_permission(*codes))]


# ---------------------------------------------------------------- tenant


class PlanOut(BaseModel):
    code: str
    name: str
    price_brl: Decimal
    limits: dict[str, Any]
    status: str


class TenantOut(BaseModel):
    id: uuid.UUID
    name: str
    slug: str
    status: str
    created_at: datetime
    plan: PlanOut | None


class TenantPatch(BaseModel):
    name: str = Field(min_length=2, max_length=120)


def _tenant_out(ctx: RequestContext) -> TenantOut:
    t = ctx.session.get(Tenant, ctx.principal.tenant_id)
    if t is None:
        raise not_found()
    plan = ctx.session.execute(
        select(SubscriptionPlan.code, SubscriptionPlan.name, SubscriptionPlan.price_brl,
               SubscriptionPlan.limits, Subscription.status)
        .join(Subscription, Subscription.plan_id == SubscriptionPlan.id)
        .where(Subscription.status != "cancelled")
    ).mappings().one_or_none()
    return TenantOut(id=t.id, name=t.name, slug=t.slug, status=t.status,
                     created_at=t.created_at, plan=PlanOut(**plan) if plan else None)


@router.get("", response_model=TenantOut)
def get_tenant(ctx: perm("tenant:read")):
    return _tenant_out(ctx)


@router.patch("", response_model=TenantOut)
def patch_tenant(body: TenantPatch, ctx: perm("tenant:update")):
    t = ctx.session.get(Tenant, ctx.principal.tenant_id, with_for_update=True)
    if t is None:
        raise not_found()
    if t.name != body.name:
        old = t.name
        t.name = body.name
        audit.record(ctx.session, action="tenant.updated", actor_type=ctx.principal.kind,
                     actor_id=ctx.principal.actor_id, tenant_id=t.id, entity_type="tenant",
                     entity_id=t.id, details={"name": f"{old}->{body.name}"},
                     ip_hash=ctx.meta.ip_hash, request_id=ctx.meta.request_id)
        ctx.session.commit()
    return _tenant_out(ctx)


# ---------------------------------------------------------------- membros


class MemberOut(BaseModel):
    id: uuid.UUID
    user_id: uuid.UUID
    email: str
    full_name: str
    role: str
    status: str
    created_at: datetime
    last_login_at: datetime | None


class MemberPatch(BaseModel):
    role: RoleCode | None = None
    status: Literal["active", "disabled"] | None = None


@router.get("/members", response_model=list[MemberOut])
def list_members(ctx: perm("members:read")):
    return team.list_members(ctx)


@router.patch("/members/{membership_id}", status_code=status.HTTP_204_NO_CONTENT,
              dependencies=[Depends(require_user)])
def update_member(membership_id: uuid.UUID, body: MemberPatch, ctx: perm("members:update")):
    team.update_member(ctx, membership_id, role_code=body.role, status=body.status)


@router.delete("/members/{membership_id}", status_code=status.HTTP_204_NO_CONTENT,
               dependencies=[Depends(require_user)])
def remove_member(membership_id: uuid.UUID, ctx: perm("members:remove")):
    team.remove_member(ctx, membership_id)


# ---------------------------------------------------------------- convites


class InvitationIn(BaseModel):
    email: EmailStr
    role: RoleCode


class InvitationOut(BaseModel):
    id: uuid.UUID
    email: str
    role: str
    expires_at: datetime
    created_at: datetime


class InvitationCreated(InvitationOut):
    token: str = Field(description="Exibido uma única vez. Envie ao convidado por canal seguro.")


@router.get("/invitations", response_model=list[InvitationOut])
def list_invitations(ctx: perm("members:read")):
    return team.list_invitations(ctx)


@router.post("/invitations", response_model=InvitationCreated,
             status_code=status.HTTP_201_CREATED, dependencies=[Depends(require_user)])
def create_invitation(body: InvitationIn, ctx: perm("members:invite")):
    inv, raw = team.create_invitation(ctx, email=body.email, role_code=body.role)
    return InvitationCreated(id=inv.id, email=inv.email, role=body.role,
                             expires_at=inv.expires_at, created_at=inv.created_at, token=raw)


@router.delete("/invitations/{invitation_id}", status_code=status.HTTP_204_NO_CONTENT)
def revoke_invitation(invitation_id: uuid.UUID, ctx: perm("members:invite")):
    team.revoke_invitation(ctx, invitation_id)


# ---------------------------------------------------------------- tokens de serviço


class ServiceTokenIn(BaseModel):
    name: str = Field(min_length=2, max_length=80)
    role: Literal["admin", "operator", "viewer"] = "operator"
    expires_in_days: int | None = Field(default=None, ge=1, le=730)


class ServiceTokenOut(BaseModel):
    id: uuid.UUID
    name: str
    role: str
    token_prefix: str
    created_at: datetime
    expires_at: datetime | None
    last_used_at: datetime | None
    revoked_at: datetime | None


class ServiceTokenCreated(ServiceTokenOut):
    token: str = Field(description="Exibido uma única vez.")


@router.get("/service-tokens", response_model=list[ServiceTokenOut])
def list_service_tokens(ctx: perm("service_tokens:manage")):
    return team.list_service_tokens(ctx)


@router.post("/service-tokens", response_model=ServiceTokenCreated,
             status_code=status.HTTP_201_CREATED, dependencies=[Depends(require_user)])
def create_service_token(body: ServiceTokenIn, ctx: perm("service_tokens:manage")):
    tok, raw = team.create_service_token(ctx, name=body.name, role_code=body.role,
                                         expires_in_days=body.expires_in_days)
    return ServiceTokenCreated(
        id=tok.id, name=tok.name, role=body.role, token_prefix=tok.token_prefix,
        created_at=tok.created_at, expires_at=tok.expires_at, last_used_at=None,
        revoked_at=None, token=raw,
    )


@router.delete("/service-tokens/{token_id}", status_code=status.HTTP_204_NO_CONTENT,
               dependencies=[Depends(require_user)])
def revoke_service_token(token_id: uuid.UUID, ctx: perm("service_tokens:manage")):
    team.revoke_service_token(ctx, token_id)


# ---------------------------------------------------------------- auditoria


class AuditOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    created_at: datetime
    actor_type: str
    actor_id: uuid.UUID | None
    action: str
    entity_type: str | None
    entity_id: uuid.UUID | None
    details: dict[str, Any]


@router.get("/audit-logs", response_model=list[AuditOut])
def list_audit_logs(
    ctx: perm("audit:read"),
    limit: Annotated[int, Query(ge=1, le=200)] = 50,
    before: datetime | None = None,
):
    q = select(AuditLog).order_by(AuditLog.created_at.desc()).limit(limit)
    if before is not None:
        q = q.where(AuditLog.created_at < before)
    return ctx.session.scalars(q).all()
