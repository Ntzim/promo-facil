"""Distribuição: canais (Telegram, WhatsApp via QR), destinos, configurações e publicações.

Partes inspiradas no pega-oferta (MIT, github.com/matheusmongarde/pega-oferta): travas de
envio (janela, limite diário, intervalo), modo teste, regras por grupo.
"""

import uuid
from datetime import datetime, time
from decimal import Decimal

from sqlalchemy import (
    Boolean,
    CheckConstraint,
    DateTime,
    ForeignKey,
    Index,
    Integer,
    LargeBinary,
    Numeric,
    Text,
    Time,
    UniqueConstraint,
    text,
)
from sqlalchemy.dialects.postgresql import ARRAY, UUID
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import Base
from app.models.mixins import CreatedAt, TenantScoped, Timestamps, UUIDPk

CHANNEL_TYPES = ("telegram", "whatsapp_web")
CHANNEL_STATUSES = ("not_configured", "pending_authorization", "active", "error")
PUBLICATION_STATUSES = ("simulated", "sent", "failed", "blocked")
TRIGGERS = ("manual", "schedule")


def _in(col: str, values: tuple[str, ...]) -> str:
    return f"{col} IN ({', '.join(repr(v) for v in values)})"


class Channel(UUIDPk, TenantScoped, Timestamps, Base):
    __tablename__ = "channels"
    __table_args__ = (
        UniqueConstraint("tenant_id", "type", "name"),
        CheckConstraint(_in("type", CHANNEL_TYPES), name="type"),
        CheckConstraint(_in("status", CHANNEL_STATUSES), name="status"),
        CheckConstraint(
            "(credentials_enc IS NULL) = (credentials_key_version IS NULL)", name="credentials_pair"
        ),
        # WhatsApp via QR (não oficial) só existe com ciência explícita do risco.
        CheckConstraint(
            "type <> 'whatsapp_web' OR risk_acknowledged_at IS NOT NULL", name="whatsapp_risk_ack"
        ),
    )

    type: Mapped[str] = mapped_column(Text, nullable=False)
    name: Mapped[str] = mapped_column(Text, nullable=False)
    status: Mapped[str] = mapped_column(Text, nullable=False, server_default="not_configured")
    status_detail: Mapped[str | None] = mapped_column(Text)
    # Telegram: @usuario do bot. WhatsApp: número conectado.
    external_id: Mapped[str | None] = mapped_column(Text)
    credentials_enc: Mapped[bytes | None] = mapped_column(LargeBinary)
    credentials_key_version: Mapped[int | None] = mapped_column(Integer)
    risk_acknowledged_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    risk_acknowledged_by: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True))


class ChannelDestination(UUIDPk, TenantScoped, Timestamps, Base):
    """Grupo do WhatsApp ou chat/canal do Telegram, com regras próprias de seleção."""

    __tablename__ = "channel_destinations"
    __table_args__ = (
        UniqueConstraint("channel_id", "external_id"),
        CheckConstraint("posts_per_run BETWEEN 1 AND 10", name="posts_per_run"),
        CheckConstraint(
            "min_discount_pct IS NULL OR (min_discount_pct >= 0 AND min_discount_pct < 100)",
            name="min_discount",
        ),
        CheckConstraint("max_price IS NULL OR max_price > 0", name="max_price"),
    )

    channel_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("channels.id", ondelete="CASCADE"), nullable=False,
        index=True,
    )
    external_id: Mapped[str] = mapped_column(Text, nullable=False)
    name: Mapped[str] = mapped_column(Text, nullable=False)
    active: Mapped[bool] = mapped_column(Boolean, nullable=False, server_default=text("true"))
    auto_enabled: Mapped[bool] = mapped_column(Boolean, nullable=False, server_default=text("false"))
    min_discount_pct: Mapped[Decimal | None] = mapped_column(Numeric(5, 2))
    max_price: Mapped[Decimal | None] = mapped_column(Numeric(12, 2))
    marketplaces: Mapped[list[str] | None] = mapped_column(ARRAY(Text))
    keywords: Mapped[list[str] | None] = mapped_column(ARRAY(Text))
    posts_per_run: Mapped[int] = mapped_column(Integer, nullable=False, server_default="1")


class DispatchSettings(Timestamps, Base):
    __tablename__ = "dispatch_settings"
    __table_args__ = (
        CheckConstraint("daily_limit BETWEEN 1 AND 1000", name="daily_limit"),
        CheckConstraint("min_interval_seconds BETWEEN 0 AND 86400", name="min_interval"),
        CheckConstraint("char_length(message_template) BETWEEN 10 AND 2000", name="template"),
        CheckConstraint("repeat_after_days BETWEEN 1 AND 90", name="repeat_after"),
    )

    # PK = tenant_id: uma linha por tenant.
    tenant_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("tenants.id", ondelete="CASCADE"), primary_key=True
    )
    test_mode: Mapped[bool] = mapped_column(Boolean, nullable=False, server_default=text("true"))
    window_start: Mapped[time] = mapped_column(Time, nullable=False, server_default="08:00")
    window_end: Mapped[time] = mapped_column(Time, nullable=False, server_default="22:00")
    timezone: Mapped[str] = mapped_column(Text, nullable=False,
                                          server_default="America/Sao_Paulo")
    daily_limit: Mapped[int] = mapped_column(Integer, nullable=False, server_default="30")
    min_interval_seconds: Mapped[int] = mapped_column(Integer, nullable=False,
                                                      server_default="180")
    repeat_after_days: Mapped[int] = mapped_column(Integer, nullable=False, server_default="7")
    message_template: Mapped[str] = mapped_column(Text, nullable=False)


class Publication(UUIDPk, TenantScoped, CreatedAt, Base):
    __tablename__ = "publications"
    __table_args__ = (
        CheckConstraint(_in("status", PUBLICATION_STATUSES), name="status"),
        CheckConstraint(_in("trigger", TRIGGERS), name="trigger"),
        Index("ix_publications_tenant_id_created_at", "tenant_id", "created_at"),
        Index("ix_publications_channel_id_created_at", "channel_id", "created_at"),
        # Idempotência: a mesma oferta não sai duas vezes no mesmo destino no mesmo dia.
        Index("uq_publications_dedupe", "tenant_id", "dedupe_key", unique=True,
              postgresql_where=text("status IN ('sent', 'simulated')")),
    )

    offer_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("offers.id", ondelete="SET NULL"), index=True)
    channel_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("channels.id", ondelete="SET NULL"))
    destination_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("channel_destinations.id", ondelete="SET NULL"))
    status: Mapped[str] = mapped_column(Text, nullable=False)
    reason_code: Mapped[str | None] = mapped_column(Text)
    detail: Mapped[str | None] = mapped_column(Text)
    message: Mapped[str | None] = mapped_column(Text)
    link_url: Mapped[str | None] = mapped_column(Text)
    price_at_send: Mapped[Decimal | None] = mapped_column(Numeric(12, 2))
    external_message_id: Mapped[str | None] = mapped_column(Text)
    dedupe_key: Mapped[str] = mapped_column(Text, nullable=False)
    trigger: Mapped[str] = mapped_column(Text, nullable=False)
    actor_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True))
