"""Canais, destinos, configurações de envio, prévia, disparo e publicações."""

import uuid
from datetime import UTC, datetime, time
from decimal import Decimal
from typing import Annotated, Literal

from fastapi import APIRouter, Depends, Query, status
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import select

from app.api.deps import RequestContext, require_permission, require_user
from app.api.errors import ApiError, not_found
from app.models import ChannelDestination, Offer, Publication
from app.services import audit, channels, dispatch, messages

router = APIRouter(tags=["distribuição"])


def perm(*codes: str):
    return Annotated[RequestContext, Depends(require_permission(*codes))]


# ---------------------------------------------------------------- schemas


class DestinationOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    channel_id: uuid.UUID
    external_id: str
    name: str
    active: bool
    auto_enabled: bool
    min_discount_pct: Decimal | None
    max_price: Decimal | None
    marketplaces: list[str] | None
    keywords: list[str] | None
    posts_per_run: int


class ChannelOut(BaseModel):
    id: uuid.UUID
    type: str
    name: str
    status: str
    status_detail: str | None
    external_id: str | None
    unofficial: bool
    created_at: datetime
    destinations: list[DestinationOut]


def _channel_out(ch, dests) -> ChannelOut:
    return ChannelOut(id=ch.id, type=ch.type, name=ch.name, status=ch.status,
                      status_detail=ch.status_detail, external_id=ch.external_id,
                      unofficial=ch.type == "whatsapp_web", created_at=ch.created_at,
                      destinations=[DestinationOut.model_validate(d) for d in dests])


class TelegramIn(BaseModel):
    name: str = Field(min_length=2, max_length=60)
    bot_token: str = Field(pattern=r"^\d{5,15}:[A-Za-z0-9_-]{30,60}$")


class WhatsAppIn(BaseModel):
    name: str = Field(min_length=2, max_length=60)
    risk_acknowledgement: str = Field(max_length=1000)


class DestinationIn(BaseModel):
    external_id: str = Field(min_length=2, max_length=120)
    name: str | None = Field(default=None, max_length=120)


class DestinationPatch(BaseModel):
    name: str | None = Field(default=None, min_length=1, max_length=120)
    active: bool | None = None
    auto_enabled: bool | None = None
    min_discount_pct: Decimal | None = Field(default=None, ge=0, lt=100)
    max_price: Decimal | None = Field(default=None, gt=0)
    marketplaces: list[Literal["amazon", "mercadolivre"]] | None = None
    keywords: list[Annotated[str, Field(min_length=2, max_length=40)]] | None = Field(
        default=None, max_length=20)
    posts_per_run: int | None = Field(default=None, ge=1, le=10)


class SettingsIO(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    test_mode: bool
    window_start: time
    window_end: time
    timezone: Literal["America/Sao_Paulo", "America/Manaus", "America/Fortaleza",
                      "America/Recife", "America/Belem", "America/Cuiaba", "America/Porto_Velho",
                      "America/Rio_Branco", "America/Noronha"]
    daily_limit: int = Field(ge=1, le=1000)
    min_interval_seconds: int = Field(ge=0, le=86400)
    repeat_after_days: int = Field(ge=1, le=90)
    message_template: str = Field(min_length=10, max_length=2000)


class PublicationOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    offer_id: uuid.UUID | None
    channel_id: uuid.UUID | None
    destination_id: uuid.UUID | None
    status: str
    reason_code: str | None
    detail: str | None
    message: str | None
    link_url: str | None
    price_at_send: Decimal | None
    trigger: str
    created_at: datetime


class DispatchIn(BaseModel):
    offer_id: uuid.UUID
    destination_ids: list[uuid.UUID] = Field(min_length=1, max_length=50)
    # Envio manual pode passar por cima de janela/limite/intervalo/repetição (decisão sua).
    # A validade da oferta (preço, estoque, tag) nunca é ignorada.
    respect_limits: bool = True


class PreviewOut(BaseModel):
    ok: bool
    reason_code: str | None
    detail: str | None
    whatsapp: str | None
    telegram_html: str | None
    link: str | None
    test_mode: bool


# ---------------------------------------------------------------- canais


@router.get("/channels", response_model=list[ChannelOut])
def list_channels(ctx: perm("publications:read")):
    return [_channel_out(c, d) for c, d in channels.list_channels(ctx)]


@router.post("/channels/telegram", response_model=ChannelOut, status_code=status.HTTP_201_CREATED,
             dependencies=[Depends(require_user)])
def create_telegram(body: TelegramIn, ctx: perm("channels:manage")):
    return _channel_out(channels.create_telegram(ctx, name=body.name, bot_token=body.bot_token), [])


@router.get("/channels/whatsapp/risk-terms")
def whatsapp_risk_terms(ctx: perm("channels:manage")):
    return {"text": channels.WHATSAPP_RISK_TEXT}


@router.post("/channels/whatsapp", response_model=ChannelOut, status_code=status.HTTP_201_CREATED,
             dependencies=[Depends(require_user)])
def create_whatsapp(body: WhatsAppIn, ctx: perm("channels:manage")):
    return _channel_out(channels.create_whatsapp(ctx, name=body.name,
                                                 risk_acknowledgement=body.risk_acknowledgement),
                        [])


@router.get("/channels/{channel_id}/whatsapp")
def whatsapp_status(channel_id: uuid.UUID, ctx: perm("channels:manage")):
    return channels.whatsapp_status(ctx, channel_id)


@router.post("/channels/{channel_id}/whatsapp/connect")
def whatsapp_connect(channel_id: uuid.UUID, ctx: perm("channels:manage")):
    return channels.whatsapp_status(ctx, channel_id, connect=True)


@router.get("/channels/{channel_id}/whatsapp/groups")
def whatsapp_groups(channel_id: uuid.UUID, ctx: perm("channels:manage"), refresh: bool = False):
    return channels.whatsapp_groups(ctx, channel_id, refresh)


@router.delete("/channels/{channel_id}", status_code=status.HTTP_204_NO_CONTENT,
               dependencies=[Depends(require_user)])
def delete_channel(channel_id: uuid.UUID, ctx: perm("channels:manage")):
    channels.delete_channel(ctx, channel_id)


@router.post("/channels/{channel_id}/destinations", response_model=DestinationOut,
             status_code=status.HTTP_201_CREATED)
def add_destination(channel_id: uuid.UUID, body: DestinationIn, ctx: perm("channels:manage")):
    return channels.add_destination(ctx, channel_id, external_id=body.external_id.strip(),
                                    name=body.name)


@router.patch("/destinations/{destination_id}", response_model=DestinationOut)
def update_destination(destination_id: uuid.UUID, body: DestinationPatch,
                       ctx: perm("channels:manage")):
    return channels.update_destination(ctx, destination_id,
                                       **body.model_dump(exclude_unset=True))


@router.delete("/destinations/{destination_id}", status_code=status.HTTP_204_NO_CONTENT)
def delete_destination(destination_id: uuid.UUID, ctx: perm("channels:manage")):
    channels.delete_destination(ctx, destination_id)


# ---------------------------------------------------------------- configurações


@router.get("/dispatch-settings", response_model=SettingsIO)
def get_dispatch_settings(ctx: perm("publications:read")):
    row = dispatch.get_settings_row(ctx.session, ctx.principal.tenant_id)
    ctx.session.commit()
    return row


@router.put("/dispatch-settings", response_model=SettingsIO, dependencies=[Depends(require_user)])
def put_dispatch_settings(body: SettingsIO, ctx: perm("channels:manage")):
    bad = messages.unknown_variables(body.message_template)
    if bad:
        raise ApiError(422, "unknown_variables",
                       f"Variáveis desconhecidas no modelo: {', '.join(bad)}. "
                       f"Use: {', '.join(messages.VARIABLES)}")
    row = dispatch.get_settings_row(ctx.session, ctx.principal.tenant_id)
    before = row.test_mode
    for k, v in body.model_dump().items():
        setattr(row, k, v)
    audit.record(ctx.session, action="dispatch_settings.updated", actor_type=ctx.principal.kind,
                 actor_id=ctx.principal.actor_id, tenant_id=ctx.principal.tenant_id,
                 entity_type="dispatch_settings", entity_id=None,
                 details={"test_mode": f"{before}->{body.test_mode}"},
                 ip_hash=ctx.meta.ip_hash, request_id=ctx.meta.request_id)
    ctx.session.commit()
    return row


# ---------------------------------------------------------------- prévia e disparo


@router.get("/publications/preview/{offer_id}", response_model=PreviewOut)
def preview(offer_id: uuid.UUID, ctx: perm("publications:read")):
    offer = ctx.session.get(Offer, offer_id)
    if offer is None:
        raise not_found("Produto não encontrado")
    settings = dispatch.get_settings_row(ctx.session, ctx.principal.tenant_id)
    ctx.session.commit()
    p = dispatch.prepare(ctx.session, offer, settings, datetime.now(UTC))
    return PreviewOut(ok=p.ok, reason_code=p.code, detail=p.detail, whatsapp=p.text,
                      telegram_html=messages.to_telegram_html(p.text) if p.text else None,
                      link=p.link, test_mode=settings.test_mode)


@router.post("/publications/dispatch")
def dispatch_offer(body: DispatchIn, ctx: perm("publications:dispatch")):
    offer = ctx.session.get(Offer, body.offer_id)
    if offer is None:
        raise not_found("Produto não encontrado")
    results = []
    for dest_id in body.destination_ids:
        dest = ctx.session.get(ChannelDestination, dest_id)
        if dest is None:
            raise not_found("Destino não encontrado")
        out = dispatch.dispatch_one(ctx.session, offer=offer, dest=dest, trigger="manual",
                                    actor_id=ctx.principal.actor_id,
                                    respect_limits=body.respect_limits)
        results.append({"destination_id": str(dest_id), "status": out.status,
                        "reason_code": out.reason_code, "detail": out.detail})
    return {"results": results}


@router.get("/publications", response_model=list[PublicationOut])
def list_publications(
    ctx: perm("publications:read"),
    limit: Annotated[int, Query(ge=1, le=200)] = 50,
    status_: Annotated[Literal["simulated", "sent", "failed", "blocked"] | None,
                       Query(alias="status")] = None,
    offer_id: uuid.UUID | None = None,
):
    q = select(Publication).order_by(Publication.created_at.desc()).limit(limit)
    if status_:
        q = q.where(Publication.status == status_)
    if offer_id:
        q = q.where(Publication.offer_id == offer_id)
    return ctx.session.scalars(q).all()


@router.post("/automation/publications/run", tags=["automação"])
def automation_autopilot(ctx: perm("publications:dispatch")):
    """WF-06: piloto automático. Escolhe e envia ofertas por destino respeitando as travas."""
    return dispatch.run_autopilot(ctx.session, ctx.principal.tenant_id)
