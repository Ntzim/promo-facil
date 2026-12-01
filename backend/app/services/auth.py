"""Cadastro de tenant, login, refresh rotativo, logout e aceite de convite.

Refresh tokens são rotativos e agrupados por ``family_id``. Se um token já rotacionado
for reapresentado, a família inteira é revogada, porque isso indica roubo do token
(detecção de reuso, conforme o OAuth 2.0 Security BCP).
"""

import hashlib
import uuid
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta

from email_validator import EmailNotValidError, validate_email
from sqlalchemy import select, update
from sqlalchemy.exc import IntegrityError

from app.api.deps import RequestMeta
from app.api.errors import ApiError, conflict, forbidden, unauthorized
from app.core.config import get_settings
from app.core.ratelimit import RateLimiter, login_limiter
from app.core.security import (
    INVITE_PREFIX,
    REFRESH_PREFIX,
    create_access_token,
    hash_password,
    hash_token,
    new_opaque_token,
    parse_opaque_token,
    validate_password_policy,
    verify_password,
)
from app.db.session import TenantSession
from app.models import (
    Invitation,
    RefreshToken,
    Role,
    Subscription,
    SubscriptionPlan,
    Tenant,
    TenantMembership,
    User,
)
from app.services import audit


@dataclass(frozen=True)
class Session:
    access_token: str
    expires_in: int
    refresh_token: str
    user_id: uuid.UUID
    tenant_id: uuid.UUID


def _now() -> datetime:
    return datetime.now(UTC)


def _email_fingerprint(email: str) -> str:
    # Auditoria de falha de login sem guardar o e-mail em claro.
    return hashlib.sha256(email.strip().lower().encode()).hexdigest()[:16]


def _constraint(exc: IntegrityError) -> str | None:
    diag = getattr(exc.orig, "diag", None)
    return getattr(diag, "constraint_name", None)


def normalize_email(email: str) -> str:
    """Mesma regra do EmailStr da API: quem é criado pela CLI precisa conseguir logar."""
    try:
        return validate_email(email.strip(), check_deliverability=False).normalized
    except EmailNotValidError as exc:
        raise ApiError(422, "invalid_email", f"E-mail inválido: {exc}") from exc


def _policy_error(exc: ValueError) -> ApiError:
    return ApiError(422, "weak_password", str(exc))


def _issue_refresh(
    session: TenantSession, tenant_id: uuid.UUID, user_id: uuid.UUID, family_id: uuid.UUID
) -> tuple[str, RefreshToken]:
    raw = new_opaque_token(REFRESH_PREFIX, tenant_id)
    rt = RefreshToken(
        id=uuid.uuid4(),
        tenant_id=tenant_id,
        user_id=user_id,
        token_hash=hash_token(raw),
        family_id=family_id,
        expires_at=_now() + timedelta(days=get_settings().refresh_token_ttl_days),
    )
    session.add(rt)
    return raw, rt


def _new_session(session: TenantSession, tenant_id: uuid.UUID, user_id: uuid.UUID) -> Session:
    raw, _ = _issue_refresh(session, tenant_id, user_id, uuid.uuid4())
    access, ttl = create_access_token(user_id, tenant_id)
    return Session(access, ttl, raw, user_id, tenant_id)


def _revoke_family(session: TenantSession, family_id: uuid.UUID) -> None:
    session.execute(
        update(RefreshToken)
        .where(RefreshToken.family_id == family_id, RefreshToken.revoked_at.is_(None))
        .values(revoked_at=_now())
    )


def revoke_user_sessions(session: TenantSession, user_id: uuid.UUID) -> None:
    """Revoga todos os refresh tokens do usuário no tenant corrente."""
    session.execute(
        update(RefreshToken)
        .where(RefreshToken.user_id == user_id, RefreshToken.revoked_at.is_(None))
        .values(revoked_at=_now())
    )


# ---------------------------------------------------------------- cadastro


def register_tenant(
    session: TenantSession,
    *,
    tenant_name: str,
    slug: str,
    email: str,
    full_name: str,
    password: str,
    plan_code: str = "starter",
    meta: RequestMeta,
) -> tuple[Tenant, User]:
    email = normalize_email(email)
    try:
        validate_password_policy(password, email)
    except ValueError as exc:
        raise _policy_error(exc) from exc
    if session.scalar(select(User.id).where(User.email == email)) is not None:
        raise conflict("email_taken", "Já existe uma conta com este e-mail")

    plan = session.scalar(select(SubscriptionPlan).where(SubscriptionPlan.code == plan_code))
    if plan is None:
        raise ApiError(422, "invalid_plan", f"Plano desconhecido: {plan_code}")
    owner = session.scalar(select(Role).where(Role.code == "owner"))
    assert owner is not None, "seed de papéis ausente"

    tenant_id = uuid.uuid4()
    session.set_context(tenant_id=tenant_id)
    tenant = Tenant(id=tenant_id, name=tenant_name, slug=slug)
    user = User(id=uuid.uuid4(), email=email, full_name=full_name,
                password_hash=hash_password(password))
    session.add_all([tenant, user])
    try:
        session.flush()
    except IntegrityError as exc:
        session.rollback()
        if _constraint(exc) == "uq_tenants_slug":
            raise conflict("slug_taken", "Este identificador de tenant já está em uso") from exc
        raise conflict("email_taken", "Já existe uma conta com este e-mail") from exc

    session.set_context(user_id=user.id)
    session.add_all([
        TenantMembership(tenant_id=tenant_id, user_id=user.id, role_id=owner.id),
        Subscription(tenant_id=tenant_id, plan_id=plan.id, status="trialing"),
    ])
    audit.record(session, action="tenant.registered", actor_type="user", actor_id=user.id,
                 tenant_id=tenant_id, entity_type="tenant", entity_id=tenant_id,
                 details={"plan": plan_code}, ip_hash=meta.ip_hash, request_id=meta.request_id)
    session.commit()
    return tenant, user


# ---------------------------------------------------------------- login


def _ip_limiter() -> RateLimiter:
    s = get_settings()
    # Limite por IP mais folgado que por conta+IP (NAT/escritórios), mas barra varreduras.
    return RateLimiter("login_ip", s.login_max_attempts * 4, s.login_window_seconds)


def _email_limiter() -> RateLimiter:
    s = get_settings()
    # Só por conta: barra força bruta distribuída/IP forjado contra um mesmo usuário.
    return RateLimiter("login_email", s.login_max_attempts * 4, s.login_window_seconds)


def login(
    session: TenantSession,
    *,
    email: str,
    password: str,
    tenant_id: uuid.UUID | None,
    client_ip: str,
    meta: RequestMeta,
) -> Session:
    account_key = f"{email}|{client_ip}"
    acct_limiter, ip_limiter, email_limiter = login_limiter(), _ip_limiter(), _email_limiter()
    if (acct_limiter.is_blocked(account_key) or ip_limiter.is_blocked(client_ip)
            or email_limiter.is_blocked(email)):
        raise ApiError(429, "too_many_attempts",
                       "Muitas tentativas. Aguarde alguns minutos e tente novamente.")

    user = session.scalar(select(User).where(User.email == email))
    ok, needs_rehash = verify_password(user.password_hash if user else None, password)
    if not ok or user is None or user.status != "active":
        acct_limiter.hit(account_key)
        ip_limiter.hit(client_ip)
        email_limiter.hit(email)
        audit.record(session, action="auth.login_failed", actor_type="anonymous", tenant_id=None,
                     details={"email_fp": _email_fingerprint(email)},
                     ip_hash=meta.ip_hash, request_id=meta.request_id)
        session.commit()
        raise unauthorized("invalid_credentials", "E-mail ou senha inválidos")

    session.set_context(user_id=user.id)
    rows = session.execute(
        select(TenantMembership.tenant_id)
        .join(Tenant, Tenant.id == TenantMembership.tenant_id)
        .where(TenantMembership.user_id == user.id, TenantMembership.status == "active",
               Tenant.status == "active")
        .order_by(TenantMembership.created_at)
    ).scalars().all()
    if not rows or (tenant_id is not None and tenant_id not in rows):
        raise forbidden("no_active_membership", "Sua conta não tem acesso ativo a este tenant")
    chosen = tenant_id or rows[0]

    session.set_context(tenant_id=chosen)
    result = _new_session(session, chosen, user.id)
    user.last_login_at = _now()
    if needs_rehash:
        user.password_hash = hash_password(password)
    audit.record(session, action="auth.login_succeeded", actor_type="user", actor_id=user.id,
                 tenant_id=chosen, ip_hash=meta.ip_hash, request_id=meta.request_id)
    session.commit()
    acct_limiter.reset(account_key)
    return result


# ---------------------------------------------------------------- refresh / logout


def refresh(session: TenantSession, *, raw_token: str | None, meta: RequestMeta) -> Session:
    tenant_id = parse_opaque_token(raw_token, REFRESH_PREFIX)
    if tenant_id is None or raw_token is None:
        raise unauthorized("invalid_refresh", "Sessão inválida")
    session.set_context(tenant_id=tenant_id)
    rt = session.scalar(
        select(RefreshToken).where(RefreshToken.token_hash == hash_token(raw_token))
        .with_for_update()
    )
    if rt is None:
        raise unauthorized("invalid_refresh", "Sessão inválida")
    now = _now()
    if rt.revoked_at is not None:
        _revoke_family(session, rt.family_id)
        audit.record(session, action="auth.refresh_reuse_detected", actor_type="user",
                     actor_id=rt.user_id, tenant_id=tenant_id, entity_type="refresh_family",
                     entity_id=rt.family_id, ip_hash=meta.ip_hash, request_id=meta.request_id)
        session.commit()
        raise unauthorized("refresh_reused", "Sessão encerrada por segurança. Entre novamente.")
    if rt.expires_at <= now:
        raise unauthorized("refresh_expired", "Sessão expirada. Entre novamente.")

    session.set_context(user_id=rt.user_id)
    active = session.scalar(
        select(TenantMembership.id)
        .join(User, User.id == TenantMembership.user_id)
        .join(Tenant, Tenant.id == TenantMembership.tenant_id)
        # tenant_id explícito: a política de SELECT também expõe as associações do próprio
        # usuário em outros tenants (necessário no login), então não basta o RLS aqui.
        .where(TenantMembership.tenant_id == tenant_id, TenantMembership.user_id == rt.user_id,
               TenantMembership.status == "active", User.status == "active",
               Tenant.status == "active")
    )
    if active is None:
        _revoke_family(session, rt.family_id)
        session.commit()
        raise unauthorized("access_revoked", "Acesso a este tenant não está mais ativo")

    raw, new_rt = _issue_refresh(session, tenant_id, rt.user_id, rt.family_id)
    rt.revoked_at, rt.replaced_by_id = now, new_rt.id
    session.commit()
    access, ttl = create_access_token(rt.user_id, tenant_id)
    return Session(access, ttl, raw, rt.user_id, tenant_id)


def logout(session: TenantSession, *, raw_token: str | None, meta: RequestMeta) -> None:
    """Idempotente: token ausente ou inválido não gera erro."""
    tenant_id = parse_opaque_token(raw_token, REFRESH_PREFIX)
    if tenant_id is None or raw_token is None:
        return
    session.set_context(tenant_id=tenant_id)
    rt = session.scalar(
        select(RefreshToken).where(RefreshToken.token_hash == hash_token(raw_token))
    )
    if rt is None:
        return
    _revoke_family(session, rt.family_id)
    audit.record(session, action="auth.logout", actor_type="user", actor_id=rt.user_id,
                 tenant_id=tenant_id, ip_hash=meta.ip_hash, request_id=meta.request_id)
    session.commit()


# ---------------------------------------------------------------- convites


def accept_invitation(
    session: TenantSession, *, raw_token: str, full_name: str, password: str, meta: RequestMeta
) -> uuid.UUID:
    invalid = ApiError(400, "invalid_invitation", "Convite inválido, expirado ou já utilizado")
    tenant_id = parse_opaque_token(raw_token, INVITE_PREFIX)
    if tenant_id is None:
        raise invalid
    session.set_context(tenant_id=tenant_id)
    inv = session.scalar(
        select(Invitation).where(Invitation.token_hash == hash_token(raw_token)).with_for_update()
    )
    if inv is None or inv.accepted_at or inv.revoked_at or inv.expires_at <= _now():
        raise invalid
    tenant = session.get(Tenant, tenant_id)
    if tenant is None or tenant.status != "active":
        raise invalid

    user = session.scalar(select(User).where(User.email == inv.email))
    if user is not None:
        # Conta já existe (membro de outro tenant): exige a senha dela, não cria outra.
        ok, _ = verify_password(user.password_hash, password)
        if not ok or user.status != "active":
            raise unauthorized("invalid_credentials",
                               "Este e-mail já tem conta: informe a senha existente")
    else:
        try:
            validate_password_policy(password, inv.email)
        except ValueError as exc:
            raise _policy_error(exc) from exc
        user = User(id=uuid.uuid4(), email=inv.email, full_name=full_name,
                    password_hash=hash_password(password))
        session.add(user)
        session.flush()

    exists = session.scalar(
        select(TenantMembership.id).where(TenantMembership.user_id == user.id)
        .where(TenantMembership.tenant_id == tenant_id)
    )
    if exists is not None:
        raise conflict("already_member", "Este usuário já é membro do tenant")
    session.add(TenantMembership(tenant_id=tenant_id, user_id=user.id, role_id=inv.role_id))
    inv.accepted_at = _now()
    audit.record(session, action="invitation.accepted", actor_type="user", actor_id=user.id,
                 tenant_id=tenant_id, entity_type="invitation", entity_id=inv.id,
                 ip_hash=meta.ip_hash, request_id=meta.request_id)
    session.commit()
    return tenant_id
