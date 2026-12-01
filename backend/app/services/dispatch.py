"""Motor de distribuição: portão de validação, travas, modo teste, envio e piloto automático.

Ordem de checagem de cada envio (oferta → destino):
1. Validade da oferta (NUNCA ignorável): preço presente, confirmado e recente; em estoque;
   link oficial com a NOSSA tag; canal e destino ativos.
2. Repetição: a mesma oferta no mesmo destino dentro de `repeat_after_days` (ignorável no manual).
3. Travas do canal (ignoráveis só no envio manual, por decisão explícita):
   janela de horário, limite diário e intervalo mínimo.
4. Modo teste: registra como "simulated" e não envia nada.

Inspirado no pega-oferta (MIT): travas por canal, modo teste que simula o caminho real
inteiro, regras por grupo.
"""

import logging
import uuid
from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, datetime, time, timedelta
from zoneinfo import ZoneInfo

import redis
from sqlalchemy import and_, func, or_, select
from sqlalchemy.exc import IntegrityError

from app.core.config import get_settings
from app.core.ratelimit import get_redis
from app.db.session import TenantSession
from app.integrations.channels.base import ChannelError, SendResult
from app.models import (
    Channel,
    ChannelDestination,
    DispatchSettings,
    MarketplaceAccount,
    Offer,
    Publication,
)
from app.services import affiliate_links, messages, pricing

logger = logging.getLogger(__name__)
SENT = ("sent", "simulated")


# ---------------------------------------------------------------- configurações


def get_settings_row(session: TenantSession, tenant_id: uuid.UUID) -> DispatchSettings:
    row = session.get(DispatchSettings, tenant_id)
    if row is None:
        row = DispatchSettings(tenant_id=tenant_id, message_template=messages.DEFAULT_TEMPLATE,
                               test_mode=True, window_start=time(8), window_end=time(22),
                               timezone="America/Sao_Paulo", daily_limit=30,
                               min_interval_seconds=180, repeat_after_days=7)
        session.add(row)
        session.flush()
    return row


# ---------------------------------------------------------------- envio (injeção para testes)

Sender = Callable[[Channel, ChannelDestination, str, str | None], SendResult]
_sender_override: Sender | None = None


def set_sender_override(fn: Sender | None) -> None:
    global _sender_override
    _sender_override = fn


def _send(channel: Channel, dest: ChannelDestination, text: str, image: str | None) -> SendResult:
    if _sender_override is not None:
        return _sender_override(channel, dest, text, image)
    from app.services import channels as channel_service  # evita import circular

    if channel.type == "telegram":
        return channel_service.telegram_client(channel).send(
            dest.external_id, messages.to_telegram_html(text), image)
    if channel.type == "whatsapp_web":
        return channel_service.whatsapp_client(channel).send(dest.external_id, text, image)
    raise ChannelError("unsupported_channel", f"Canal não suportado: {channel.type}")


# ---------------------------------------------------------------- portão


@dataclass
class Prepared:
    ok: bool
    code: str | None = None
    detail: str | None = None
    text: str | None = None
    link: str | None = None


def _tag_for(session: TenantSession, offer: Offer) -> str | None:
    if offer.marketplace_account_id:
        acc = session.get(MarketplaceAccount, offer.marketplace_account_id)
        if acc and acc.affiliate_tag:
            return acc.affiliate_tag
    return session.scalar(
        select(MarketplaceAccount.affiliate_tag)
        .where(MarketplaceAccount.marketplace == offer.marketplace,
               MarketplaceAccount.affiliate_tag.is_not(None))
        .order_by(MarketplaceAccount.created_at).limit(1))


def prepare(session: TenantSession, offer: Offer, settings: DispatchSettings,
            now: datetime) -> Prepared:
    """Valida a oferta e monta mensagem e link. Independe de canal/destino."""
    cfg = get_settings()
    if offer.current_price is None:
        return Prepared(False, "no_price", "Oferta sem preço")
    if offer.availability != "in_stock":
        return Prepared(False, "unavailable", "Produto indisponível ou com estoque desconhecido")
    if offer.price_status == "needs_review":
        return Prepared(False, "price_needs_review",
                        "Variação brusca de preço aguardando confirmação")
    if not pricing.is_fresh(offer.price_checked_at, now, cfg.price_max_age_minutes):
        return Prepared(False, "price_stale",
                        f"Preço verificado há mais de {cfg.price_max_age_minutes} min: "
                        "atualize antes de divulgar")
    tag = _tag_for(session, offer)
    try:
        link = affiliate_links.build_link(marketplace=offer.marketplace,
                                          external_id=offer.external_id,
                                          product_url=offer.product_url, tag=tag)
    except affiliate_links.AffiliateTagError as exc:
        return Prepared(False, "missing_affiliate_tag", str(exc))
    if not tag or not affiliate_links.has_own_tag(offer.marketplace, link, tag):
        return Prepared(False, "missing_affiliate_tag", "Link sem a sua tag de afiliado")
    facts = messages.OfferFacts(
        title=offer.title, marketplace=offer.marketplace, price=offer.current_price,
        currency=offer.currency, link=link, checked_at=offer.price_checked_at,  # type: ignore[arg-type]
        reference_price=offer.reference_price, discount_pct=offer.discount_pct,
        lowest_price_30d=offer.lowest_price_30d)
    text = messages.render(settings.message_template, facts, tz=settings.timezone)
    return Prepared(True, text=text, link=link)


# ---------------------------------------------------------------- travas


def _local(now: datetime, tz: str) -> datetime:
    return now.astimezone(ZoneInfo(tz))


def in_window(local_now: datetime, start: time, end: time) -> bool:
    """Janela de envio; aceita janela que vira a meia-noite (ex.: 18:00–02:00)."""
    t = local_now.time()
    if start == end:
        return True
    if start < end:
        return start <= t < end
    return t >= start or t < end


def _limit_block(session: TenantSession, channel: Channel, s: DispatchSettings,
                 now: datetime) -> tuple[str, str] | None:
    local = _local(now, s.timezone)
    if not in_window(local, s.window_start, s.window_end):
        return ("outside_window",
                f"Fora da janela de envio ({s.window_start:%H:%M}–{s.window_end:%H:%M})")
    midnight = local.replace(hour=0, minute=0, second=0, microsecond=0).astimezone(UTC)
    sent_today = session.scalar(
        select(func.count()).select_from(Publication)
        .where(Publication.channel_id == channel.id, Publication.status.in_(SENT),
               Publication.created_at >= midnight)) or 0
    if sent_today >= s.daily_limit:
        return ("daily_limit", f"Limite diário do canal atingido ({s.daily_limit})")
    last = session.scalar(
        select(func.max(Publication.created_at))
        .where(Publication.channel_id == channel.id, Publication.status.in_(SENT)))
    if last is not None and s.min_interval_seconds:
        wait = s.min_interval_seconds - (now - last).total_seconds()
        if wait > 0:
            return ("interval", f"Intervalo mínimo entre envios: aguarde {int(wait) + 1}s")
    return None


def _dedupe_key(offer: Offer, dest: ChannelDestination, settings: DispatchSettings,
                now: datetime) -> str:
    return f"{offer.id}:{dest.id}:{_local(now, settings.timezone).date().isoformat()}"


def _already_sent_today(session: TenantSession, offer: Offer, dest: ChannelDestination,
                        settings: DispatchSettings, now: datetime) -> bool:
    return session.scalar(
        select(Publication.id).where(Publication.dedupe_key == _dedupe_key(offer, dest, settings, now),
                                     Publication.status.in_(SENT)).limit(1)) is not None


def _recently_published(session: TenantSession, offer_id: uuid.UUID, dest_id: uuid.UUID,
                        days: int, now: datetime) -> bool:
    return session.scalar(
        select(Publication.id).where(
            Publication.offer_id == offer_id, Publication.destination_id == dest_id,
            Publication.status.in_(SENT), Publication.created_at >= now - timedelta(days=days),
        ).limit(1)) is not None


# ---------------------------------------------------------------- execução


@dataclass
class Outcome:
    destination_id: uuid.UUID
    status: str
    reason_code: str | None
    detail: str | None
    publication_id: uuid.UUID | None


def _record(session: TenantSession, *, offer: Offer, channel: Channel, dest: ChannelDestination,
            status: str, code: str | None, detail: str | None, text: str | None,
            link: str | None, ext_id: str | None, trigger: str, actor_id: uuid.UUID | None,
            now: datetime, settings: DispatchSettings) -> Outcome:
    # Só envios efetivos (sent/simulated) ocupam a chave única do dia; bloqueios e falhas não.
    key = (_dedupe_key(offer, dest, settings, now) if status in SENT
           else f"{offer.id}:{dest.id}:{uuid.uuid4()}")
    pub = Publication(
        id=uuid.uuid4(), tenant_id=offer.tenant_id, offer_id=offer.id, channel_id=channel.id,
        destination_id=dest.id, status=status, reason_code=code, detail=detail, message=text,
        link_url=link, price_at_send=offer.current_price, external_message_id=ext_id,
        dedupe_key=key, trigger=trigger, actor_id=actor_id, created_at=now)
    session.add(pub)
    try:
        session.flush()
    except IntegrityError:
        session.rollback()
        return Outcome(dest.id, "blocked", "duplicate",
                       "Esta oferta já foi enviada para este destino hoje", None)
    return Outcome(dest.id, status, code, detail, pub.id)


def _lock(channel_id: uuid.UUID) -> bool:
    try:
        return bool(get_redis().set(f"lock:dispatch:{channel_id}", b"1", nx=True, ex=120))
    except redis.RedisError:
        logger.error("trava de envio indisponível; envio adiado")
        return False


def _unlock(channel_id: uuid.UUID) -> None:
    try:
        get_redis().delete(f"lock:dispatch:{channel_id}")
    except redis.RedisError:
        pass


def dispatch_one(session: TenantSession, *, offer: Offer, dest: ChannelDestination,
                 trigger: str, actor_id: uuid.UUID | None, respect_limits: bool,
                 now: datetime | None = None) -> Outcome:
    now = now or datetime.now(UTC)
    settings = get_settings_row(session, offer.tenant_id)
    channel = session.get(Channel, dest.channel_id)
    assert channel is not None

    def blocked(code: str, detail: str, text=None, link=None) -> Outcome:
        out = _record(session, offer=offer, channel=channel, dest=dest, status="blocked",
                      code=code, detail=detail, text=text, link=link, ext_id=None,
                      trigger=trigger, actor_id=actor_id, now=now, settings=settings)
        session.commit()
        return out

    if channel.status != "active":
        return blocked("channel_inactive", "Canal não está conectado")
    if not dest.active:
        return blocked("destination_inactive", "Destino desativado")
    prep = prepare(session, offer, settings, now)
    if not prep.ok:
        return blocked(prep.code or "invalid", prep.detail or "Oferta inválida para envio")

    if not _lock(channel.id):
        return blocked("channel_busy", "Outro envio está em andamento neste canal; tente de novo")
    try:
        # Duplicidade do dia é checada ANTES de enviar e nunca é ignorável. A trava do canal
        # serializa envios do mesmo destino; o índice único segue como última barreira.
        if _already_sent_today(session, offer, dest, settings, now):
            return blocked("duplicate", "Esta oferta já foi enviada para este destino hoje",
                           prep.text, prep.link)
        if respect_limits:
            if _recently_published(session, offer.id, dest.id, settings.repeat_after_days, now):
                return blocked("recently_published",
                               f"Já enviada a este destino nos últimos "
                               f"{settings.repeat_after_days} dias", prep.text, prep.link)
            limit = _limit_block(session, channel, settings, now)
            if limit:
                return blocked(limit[0], limit[1], prep.text, prep.link)

        if settings.test_mode:
            out = _record(session, offer=offer, channel=channel, dest=dest, status="simulated",
                          code="test_mode", detail="Modo teste: nada foi enviado de verdade",
                          text=prep.text, link=prep.link, ext_id=None, trigger=trigger,
                          actor_id=actor_id, now=now, settings=settings)
            session.commit()
            return out

        try:
            result = _send(channel, dest, prep.text or "", offer.image_url)
        except ChannelError as exc:
            out = _record(session, offer=offer, channel=channel, dest=dest, status="failed",
                          code=exc.code, detail=str(exc), text=prep.text, link=prep.link,
                          ext_id=None, trigger=trigger, actor_id=actor_id, now=now,
                          settings=settings)
            if exc.code in ("telegram_unauthorized", "not_connected"):
                channel.status, channel.status_detail = "error", str(exc)
            session.commit()
            return out
        out = _record(session, offer=offer, channel=channel, dest=dest, status="sent", code=None,
                      detail=None, text=prep.text, link=prep.link,
                      ext_id=result.external_message_id, trigger=trigger, actor_id=actor_id,
                      now=now, settings=settings)
        session.commit()
        return out
    finally:
        _unlock(channel.id)


# ---------------------------------------------------------------- piloto automático (WF-06)


def candidates(session: TenantSession, dest: ChannelDestination, settings: DispatchSettings,
               now: datetime, limit: int) -> list[Offer]:
    cfg = get_settings()
    fresh_after = now - timedelta(minutes=cfg.price_max_age_minutes)
    recent = (select(Publication.offer_id)
              .where(Publication.destination_id == dest.id, Publication.status.in_(SENT),
                     Publication.created_at >= now - timedelta(days=settings.repeat_after_days)))
    q = (select(Offer)
         .where(Offer.availability == "in_stock", Offer.price_status == "confirmed",
                Offer.current_price.is_not(None), Offer.price_checked_at >= fresh_after,
                Offer.id.not_in(recent)))
    if dest.min_discount_pct is not None:
        q = q.where(Offer.discount_pct >= dest.min_discount_pct)
    if dest.max_price is not None:
        q = q.where(Offer.current_price <= dest.max_price)
    if dest.marketplaces:
        q = q.where(Offer.marketplace.in_(dest.marketplaces))
    if dest.keywords:
        q = q.where(or_(*[Offer.title.ilike(f"%{k}%") for k in dest.keywords]))
    q = q.order_by(Offer.discount_pct.desc().nulls_last(), Offer.price_checked_at.desc())
    return list(session.scalars(q.limit(limit)))


def run_autopilot(session: TenantSession, tenant_id: uuid.UUID) -> dict:
    lock_key = f"lock:autopilot:{tenant_id}"
    try:
        if not get_redis().set(lock_key, b"1", nx=True, ex=600):
            return {"status": "skipped", "reason": "already_running", "results": []}
    except redis.RedisError:
        return {"status": "skipped", "reason": "lock_unavailable", "results": []}
    try:
        now = datetime.now(UTC)
        settings = get_settings_row(session, tenant_id)
        session.commit()
        dests = session.scalars(
            select(ChannelDestination).join(Channel, Channel.id == ChannelDestination.channel_id)
            .where(and_(ChannelDestination.active.is_(True),
                        ChannelDestination.auto_enabled.is_(True), Channel.status == "active"))
        ).all()
        results = []
        for dest in dests:
            channel = session.get(Channel, dest.channel_id)
            block = _limit_block(session, channel, settings, now) if channel else None
            if block:
                results.append({"destination_id": str(dest.id), "status": "waiting",
                                "reason_code": block[0]})
                continue
            sent = 0
            for offer in candidates(session, dest, settings, now, limit=dest.posts_per_run * 5):
                out = dispatch_one(session, offer=offer, dest=dest, trigger="schedule",
                                   actor_id=None, respect_limits=True, now=now)
                results.append({"destination_id": str(dest.id), "offer_id": str(offer.id),
                                "status": out.status, "reason_code": out.reason_code})
                if out.status in SENT:
                    sent += 1
                if sent >= dest.posts_per_run or out.reason_code in (
                        "outside_window", "daily_limit", "interval", "channel_busy"):
                    break
        return {"status": "ok", "results": results}
    finally:
        try:
            get_redis().delete(lock_key)
        except redis.RedisError:
            pass
