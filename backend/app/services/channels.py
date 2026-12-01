"""Canais de envio do tenant: Telegram (oficial) e WhatsApp por QR (não oficial, opt-in)."""

import json
import uuid
from datetime import UTC, datetime
from decimal import Decimal

from sqlalchemy import select
from sqlalchemy.exc import IntegrityError

from app.api.deps import RequestContext
from app.api.errors import ApiError, conflict, not_found
from app.core.crypto import CryptoNotConfiguredError, get_keyring
from app.integrations.channels.base import ChannelError
from app.integrations.channels.telegram import TelegramClient
from app.integrations.channels.whatsapp_web import WhatsAppWebClient
from app.models import Channel, ChannelDestination
from app.services import audit

WHATSAPP_RISK_TEXT = (
    "Entendo que o envio por WhatsApp via QR code usa automação NÃO oficial do WhatsApp Web, "
    "viola os Termos de Serviço do WhatsApp e pode resultar no banimento permanente do número. "
    "Assumo esse risco e só enviarei para grupos meus ou em que tenho autorização."
)


def _aad(channel: Channel) -> str:
    return f"channels:credentials:{channel.id}"


def _audit(ctx: RequestContext, action: str, channel: Channel, details: dict | None = None):
    p = ctx.principal
    audit.record(ctx.session, action=action, actor_type=p.kind, actor_id=p.actor_id,
                 tenant_id=p.tenant_id, entity_type="channel", entity_id=channel.id,
                 details={"type": channel.type, **(details or {})}, ip_hash=ctx.meta.ip_hash,
                 request_id=ctx.meta.request_id)


def _flush(ctx: RequestContext, code: str, msg: str) -> None:
    try:
        ctx.session.flush()
    except IntegrityError as exc:
        ctx.session.rollback()
        raise conflict(code, msg) from exc


def _channel_error(exc: ChannelError, status: int = 502) -> ApiError:
    return ApiError(status, exc.code, str(exc))


def get_channel(ctx: RequestContext, channel_id: uuid.UUID) -> Channel:
    ch = ctx.session.get(Channel, channel_id)
    if ch is None:
        raise not_found("Canal não encontrado")
    return ch


# ---------------------------------------------------------------- clientes


def telegram_client(channel: Channel) -> TelegramClient:
    if channel.credentials_enc is None:
        raise ChannelError("not_configured", "Canal sem token do bot")
    token = json.loads(get_keyring().decrypt(channel.credentials_enc, _aad(channel)))["token"]
    return TelegramClient(token)


def whatsapp_client(channel: Channel) -> WhatsAppWebClient:
    return WhatsAppWebClient(str(channel.id))


# ---------------------------------------------------------------- Telegram


def create_telegram(ctx: RequestContext, *, name: str, bot_token: str) -> Channel:
    try:
        me = TelegramClient(bot_token).get_me()
    except ChannelError as exc:
        raise _channel_error(exc, 422) from exc
    ch = Channel(id=uuid.uuid4(), tenant_id=ctx.principal.tenant_id, type="telegram", name=name,
                 status="active", external_id=f"@{me.get('username')}" if me.get("username") else None)
    try:
        keyring = get_keyring()
    except CryptoNotConfiguredError as exc:
        raise ApiError(503, "crypto_not_configured",
                       "Criptografia de credenciais não configurada no servidor") from exc
    ch.credentials_enc = keyring.encrypt(json.dumps({"token": bot_token}).encode(), _aad(ch))
    ch.credentials_key_version = keyring.active_version
    ctx.session.add(ch)
    _flush(ctx, "name_taken", "Já existe um canal com este nome")
    _audit(ctx, "channel.created", ch, {"bot": ch.external_id})
    ctx.session.commit()
    return ch


# ---------------------------------------------------------------- WhatsApp (QR, não oficial)


def create_whatsapp(ctx: RequestContext, *, name: str, risk_acknowledgement: str) -> Channel:
    if risk_acknowledgement.strip() != WHATSAPP_RISK_TEXT:
        raise ApiError(422, "risk_not_acknowledged",
                       "É preciso aceitar o termo de risco do WhatsApp não oficial")
    ch = Channel(id=uuid.uuid4(), tenant_id=ctx.principal.tenant_id, type="whatsapp_web",
                 name=name, status="pending_authorization",
                 status_detail="Escaneie o QR code com o WhatsApp do número que vai enviar",
                 risk_acknowledged_at=datetime.now(UTC),
                 risk_acknowledged_by=ctx.principal.user_id)
    ctx.session.add(ch)
    _flush(ctx, "name_taken", "Já existe um canal com este nome")
    _audit(ctx, "channel.created", ch, {"risk_acknowledged": True})
    ctx.session.commit()
    try:
        whatsapp_client(ch).connect()
    except ChannelError as exc:
        ch.status, ch.status_detail = "error", str(exc)
        ctx.session.commit()
    return ch


def whatsapp_status(ctx: RequestContext, channel_id: uuid.UUID, *, connect: bool = False) -> dict:
    ch = get_channel(ctx, channel_id)
    if ch.type != "whatsapp_web":
        raise ApiError(422, "wrong_channel_type", "Operação só para canais WhatsApp")
    client = whatsapp_client(ch)
    try:
        if connect:
            client.connect()
        st = client.status()
    except ChannelError as exc:
        raise _channel_error(exc, 503) from exc
    state = st.get("state")
    new_status = {"connected": "active", "waiting_qr": "pending_authorization",
                  "connecting": "pending_authorization"}.get(state, "error")
    if state == "disconnected":
        new_status = "pending_authorization"
    detail = {"connected": None, "waiting_qr": "Escaneie o QR code",
              "connecting": "Conectando…",
              "disconnected": "Desconectado: gere um novo QR code"}.get(state, "Estado desconhecido")
    if (ch.status, ch.status_detail, ch.external_id) != (new_status, detail,
                                                         st.get("number") or ch.external_id):
        ch.status, ch.status_detail = new_status, detail
        if st.get("number"):
            ch.external_id = st["number"]
        ctx.session.commit()
    return {"state": state, "qr": st.get("qr"), "number": st.get("number"), "status": ch.status}


def whatsapp_groups(ctx: RequestContext, channel_id: uuid.UUID, refresh: bool) -> list[dict]:
    ch = get_channel(ctx, channel_id)
    if ch.type != "whatsapp_web":
        raise ApiError(422, "wrong_channel_type", "Operação só para canais WhatsApp")
    try:
        return whatsapp_client(ch).groups(refresh)
    except ChannelError as exc:
        raise _channel_error(exc, 503) from exc


# ---------------------------------------------------------------- comum


def delete_channel(ctx: RequestContext, channel_id: uuid.UUID) -> None:
    ch = get_channel(ctx, channel_id)
    if ch.type == "whatsapp_web":
        try:
            whatsapp_client(ch).logout()
        except ChannelError:
            pass  # serviço fora do ar: a sessão expira; o canal sai mesmo assim
    _audit(ctx, "channel.deleted", ch, {"name": ch.name})
    ctx.session.delete(ch)
    ctx.session.commit()


def add_destination(ctx: RequestContext, channel_id: uuid.UUID, *, external_id: str,
                    name: str | None) -> ChannelDestination:
    ch = get_channel(ctx, channel_id)
    if ch.type == "telegram":
        try:
            chat = telegram_client(ch).get_chat(external_id)
        except ChannelError as exc:
            raise ApiError(422, exc.code,
                           f"O bot não consegue acessar este chat: {exc}. Adicione o bot ao "
                           "grupo/canal (em canais, como administrador).") from exc
        name = name or chat.get("title") or chat.get("username") or external_id
        external_id = str(chat.get("id", external_id))
    else:
        if not external_id.endswith("@g.us"):
            raise ApiError(422, "invalid_group", "Escolha um grupo da lista do WhatsApp")
        groups = {g["jid"]: g for g in whatsapp_groups(ctx, channel_id, False)}
        if external_id not in groups:
            raise ApiError(422, "group_not_found", "Este número não participa deste grupo")
        name = name or groups[external_id].get("name") or external_id
    dest = ChannelDestination(id=uuid.uuid4(), tenant_id=ch.tenant_id, channel_id=ch.id,
                              external_id=external_id, name=str(name)[:120])
    ctx.session.add(dest)
    _flush(ctx, "destination_exists", "Este destino já está cadastrado no canal")
    _audit(ctx, "channel.destination_added", ch, {"destination": dest.name})
    ctx.session.commit()
    return dest


def update_destination(ctx: RequestContext, dest_id: uuid.UUID, **fields) -> ChannelDestination:
    dest = ctx.session.get(ChannelDestination, dest_id, with_for_update=True)
    if dest is None:
        raise not_found("Destino não encontrado")
    for k, v in fields.items():
        if k == "max_price" and v is not None:
            v = Decimal(str(v))
        setattr(dest, k, v)
    ctx.session.commit()
    return dest


def delete_destination(ctx: RequestContext, dest_id: uuid.UUID) -> None:
    dest = ctx.session.get(ChannelDestination, dest_id)
    if dest is None:
        raise not_found("Destino não encontrado")
    ctx.session.delete(dest)
    ctx.session.commit()


def list_channels(ctx: RequestContext) -> list[tuple[Channel, list[ChannelDestination]]]:
    chans = ctx.session.scalars(select(Channel).order_by(Channel.created_at)).all()
    dests = ctx.session.scalars(select(ChannelDestination).order_by(ChannelDestination.name)).all()
    by: dict[uuid.UUID, list[ChannelDestination]] = {}
    for d in dests:
        by.setdefault(d.channel_id, []).append(d)
    return [(c, by.get(c.id, [])) for c in chans]
