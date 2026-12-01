"""Membros, convites e tokens de serviço do tenant corrente."""

import uuid
from datetime import UTC, datetime, timedelta

from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError

from app.api.deps import RequestContext
from app.api.errors import conflict, forbidden, not_found
from app.core.config import get_settings
from app.core.security import (
    INVITE_PREFIX,
    SERVICE_PREFIX,
    hash_token,
    new_opaque_token,
    token_display_prefix,
)
from app.models import Invitation, Role, ServiceToken, TenantMembership, User
from app.services import audit
from app.services.access import (
    ensure_can_assign,
    ensure_can_manage,
    ensure_service_token_slot,
    ensure_user_slot,
    get_role,
)
from app.services.auth import revoke_user_sessions


def _now() -> datetime:
    return datetime.now(UTC)


def _audit(ctx: RequestContext, action: str, entity_type: str, entity_id: uuid.UUID,
           details: dict | None = None) -> None:
    p = ctx.principal
    audit.record(ctx.session, action=action, actor_type=p.kind, actor_id=p.actor_id,
                 tenant_id=p.tenant_id, entity_type=entity_type, entity_id=entity_id,
                 details=details, ip_hash=ctx.meta.ip_hash, request_id=ctx.meta.request_id)


# ---------------------------------------------------------------- membros


def list_members(ctx: RequestContext) -> list[dict]:
    rows = ctx.session.execute(
        select(TenantMembership.id, TenantMembership.status, TenantMembership.created_at,
               User.id.label("user_id"), User.email, User.full_name, User.last_login_at,
               Role.code.label("role"))
        .join(User, User.id == TenantMembership.user_id)
        .join(Role, Role.id == TenantMembership.role_id)
        .where(TenantMembership.tenant_id == ctx.principal.tenant_id)
        .order_by(Role.rank.desc(), User.full_name)
    ).mappings().all()
    return [dict(r) for r in rows]


def _load_member(ctx: RequestContext, membership_id: uuid.UUID) -> tuple[TenantMembership, Role]:
    row = ctx.session.execute(
        select(TenantMembership, Role)
        .join(Role, Role.id == TenantMembership.role_id)
        .where(TenantMembership.id == membership_id,
               TenantMembership.tenant_id == ctx.principal.tenant_id)
        .with_for_update(of=TenantMembership)
    ).one_or_none()
    if row is None:
        raise not_found("Membro não encontrado")
    return row[0], row[1]


def _ensure_other_owner(ctx: RequestContext, membership: TenantMembership) -> None:
    others = ctx.session.scalar(
        select(func.count()).select_from(TenantMembership)
        .join(Role, Role.id == TenantMembership.role_id)
        .where(TenantMembership.tenant_id == ctx.principal.tenant_id, Role.code == "owner",
               TenantMembership.status == "active", TenantMembership.id != membership.id)
    )
    if not others:
        raise conflict("last_owner", "O tenant precisa de ao menos um proprietário ativo")


def update_member(ctx: RequestContext, membership_id: uuid.UUID, *, role_code: str | None,
                  status: str | None) -> None:
    m, current_role = _load_member(ctx, membership_id)
    if m.user_id == ctx.principal.user_id:
        raise forbidden("self_management", "Você não pode alterar o próprio acesso")
    ensure_can_manage(ctx.principal, current_role.rank)

    changes: dict[str, str] = {}
    if role_code is not None and role_code != current_role.code:
        new_role = get_role(ctx.session, role_code)
        ensure_can_assign(ctx.principal, new_role)
        if current_role.code == "owner":
            _ensure_other_owner(ctx, m)
        m.role_id = new_role.id
        changes["role"] = f"{current_role.code}->{role_code}"
    if status is not None and status != m.status:
        if status == "disabled" and current_role.code == "owner":
            _ensure_other_owner(ctx, m)
        if status == "active":
            ensure_user_slot(ctx.session)
        m.status = status
        changes["status"] = status
        if status == "disabled":
            revoke_user_sessions(ctx.session, m.user_id)
    if changes:
        _audit(ctx, "member.updated", "membership", m.id, changes)
    ctx.session.commit()


def remove_member(ctx: RequestContext, membership_id: uuid.UUID) -> None:
    m, role = _load_member(ctx, membership_id)
    if m.user_id == ctx.principal.user_id:
        raise forbidden("self_management", "Você não pode remover a si mesmo")
    ensure_can_manage(ctx.principal, role.rank)
    if role.code == "owner":
        _ensure_other_owner(ctx, m)
    revoke_user_sessions(ctx.session, m.user_id)
    ctx.session.delete(m)
    _audit(ctx, "member.removed", "membership", m.id, {"role": role.code})
    ctx.session.commit()


# ---------------------------------------------------------------- convites


def create_invitation(ctx: RequestContext, *, email: str, role_code: str) -> tuple[Invitation, str]:
    role = get_role(ctx.session, role_code)
    ensure_can_assign(ctx.principal, role)
    tid = ctx.principal.tenant_id

    already = ctx.session.scalar(
        select(TenantMembership.id).join(User, User.id == TenantMembership.user_id)
        .where(TenantMembership.tenant_id == tid, User.email == email)
    )
    if already is not None:
        raise conflict("already_member", "Este e-mail já é membro do tenant")

    # Reenviar convite substitui o pendente anterior (o token antigo deixa de valer).
    for old in ctx.session.scalars(
        select(Invitation).where(Invitation.email == email, Invitation.accepted_at.is_(None),
                                 Invitation.revoked_at.is_(None)).with_for_update()
    ):
        old.revoked_at = _now()
    ctx.session.flush()
    ensure_user_slot(ctx.session)

    raw = new_opaque_token(INVITE_PREFIX, tid)
    inv = Invitation(
        id=uuid.uuid4(), tenant_id=tid, email=email, role_id=role.id,
        token_hash=hash_token(raw), invited_by=ctx.principal.user_id,
        expires_at=_now() + timedelta(hours=get_settings().invitation_ttl_hours),
    )
    ctx.session.add(inv)
    try:
        ctx.session.flush()
    except IntegrityError as exc:
        ctx.session.rollback()
        raise conflict("invitation_pending", "Já existe um convite pendente para este e-mail") \
            from exc
    _audit(ctx, "invitation.created", "invitation", inv.id, {"role": role_code})
    ctx.session.commit()
    return inv, raw


def list_invitations(ctx: RequestContext) -> list[dict]:
    rows = ctx.session.execute(
        select(Invitation.id, Invitation.email, Invitation.expires_at, Invitation.created_at,
               Role.code.label("role"))
        .join(Role, Role.id == Invitation.role_id)
        .where(Invitation.accepted_at.is_(None), Invitation.revoked_at.is_(None),
               Invitation.expires_at > func.now())
        .order_by(Invitation.created_at.desc())
    ).mappings().all()
    return [dict(r) for r in rows]


def revoke_invitation(ctx: RequestContext, invitation_id: uuid.UUID) -> None:
    inv = ctx.session.get(Invitation, invitation_id, with_for_update=True)
    if inv is None or inv.accepted_at is not None or inv.revoked_at is not None:
        raise not_found("Convite não encontrado ou já encerrado")
    inv.revoked_at = _now()
    _audit(ctx, "invitation.revoked", "invitation", inv.id)
    ctx.session.commit()


# ---------------------------------------------------------------- tokens de serviço


def create_service_token(ctx: RequestContext, *, name: str, role_code: str,
                         expires_in_days: int | None) -> tuple[ServiceToken, str]:
    role = get_role(ctx.session, role_code)
    if role.code == "owner":
        raise forbidden("role_not_assignable", "Tokens de serviço não podem ter papel owner")
    ensure_can_assign(ctx.principal, role)
    ensure_service_token_slot(ctx.session)
    raw = new_opaque_token(SERVICE_PREFIX, ctx.principal.tenant_id)
    tok = ServiceToken(
        id=uuid.uuid4(), tenant_id=ctx.principal.tenant_id, name=name,
        token_prefix=token_display_prefix(raw), token_hash=hash_token(raw), role_id=role.id,
        created_by=ctx.principal.user_id,
        expires_at=_now() + timedelta(days=expires_in_days) if expires_in_days else None,
    )
    ctx.session.add(tok)
    _audit(ctx, "service_token.created", "service_token", tok.id,
           {"name": name, "role": role_code})
    ctx.session.commit()
    return tok, raw


def list_service_tokens(ctx: RequestContext) -> list[dict]:
    rows = ctx.session.execute(
        select(ServiceToken.id, ServiceToken.name, ServiceToken.token_prefix,
               ServiceToken.created_at, ServiceToken.expires_at, ServiceToken.last_used_at,
               ServiceToken.revoked_at, Role.code.label("role"))
        .join(Role, Role.id == ServiceToken.role_id)
        .order_by(ServiceToken.revoked_at.is_not(None), ServiceToken.created_at.desc())
    ).mappings().all()
    return [dict(r) for r in rows]


def revoke_service_token(ctx: RequestContext, token_id: uuid.UUID) -> None:
    tok = ctx.session.get(ServiceToken, token_id, with_for_update=True)
    if tok is None or tok.revoked_at is not None:
        raise not_found("Token não encontrado ou já revogado")
    tok.revoked_at = _now()
    _audit(ctx, "service_token.revoked", "service_token", tok.id)
    ctx.session.commit()

