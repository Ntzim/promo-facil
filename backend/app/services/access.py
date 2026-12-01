"""Regras de hierarquia de papéis e limites de plano, compartilhadas pelos serviços."""

from typing import Any

from sqlalchemy import func, select

from app.api.deps import Principal
from app.api.errors import ApiError, forbidden
from app.db.session import TenantSession
from app.models import Invitation, Role, ServiceToken, Subscription, SubscriptionPlan
from app.models import TenantMembership as M


def get_role(session: TenantSession, code: str) -> Role:
    role = session.scalar(select(Role).where(Role.code == code))
    if role is None:
        raise ApiError(422, "invalid_role", f"Papel desconhecido: {code}")
    return role


def ensure_can_assign(actor: Principal, role: Role) -> None:
    """Owner atribui qualquer papel; demais só papéis abaixo do próprio."""
    if not (actor.is_owner or role.rank < actor.role_rank):
        raise forbidden("role_not_assignable", "Você não pode atribuir este papel")


def ensure_can_manage(actor: Principal, target_rank: int) -> None:
    """Owner gerencia qualquer um; demais só quem está abaixo na hierarquia."""
    if not (actor.is_owner or target_rank < actor.role_rank):
        raise forbidden("member_not_manageable", "Você não pode gerenciar este membro")


def plan_limits(session: TenantSession) -> dict[str, Any]:
    limits = session.scalar(
        select(SubscriptionPlan.limits)
        .join(Subscription, Subscription.plan_id == SubscriptionPlan.id)
        .where(Subscription.status != "cancelled")
    )
    return limits or {}


def _check(limit: Any, used: int, what: str) -> None:
    if limit is not None and used >= int(limit):
        raise forbidden("plan_limit_reached", f"Limite do plano atingido: {what} ({limit})")


def ensure_user_slot(session: TenantSession) -> None:
    """Membros ativos + convites pendentes não podem passar do limite do plano."""
    members = session.scalar(select(func.count()).select_from(M).where(M.status == "active"))
    pending = session.scalar(
        select(func.count())
        .select_from(Invitation)
        .where(Invitation.accepted_at.is_(None), Invitation.revoked_at.is_(None),
               Invitation.expires_at > func.now())
    )
    _check(plan_limits(session).get("users"), (members or 0) + (pending or 0), "usuários")


def ensure_service_token_slot(session: TenantSession) -> None:
    active = session.scalar(
        select(func.count()).select_from(ServiceToken).where(ServiceToken.revoked_at.is_(None))
    )
    _check(plan_limits(session).get("service_tokens"), active or 0, "tokens de serviço")
