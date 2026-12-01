"""marketplaces, catálogo, ofertas, histórico de preços e captura

Revision ID: 0003
Revises: 0002
Create Date: 2026-11-30
"""
from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects.postgresql import UUID

from app.db.rls import enable_tenant_rls, updated_at_trigger

revision: str = "0003"
down_revision: str | None = "0002"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

TENANT_TABLES = ("marketplace_accounts", "offers", "price_history", "discovery_searches",
                 "sync_runs")

NEW_PERMISSIONS = {
    "marketplaces:manage": "Conectar e configurar contas de marketplace",
    "products:read": "Ver produtos, ofertas e histórico de preços",
    "products:write": "Cadastrar produtos e gerenciar buscas de captura",
    "discovery:run": "Executar captura e atualização de preços",
}
GRANTS = {
    "owner": list(NEW_PERMISSIONS),
    "admin": list(NEW_PERMISSIONS),
    "operator": ["products:read", "products:write", "discovery:run"],
    "viewer": ["products:read"],
}


def _id() -> sa.Column:
    return sa.Column("id", UUID(as_uuid=True), primary_key=True,
                     server_default=sa.text("gen_random_uuid()"))


def _ts(name: str) -> sa.Column:
    return sa.Column(name, sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now())


def _tenant_fk() -> sa.Column:
    return sa.Column("tenant_id", UUID(as_uuid=True),
                     sa.ForeignKey("tenants.id", ondelete="CASCADE"), nullable=False, index=True)


def _fk(name: str, target: str, ondelete: str | None = None, nullable: bool = True) -> sa.Column:
    return sa.Column(name, UUID(as_uuid=True), sa.ForeignKey(target, ondelete=ondelete),
                     nullable=nullable)


def _in(col: str, values: tuple[str, ...]) -> str:
    return f"{col} IN ({', '.join(repr(v) for v in values)})"


def upgrade() -> None:
    op.create_table(
        "marketplace_accounts",
        _id(), _tenant_fk(),
        sa.Column("marketplace", sa.Text, nullable=False),
        sa.Column("label", sa.Text, nullable=False),
        sa.Column("affiliate_tag", sa.Text),
        sa.Column("external_account_id", sa.Text),
        sa.Column("credentials_enc", sa.LargeBinary),
        sa.Column("credentials_key_version", sa.Integer),
        sa.Column("status", sa.Text, nullable=False, server_default="not_configured"),
        sa.Column("status_detail", sa.Text),
        sa.Column("token_expires_at", sa.DateTime(timezone=True)),
        sa.Column("last_checked_at", sa.DateTime(timezone=True)),
        _ts("created_at"), _ts("updated_at"),
        sa.UniqueConstraint("tenant_id", "marketplace", "label",
                            name="uq_marketplace_accounts_tenant_id_marketplace_label"),
        sa.CheckConstraint(_in("marketplace", ("amazon", "mercadolivre")),
                           name="ck_marketplace_accounts_marketplace"),
        sa.CheckConstraint(
            _in("status", ("not_configured", "pending_authorization", "unverified", "active",
                           "degraded", "credentials_expired", "error")),
            name="ck_marketplace_accounts_status"),
        sa.CheckConstraint("(credentials_enc IS NULL) = (credentials_key_version IS NULL)",
                           name="ck_marketplace_accounts_credentials_pair"),
    )
    op.create_table(
        "products",
        _id(),
        sa.Column("marketplace", sa.Text, nullable=False),
        sa.Column("external_id", sa.String(64), nullable=False),
        _ts("created_at"),
        sa.UniqueConstraint("marketplace", "external_id",
                            name="uq_products_marketplace_external_id"),
        sa.CheckConstraint(_in("marketplace", ("amazon", "mercadolivre")),
                           name="ck_products_marketplace"),
    )
    op.create_table(
        "offers",
        _id(), _tenant_fk(),
        _fk("product_id", "products.id", nullable=False),
        _fk("marketplace_account_id", "marketplace_accounts.id", ondelete="SET NULL"),
        sa.Column("marketplace", sa.Text, nullable=False),
        sa.Column("external_id", sa.String(64), nullable=False),
        sa.Column("title", sa.Text, nullable=False),
        sa.Column("product_url", sa.Text),
        sa.Column("image_url", sa.Text),
        sa.Column("category_id", sa.Text),
        sa.Column("currency", sa.String(3), nullable=False, server_default="BRL"),
        sa.Column("current_price", sa.Numeric(12, 2)),
        sa.Column("list_price", sa.Numeric(12, 2)),
        sa.Column("availability", sa.Text, nullable=False, server_default="unknown"),
        sa.Column("rating", sa.Numeric(3, 2)),
        sa.Column("rating_count", sa.Integer),
        sa.Column("price_checked_at", sa.DateTime(timezone=True)),
        sa.Column("price_status", sa.Text, nullable=False, server_default="unverified"),
        sa.Column("reference_price", sa.Numeric(12, 2)),
        sa.Column("reference_price_source", sa.Text),
        sa.Column("discount_pct", sa.Numeric(5, 2)),
        sa.Column("lowest_price_30d", sa.Numeric(12, 2)),
        sa.Column("status", sa.Text, nullable=False, server_default="identified"),
        _ts("created_at"), _ts("updated_at"),
        sa.UniqueConstraint("tenant_id", "product_id", name="uq_offers_tenant_id_product_id"),
        sa.CheckConstraint(_in("availability", ("in_stock", "out_of_stock", "unknown")),
                           name="ck_offers_availability"),
        sa.CheckConstraint(_in("price_status", ("unverified", "confirmed", "needs_review")),
                           name="ck_offers_price_status"),
        sa.CheckConstraint(
            _in("status", ("identified", "approved", "review", "discarded", "published",
                           "expired")), name="ck_offers_status"),
        sa.CheckConstraint(
            "reference_price_source IS NULL OR "
            + _in("reference_price_source", ("observed_median_30d", "api_list_price")),
            name="ck_offers_reference_source"),
        sa.CheckConstraint(
            "discount_pct IS NULL OR (reference_price_source IS NOT NULL "
            "AND reference_price IS NOT NULL AND discount_pct > 0 AND discount_pct < 100)",
            name="ck_offers_discount_requires_reference"),
        sa.CheckConstraint("current_price IS NULL OR current_price > 0",
                           name="ck_offers_price_positive"),
    )
    op.create_index("ix_offers_tenant_id_price_checked_at", "offers",
                    ["tenant_id", "price_checked_at"])
    op.create_index("ix_offers_tenant_id_status", "offers", ["tenant_id", "status"])
    op.create_table(
        "price_history",
        _id(), _tenant_fk(),
        _fk("offer_id", "offers.id", ondelete="CASCADE", nullable=False),
        sa.Column("price", sa.Numeric(12, 2)),
        sa.Column("list_price", sa.Numeric(12, 2)),
        sa.Column("currency", sa.String(3), nullable=False),
        sa.Column("availability", sa.Text, nullable=False),
        sa.Column("source", sa.Text, nullable=False),
        sa.Column("observed_at", sa.DateTime(timezone=True), nullable=False,
                  server_default=sa.text("now()")),
        sa.CheckConstraint(_in("availability", ("in_stock", "out_of_stock", "unknown")),
                           name="ck_price_history_availability"),
        sa.CheckConstraint(_in("source", ("discovery", "refresh", "manual")),
                           name="ck_price_history_source"),
        sa.CheckConstraint("price IS NULL OR price > 0", name="ck_price_history_price_positive"),
    )
    op.create_index("ix_price_history_offer_id_observed_at", "price_history",
                    ["offer_id", "observed_at"])
    op.create_table(
        "discovery_searches",
        _id(), _tenant_fk(),
        _fk("marketplace_account_id", "marketplace_accounts.id", ondelete="CASCADE",
            nullable=False),
        sa.Column("name", sa.Text, nullable=False),
        sa.Column("keywords", sa.Text),
        sa.Column("category_id", sa.Text),
        sa.Column("max_results", sa.Integer, nullable=False, server_default="20"),
        sa.Column("interval_minutes", sa.Integer, nullable=False, server_default="360"),
        sa.Column("active", sa.Boolean, nullable=False, server_default=sa.text("true")),
        sa.Column("last_run_at", sa.DateTime(timezone=True)),
        sa.Column("next_run_at", sa.DateTime(timezone=True)),
        _ts("created_at"), _ts("updated_at"),
        sa.CheckConstraint("keywords IS NOT NULL OR category_id IS NOT NULL",
                           name="ck_discovery_searches_criteria"),
        sa.CheckConstraint("max_results BETWEEN 1 AND 50",
                           name="ck_discovery_searches_max_results"),
        sa.CheckConstraint("interval_minutes BETWEEN 15 AND 10080",
                           name="ck_discovery_searches_interval"),
        sa.CheckConstraint("char_length(name) BETWEEN 2 AND 80",
                           name="ck_discovery_searches_name_length"),
    )
    op.create_index("ix_discovery_searches_due", "discovery_searches",
                    ["tenant_id", "active", "next_run_at"])
    op.create_table(
        "sync_runs",
        _id(), _tenant_fk(),
        sa.Column("kind", sa.Text, nullable=False),
        sa.Column("trigger", sa.Text, nullable=False),
        sa.Column("status", sa.Text, nullable=False, server_default="running"),
        _fk("search_id", "discovery_searches.id", ondelete="SET NULL"),
        _fk("marketplace_account_id", "marketplace_accounts.id", ondelete="SET NULL"),
        sa.Column("items_found", sa.Integer, nullable=False, server_default="0"),
        sa.Column("items_new", sa.Integer, nullable=False, server_default="0"),
        sa.Column("items_updated", sa.Integer, nullable=False, server_default="0"),
        sa.Column("error_code", sa.Text),
        sa.Column("error_detail", sa.Text),
        sa.Column("started_at", sa.DateTime(timezone=True), nullable=False,
                  server_default=sa.text("now()")),
        sa.Column("finished_at", sa.DateTime(timezone=True)),
        sa.CheckConstraint(_in("kind", ("discovery", "price_refresh", "manual_import")),
                           name="ck_sync_runs_kind"),
        sa.CheckConstraint(_in("trigger", ("manual", "schedule")), name="ck_sync_runs_trigger"),
        sa.CheckConstraint(
            _in("status", ("running", "succeeded", "partial", "failed", "skipped")),
            name="ck_sync_runs_status"),
    )
    op.create_index("ix_sync_runs_tenant_id_started_at", "sync_runs", ["tenant_id", "started_at"])

    for t in ("marketplace_accounts", "offers", "discovery_searches"):
        op.execute(updated_at_trigger(t))
    for t in TENANT_TABLES:
        for stmt in enable_tenant_rls(t):
            op.execute(stmt)
    # Catálogo global: o app insere identidades novas, mas não altera nem apaga.
    op.execute("REVOKE UPDATE, DELETE ON products FROM promofacil_app")
    # Histórico de preços é evidência: só inserção (exclusão via CASCADE da oferta).
    op.execute("REVOKE UPDATE ON price_history FROM promofacil_app")

    perms = sa.table("permissions", sa.column("code"), sa.column("description"))
    op.bulk_insert(perms, [{"code": c, "description": d} for c, d in NEW_PERMISSIONS.items()])
    for role, codes in GRANTS.items():
        op.execute(
            sa.text(
                "INSERT INTO role_permissions (role_id, permission_id) "
                "SELECT r.id, p.id FROM roles r, permissions p "
                "WHERE r.code = :role AND p.code = ANY(:perms)"
            ).bindparams(role=role, perms=codes)
        )


def downgrade() -> None:
    op.execute(
        sa.text("DELETE FROM permissions WHERE code = ANY(:codes)").bindparams(
            codes=list(NEW_PERMISSIONS)
        )
    )
    for t in ("sync_runs", "discovery_searches", "price_history", "offers", "products",
              "marketplace_accounts"):
        op.drop_table(t)
