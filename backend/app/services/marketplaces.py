"""Contas de marketplace do tenant: cadastro, credenciais cifradas, teste e OAuth do ML."""

import json
import secrets
import uuid
from datetime import UTC, datetime

import redis
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError

from app.api.deps import RequestContext, RequestMeta
from app.api.errors import ApiError, conflict, not_found
from app.core.config import get_settings
from app.core.crypto import CryptoNotConfiguredError
from app.core.ratelimit import get_redis
from app.db.session import TenantSession
from app.integrations.marketplaces import mercadolivre, registry
from app.integrations.marketplaces.amazon import AmazonCredentials, reset_token_cache
from app.integrations.marketplaces.base import (
    IntegrationStatus,
    MarketplaceError,
    NotConfiguredError,
)
from app.models import MarketplaceAccount
from app.services import audit

OAUTH_STATE_TTL = 600


def _now() -> datetime:
    return datetime.now(UTC)


def _audit(ctx: RequestContext, action: str, account: MarketplaceAccount,
           details: dict | None = None) -> None:
    p = ctx.principal
    audit.record(ctx.session, action=action, actor_type=p.kind, actor_id=p.actor_id,
                 tenant_id=p.tenant_id, entity_type="marketplace_account", entity_id=account.id,
                 details={"marketplace": account.marketplace, **(details or {})},
                 ip_hash=ctx.meta.ip_hash, request_id=ctx.meta.request_id)


def _crypto_error(exc: CryptoNotConfiguredError) -> ApiError:
    return ApiError(503, "crypto_not_configured",
                    "Criptografia de credenciais não configurada no servidor "
                    "(CREDENTIALS_ENCRYPTION_KEYS). Fale com o administrador.")


def get_account(ctx: RequestContext, account_id: uuid.UUID, *, lock: bool = False
                ) -> MarketplaceAccount:
    acc = ctx.session.get(MarketplaceAccount, account_id, with_for_update=lock)
    if acc is None:
        raise not_found("Conta de marketplace não encontrada")
    return acc


def list_accounts(ctx: RequestContext) -> list[MarketplaceAccount]:
    return list(ctx.session.scalars(
        select(MarketplaceAccount).order_by(MarketplaceAccount.marketplace,
                                            MarketplaceAccount.label)))


def _flush_unique(ctx: RequestContext) -> None:
    try:
        ctx.session.flush()
    except IntegrityError as exc:
        ctx.session.rollback()
        raise conflict("label_taken", "Já existe uma conta com este nome neste marketplace") \
            from exc


# ---------------------------------------------------------------- Amazon


def create_amazon(ctx: RequestContext, *, label: str, partner_tag: str,
                  credentials: AmazonCredentials) -> MarketplaceAccount:
    acc = MarketplaceAccount(id=uuid.uuid4(), tenant_id=ctx.principal.tenant_id,
                             marketplace="amazon", label=label, affiliate_tag=partner_tag,
                             status=IntegrationStatus.UNVERIFIED.value,
                             status_detail="Credenciais salvas; ainda não testadas")
    try:
        registry.store_credentials(acc, credentials)
    except CryptoNotConfiguredError as exc:
        raise _crypto_error(exc) from exc
    ctx.session.add(acc)
    _flush_unique(ctx)
    _audit(ctx, "marketplace_account.created", acc)
    ctx.session.commit()
    return acc


def update_amazon(ctx: RequestContext, account_id: uuid.UUID, *, label: str | None,
                  partner_tag: str | None, credentials: AmazonCredentials | None
                  ) -> MarketplaceAccount:
    acc = get_account(ctx, account_id, lock=True)
    if acc.marketplace != "amazon":
        raise ApiError(422, "wrong_marketplace", "Esta operação é só para contas Amazon")
    changed = []
    if label and label != acc.label:
        acc.label = label
        changed.append("label")
    if partner_tag and partner_tag != acc.affiliate_tag:
        acc.affiliate_tag = partner_tag
        changed.append("partner_tag")
    if credentials is not None:
        try:
            registry.store_credentials(acc, credentials)
        except CryptoNotConfiguredError as exc:
            raise _crypto_error(exc) from exc
        reset_token_cache()
        changed.append("credentials")
    if changed:
        if {"credentials", "partner_tag"} & set(changed):
            acc.status = IntegrationStatus.UNVERIFIED.value
            acc.status_detail = "Configuração alterada; ainda não testada"
        _flush_unique(ctx)
        _audit(ctx, "marketplace_account.updated", acc, {"fields": ",".join(changed)})
        ctx.session.commit()
    return acc


# ---------------------------------------------------------------- Mercado Livre


def create_mercadolivre(ctx: RequestContext, *, label: str) -> MarketplaceAccount:
    configured = get_settings().mercadolivre_configured
    acc = MarketplaceAccount(
        id=uuid.uuid4(), tenant_id=ctx.principal.tenant_id, marketplace="mercadolivre",
        label=label,
        status=(IntegrationStatus.PENDING_AUTHORIZATION if configured
                else IntegrationStatus.NOT_CONFIGURED).value,
        status_detail=("Autorize o acesso à sua conta do Mercado Livre" if configured
                       else "O app do Mercado Livre da plataforma ainda não foi configurado"),
    )
    ctx.session.add(acc)
    _flush_unique(ctx)
    _audit(ctx, "marketplace_account.created", acc)
    ctx.session.commit()
    return acc


def start_mercadolivre_oauth(ctx: RequestContext, account_id: uuid.UUID) -> str:
    acc = get_account(ctx, account_id)
    if acc.marketplace != "mercadolivre":
        raise ApiError(422, "wrong_marketplace", "Esta operação é só para contas Mercado Livre")
    state = secrets.token_urlsafe(32)
    try:
        url = mercadolivre.authorization_url(state)
    except NotConfiguredError as exc:
        raise ApiError(409, "integration_not_configured", str(exc)) from exc
    payload = {"tenant_id": str(acc.tenant_id), "account_id": str(acc.id),
               "actor_id": str(ctx.principal.actor_id), "actor_type": ctx.principal.kind}
    try:
        get_redis().set(f"oauth:ml:{state}", json.dumps(payload), ex=OAUTH_STATE_TTL)
    except redis.RedisError as exc:
        raise ApiError(503, "temporarily_unavailable",
                       "Serviço temporariamente indisponível. Tente novamente.") from exc
    return url


def finish_mercadolivre_oauth(session: TenantSession, *, state: str | None, code: str | None,
                              error: str | None, meta: RequestMeta) -> str:
    """Callback público do OAuth. Devolve a URL do frontend para redirecionar."""
    base = get_settings().app_public_url.rstrip("/") + "/marketplaces"
    if not state:
        return f"{base}?erro=estado_invalido"
    try:
        raw = get_redis().getdel(f"oauth:ml:{state}")  # uso único
    except redis.RedisError:
        return f"{base}?erro=indisponivel"
    if not raw:
        return f"{base}?erro=estado_invalido"
    data = json.loads(raw)
    tenant_id, account_id = uuid.UUID(data["tenant_id"]), uuid.UUID(data["account_id"])
    session.set_context(tenant_id=tenant_id)
    acc = session.get(MarketplaceAccount, account_id, with_for_update=True)
    if acc is None:
        return f"{base}?erro=conta_removida"
    if error or not code:
        acc.status_detail = "Autorização negada ou cancelada no Mercado Livre"
        session.commit()
        return f"{base}?erro=autorizacao_negada"
    try:
        tokens = mercadolivre.exchange_code(code)
        registry.store_credentials(acc, tokens)
    except (MarketplaceError, CryptoNotConfiguredError) as exc:
        acc.status = IntegrationStatus.ERROR.value
        acc.status_detail = f"Falha ao concluir a autorização: {exc}"
        session.commit()
        return f"{base}?erro=troca_de_codigo"
    acc.external_account_id = tokens.user_id or None
    acc.token_expires_at = tokens.expires_at
    acc.status = IntegrationStatus.ACTIVE.value
    acc.status_detail = None
    acc.last_checked_at = _now()
    audit.record(session, action="marketplace_account.authorized",
                 actor_type=data.get("actor_type", "user"),
                 actor_id=uuid.UUID(data["actor_id"]) if data.get("actor_id") else None,
                 tenant_id=tenant_id, entity_type="marketplace_account", entity_id=acc.id,
                 details={"marketplace": "mercadolivre"}, ip_hash=meta.ip_hash,
                 request_id=meta.request_id)
    session.commit()
    return f"{base}?conectado={acc.id}"


# ---------------------------------------------------------------- comum


def check_account(ctx: RequestContext, account_id: uuid.UUID) -> MarketplaceAccount:
    acc = get_account(ctx, account_id, lock=True)
    try:
        client = registry.build_client(acc, on_tokens_refreshed=lambda t: _persist(ctx, acc, t))
        client.check()
    except CryptoNotConfiguredError as exc:
        raise _crypto_error(exc) from exc
    except MarketplaceError as exc:
        if exc.account_status is not None:
            acc.status = exc.account_status.value
        acc.status_detail = str(exc)
        acc.last_checked_at = _now()
        _audit(ctx, "marketplace_account.check_failed", acc, {"code": exc.code})
        ctx.session.commit()
        return acc
    acc.status = IntegrationStatus.ACTIVE.value
    acc.status_detail = None
    acc.last_checked_at = _now()
    _audit(ctx, "marketplace_account.checked", acc)
    ctx.session.commit()
    return acc


def _persist(ctx: RequestContext, acc: MarketplaceAccount,
             tokens: mercadolivre.MercadoLivreTokens) -> None:
    registry.store_credentials(acc, tokens)
    acc.token_expires_at = tokens.expires_at
    ctx.session.commit()


def set_affiliate_tag(ctx: RequestContext, account_id: uuid.UUID, value: str
                      ) -> MarketplaceAccount:
    from app.services.affiliate_links import AffiliateTagError, normalize_tag

    acc = get_account(ctx, account_id, lock=True)
    try:
        tag = normalize_tag(acc.marketplace, value)
    except AffiliateTagError as exc:
        raise ApiError(422, "invalid_affiliate_tag", str(exc)) from exc
    old = acc.affiliate_tag
    acc.affiliate_tag = tag
    _audit(ctx, "marketplace_account.tag_updated", acc, {"tag": f"{old}->{tag}"})
    ctx.session.commit()
    return acc


def delete_account(ctx: RequestContext, account_id: uuid.UUID) -> None:
    acc = get_account(ctx, account_id, lock=True)
    _audit(ctx, "marketplace_account.deleted", acc, {"label": acc.label})
    ctx.session.delete(acc)  # buscas caem em cascata; ofertas ficam (conta = NULL)
    ctx.session.commit()


def has_credentials(acc: MarketplaceAccount) -> bool:
    return acc.credentials_enc is not None
