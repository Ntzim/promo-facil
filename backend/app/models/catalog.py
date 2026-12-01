"""Marketplaces, catálogo, ofertas, histórico de preços e captura.

Escopo:
- Global: products (só identidade: marketplace + external_id). Título, preço e imagem
  obtidos com a credencial de um tenant ficam em `offers` (do tenant). Os programas de
  afiliados restringem compartilhar com terceiros dados obtidos por uma conta.
- Tenant (RLS): marketplace_accounts, offers, price_history, discovery_searches, sync_runs.
"""

import uuid
from datetime import datetime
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
    String,
    Text,
    UniqueConstraint,
    text,
)
from sqlalchemy.dialects.postgresql import UUID
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import Base
from app.models.mixins import CreatedAt, TenantScoped, Timestamps, UUIDPk

MARKETPLACES = ("amazon", "mercadolivre")
INTEGRATION_STATUSES = (
    "not_configured",
    "pending_authorization",
    "unverified",
    "active",
    "degraded",
    "credentials_expired",
    "error",
)
AVAILABILITY = ("in_stock", "out_of_stock", "unknown")
PRICE_STATUSES = ("unverified", "confirmed", "needs_review")
OFFER_STATUSES = ("identified", "approved", "review", "discarded", "published", "expired")
REFERENCE_SOURCES = ("observed_median_30d", "api_list_price")
OBSERVATION_SOURCES = ("discovery", "refresh", "manual", "page")
RUN_KINDS = ("discovery", "price_refresh", "manual_import")
RUN_TRIGGERS = ("manual", "schedule")
RUN_STATUSES = ("running", "succeeded", "partial", "failed", "skipped")


def _in(col: str, values: tuple[str, ...]) -> str:
    return f"{col} IN ({', '.join(repr(v) for v in values)})"


class MarketplaceAccount(UUIDPk, TenantScoped, Timestamps, Base):
    __tablename__ = "marketplace_accounts"
    __table_args__ = (
        UniqueConstraint("tenant_id", "marketplace", "label"),
        CheckConstraint(_in("marketplace", MARKETPLACES), name="marketplace"),
        CheckConstraint(_in("status", INTEGRATION_STATUSES), name="status"),
        CheckConstraint(
            "(credentials_enc IS NULL) = (credentials_key_version IS NULL)", name="credentials_pair"
        ),
    )

    marketplace: Mapped[str] = mapped_column(Text, nullable=False)
    label: Mapped[str] = mapped_column(Text, nullable=False)
    # Partner tag (Amazon) ou etiqueta de afiliado (ML). Não é segredo.
    affiliate_tag: Mapped[str | None] = mapped_column(Text)
    external_account_id: Mapped[str | None] = mapped_column(Text)
    credentials_enc: Mapped[bytes | None] = mapped_column(LargeBinary)
    credentials_key_version: Mapped[int | None] = mapped_column(Integer)
    status: Mapped[str] = mapped_column(Text, nullable=False, server_default="not_configured")
    status_detail: Mapped[str | None] = mapped_column(Text)
    token_expires_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    last_checked_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class Product(UUIDPk, CreatedAt, Base):
    __tablename__ = "products"
    __table_args__ = (
        UniqueConstraint("marketplace", "external_id"),
        CheckConstraint(_in("marketplace", MARKETPLACES), name="marketplace"),
    )

    marketplace: Mapped[str] = mapped_column(Text, nullable=False)
    external_id: Mapped[str] = mapped_column(String(64), nullable=False)


class Offer(UUIDPk, TenantScoped, Timestamps, Base):
    __tablename__ = "offers"
    __table_args__ = (
        UniqueConstraint("tenant_id", "product_id"),
        CheckConstraint(_in("availability", AVAILABILITY), name="availability"),
        CheckConstraint(_in("price_status", PRICE_STATUSES), name="price_status"),
        CheckConstraint(_in("status", OFFER_STATUSES), name="status"),
        CheckConstraint(
            "reference_price_source IS NULL OR " + _in("reference_price_source", REFERENCE_SOURCES),
            name="reference_source",
        ),
        # Desconto só existe com uma referência de preço rastreável. Nunca inventado.
        CheckConstraint(
            "discount_pct IS NULL OR (reference_price_source IS NOT NULL "
            "AND reference_price IS NOT NULL AND discount_pct > 0 AND discount_pct < 100)",
            name="discount_requires_reference",
        ),
        CheckConstraint("current_price IS NULL OR current_price > 0", name="price_positive"),
        Index("ix_offers_tenant_id_price_checked_at", "tenant_id", "price_checked_at"),
        Index("ix_offers_tenant_id_status", "tenant_id", "status"),
    )

    product_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("products.id"), nullable=False
    )
    marketplace_account_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("marketplace_accounts.id", ondelete="SET NULL")
    )
    marketplace: Mapped[str] = mapped_column(Text, nullable=False)
    external_id: Mapped[str] = mapped_column(String(64), nullable=False)
    title: Mapped[str] = mapped_column(Text, nullable=False)
    product_url: Mapped[str | None] = mapped_column(Text)
    image_url: Mapped[str | None] = mapped_column(Text)
    category_id: Mapped[str | None] = mapped_column(Text)
    currency: Mapped[str] = mapped_column(String(3), nullable=False, server_default="BRL")
    current_price: Mapped[Decimal | None] = mapped_column(Numeric(12, 2))
    list_price: Mapped[Decimal | None] = mapped_column(Numeric(12, 2))
    availability: Mapped[str] = mapped_column(Text, nullable=False, server_default="unknown")
    rating: Mapped[Decimal | None] = mapped_column(Numeric(3, 2))
    rating_count: Mapped[int | None] = mapped_column(Integer)
    price_checked_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    price_status: Mapped[str] = mapped_column(Text, nullable=False, server_default="unverified")
    reference_price: Mapped[Decimal | None] = mapped_column(Numeric(12, 2))
    reference_price_source: Mapped[str | None] = mapped_column(Text)
    discount_pct: Mapped[Decimal | None] = mapped_column(Numeric(5, 2))
    lowest_price_30d: Mapped[Decimal | None] = mapped_column(Numeric(12, 2))
    status: Mapped[str] = mapped_column(Text, nullable=False, server_default="identified")


class PriceObservation(UUIDPk, TenantScoped, Base):
    __tablename__ = "price_history"
    __table_args__ = (
        CheckConstraint(_in("availability", AVAILABILITY), name="availability"),
        CheckConstraint(_in("source", OBSERVATION_SOURCES), name="source"),
        CheckConstraint("price IS NULL OR price > 0", name="price_positive"),
        Index("ix_price_history_offer_id_observed_at", "offer_id", "observed_at"),
    )

    offer_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("offers.id", ondelete="CASCADE"), nullable=False
    )
    price: Mapped[Decimal | None] = mapped_column(Numeric(12, 2))
    list_price: Mapped[Decimal | None] = mapped_column(Numeric(12, 2))
    currency: Mapped[str] = mapped_column(String(3), nullable=False)
    availability: Mapped[str] = mapped_column(Text, nullable=False)
    source: Mapped[str] = mapped_column(Text, nullable=False)
    observed_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=text("now()")
    )


class DiscoverySearch(UUIDPk, TenantScoped, Timestamps, Base):
    __tablename__ = "discovery_searches"
    __table_args__ = (
        CheckConstraint("keywords IS NOT NULL OR category_id IS NOT NULL", name="criteria"),
        CheckConstraint("max_results BETWEEN 1 AND 50", name="max_results"),
        CheckConstraint("interval_minutes BETWEEN 15 AND 10080", name="interval"),
        CheckConstraint("char_length(name) BETWEEN 2 AND 80", name="name_length"),
        Index("ix_discovery_searches_due", "tenant_id", "active", "next_run_at"),
    )

    marketplace_account_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("marketplace_accounts.id", ondelete="CASCADE"),
        nullable=False,
    )
    name: Mapped[str] = mapped_column(Text, nullable=False)
    keywords: Mapped[str | None] = mapped_column(Text)
    category_id: Mapped[str | None] = mapped_column(Text)
    max_results: Mapped[int] = mapped_column(Integer, nullable=False, server_default="20")
    interval_minutes: Mapped[int] = mapped_column(Integer, nullable=False, server_default="360")
    active: Mapped[bool] = mapped_column(Boolean, nullable=False, server_default=text("true"))
    last_run_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    next_run_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class SyncRun(UUIDPk, TenantScoped, Base):
    """Execução de captura ou atualização de preços (histórico e logs de WF-01/WF-02)."""

    __tablename__ = "sync_runs"
    __table_args__ = (
        CheckConstraint(_in("kind", RUN_KINDS), name="kind"),
        CheckConstraint(_in("trigger", RUN_TRIGGERS), name="trigger"),
        CheckConstraint(_in("status", RUN_STATUSES), name="status"),
        Index("ix_sync_runs_tenant_id_started_at", "tenant_id", "started_at"),
    )

    kind: Mapped[str] = mapped_column(Text, nullable=False)
    trigger: Mapped[str] = mapped_column(Text, nullable=False)
    status: Mapped[str] = mapped_column(Text, nullable=False, server_default="running")
    search_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("discovery_searches.id", ondelete="SET NULL")
    )
    marketplace_account_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("marketplace_accounts.id", ondelete="SET NULL")
    )
    items_found: Mapped[int] = mapped_column(Integer, nullable=False, server_default="0")
    items_new: Mapped[int] = mapped_column(Integer, nullable=False, server_default="0")
    items_updated: Mapped[int] = mapped_column(Integer, nullable=False, server_default="0")
    error_code: Mapped[str | None] = mapped_column(Text)
    error_detail: Mapped[str | None] = mapped_column(Text)
    started_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=text("now()")
    )
    finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
