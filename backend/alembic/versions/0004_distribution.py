"""distribuição: canais, destinos, configurações de envio e publicações

Revision ID: 0004
Revises: 0003
Create Date: 2026-11-30
"""
from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects.postgresql import ARRAY, UUID

from app.db.rls import enable_tenant_rls, updated_at_trigger

revision: str = "0004"
down_revision: str | None = "0003"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

NEW_PERMISSIONS = {
    "channels:manage": "Conectar canais (Telegram/WhatsApp) e configurar envio",
    "publications:read": "Ver publicações e o resultado dos envios",
    "publications:dispatch": "Disparar ofertas nos canais",
}
GRANTS = {
    "owner": list(NEW_PERMISSIONS),
    "admin": list(NEW_PERMISSIONS),
    "operator": ["publications:read", "publications:dispatch"],
    "viewer": ["publications:read"],
}


def _id() -> sa.Column:
    return sa.Column("id", UUID(as_uuid=True), primary_key=True,
                     server_default=sa.text("gen_random_uuid()"))


def _ts(name: str) -> sa.Column:
    return sa.Column(name, sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now())


def _tenant_fk(**kw) -> sa.Column:
    return sa.Column("tenant_id", UUID(as_uuid=True),
                     sa.ForeignKey("tenants.id", ondelete="CASCADE"), nullable=False, **kw)


def upgrade() -> None:
    op.create_table(
        "channels",
        _id(), _tenant_fk(index=True),
        sa.Column("type", sa.Text, nullable=False),
        sa.Column("name", sa.Text, nullable=False),
        sa.Column("status", sa.Text, nullable=False, server_default="not_configured"),
        sa.Column("status_detail", sa.Text),
        sa.Column("external_id", sa.Text),
        sa.Column("credentials_enc", sa.LargeBinary),
        sa.Column("credentials_key_version", sa.Integer),
        sa.Column("risk_acknowledged_at", sa.DateTime(timezone=True)),
        sa.Column("risk_acknowledged_by", UUID(as_uuid=True)),
        _ts("created_at"), _ts("updated_at"),
        sa.UniqueConstraint("tenant_id", "type", "name", name="uq_channels_tenant_id_type_name"),
        sa.CheckConstraint("type IN ('telegram', 'whatsapp_web')", name="type"),
        sa.CheckConstraint(
            "status IN ('not_configured', 'pending_authorization', 'active', 'error')",
            name="status"),
        sa.CheckConstraint("(credentials_enc IS NULL) = (credentials_key_version IS NULL)",
                           name="credentials_pair"),
        sa.CheckConstraint("type <> 'whatsapp_web' OR risk_acknowledged_at IS NOT NULL",
                           name="whatsapp_risk_ack"),
    )
    op.create_table(
        "channel_destinations",
        _id(), _tenant_fk(index=True),
        sa.Column("channel_id", UUID(as_uuid=True),
                  sa.ForeignKey("channels.id", ondelete="CASCADE"), nullable=False, index=True),
        sa.Column("external_id", sa.Text, nullable=False),
        sa.Column("name", sa.Text, nullable=False),
        sa.Column("active", sa.Boolean, nullable=False, server_default=sa.text("true")),
        sa.Column("auto_enabled", sa.Boolean, nullable=False, server_default=sa.text("false")),
        sa.Column("min_discount_pct", sa.Numeric(5, 2)),
        sa.Column("max_price", sa.Numeric(12, 2)),
        sa.Column("marketplaces", ARRAY(sa.Text)),
        sa.Column("keywords", ARRAY(sa.Text)),
        sa.Column("posts_per_run", sa.Integer, nullable=False, server_default="1"),
        _ts("created_at"), _ts("updated_at"),
        sa.UniqueConstraint("channel_id", "external_id",
                            name="uq_channel_destinations_channel_id_external_id"),
        sa.CheckConstraint("posts_per_run BETWEEN 1 AND 10",
                           name="posts_per_run"),
        sa.CheckConstraint(
            "min_discount_pct IS NULL OR (min_discount_pct >= 0 AND min_discount_pct < 100)",
            name="min_discount"),
        sa.CheckConstraint("max_price IS NULL OR max_price > 0",
                           name="max_price"),
    )
    op.create_table(
        "dispatch_settings",
        sa.Column("tenant_id", UUID(as_uuid=True), sa.ForeignKey("tenants.id", ondelete="CASCADE"),
                  primary_key=True),
        sa.Column("test_mode", sa.Boolean, nullable=False, server_default=sa.text("true")),
        sa.Column("window_start", sa.Time, nullable=False, server_default="08:00"),
        sa.Column("window_end", sa.Time, nullable=False, server_default="22:00"),
        sa.Column("timezone", sa.Text, nullable=False, server_default="America/Sao_Paulo"),
        sa.Column("daily_limit", sa.Integer, nullable=False, server_default="30"),
        sa.Column("min_interval_seconds", sa.Integer, nullable=False, server_default="180"),
        sa.Column("repeat_after_days", sa.Integer, nullable=False, server_default="7"),
        sa.Column("message_template", sa.Text, nullable=False),
        _ts("created_at"), _ts("updated_at"),
        sa.CheckConstraint("daily_limit BETWEEN 1 AND 1000", name="daily_limit"),
        sa.CheckConstraint("min_interval_seconds BETWEEN 0 AND 86400",
                           name="min_interval"),
        sa.CheckConstraint("char_length(message_template) BETWEEN 10 AND 2000",
                           name="template"),
        sa.CheckConstraint("repeat_after_days BETWEEN 1 AND 90",
                           name="repeat_after"),
    )
    op.create_table(
        "publications",
        _id(), _tenant_fk(index=True),
        sa.Column("offer_id", UUID(as_uuid=True), sa.ForeignKey("offers.id", ondelete="SET NULL"),
                  index=True),
        sa.Column("channel_id", UUID(as_uuid=True),
                  sa.ForeignKey("channels.id", ondelete="SET NULL")),
        sa.Column("destination_id", UUID(as_uuid=True),
                  sa.ForeignKey("channel_destinations.id", ondelete="SET NULL")),
        sa.Column("status", sa.Text, nullable=False),
        sa.Column("reason_code", sa.Text),
        sa.Column("detail", sa.Text),
        sa.Column("message", sa.Text),
        sa.Column("link_url", sa.Text),
        sa.Column("price_at_send", sa.Numeric(12, 2)),
        sa.Column("external_message_id", sa.Text),
        sa.Column("dedupe_key", sa.Text, nullable=False),
        sa.Column("trigger", sa.Text, nullable=False),
        sa.Column("actor_id", UUID(as_uuid=True)),
        _ts("created_at"),
        sa.CheckConstraint("status IN ('simulated', 'sent', 'failed', 'blocked')",
                           name="status"),
        sa.CheckConstraint("trigger IN ('manual', 'schedule')", name="trigger"),
    )
    op.create_index("ix_publications_tenant_id_created_at", "publications",
                    ["tenant_id", "created_at"])
    op.create_index("ix_publications_channel_id_created_at", "publications",
                    ["channel_id", "created_at"])
    op.create_index("uq_publications_dedupe", "publications", ["tenant_id", "dedupe_key"],
                    unique=True, postgresql_where=sa.text("status IN ('sent', 'simulated')"))

    for t in ("channels", "channel_destinations", "dispatch_settings"):
        op.execute(updated_at_trigger(t))
    for t in ("channels", "channel_destinations", "dispatch_settings", "publications"):
        for stmt in enable_tenant_rls(t):
            op.execute(stmt)
    # Publicação é registro do que saiu: o app não reescreve nem apaga.
    op.execute("REVOKE UPDATE, DELETE ON publications FROM promofacil_app")

    # Origem "page": preço lido da página pública da loja (sem API).
    # Nome real criado pela 0003 (a convenção duplicou o prefixo; ver nota em app/db/base.py).
    op.drop_constraint(op.f("ck_price_history_ck_price_history_source"), "price_history",
                       type_="check")
    op.create_check_constraint("source", "price_history",
                               "source IN ('discovery', 'refresh', 'manual', 'page')")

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
    op.execute(sa.text("DELETE FROM permissions WHERE code = ANY(:codes)").bindparams(
        codes=list(NEW_PERMISSIONS)))
    # Com FORCE RLS nem o dono enxerga linhas sem contexto de tenant: suspende só nesta transação.
    op.execute("ALTER TABLE price_history NO FORCE ROW LEVEL SECURITY")
    op.execute("DELETE FROM price_history WHERE source = 'page'")
    op.execute("ALTER TABLE price_history FORCE ROW LEVEL SECURITY")
    op.drop_constraint(op.f("ck_price_history_source"), "price_history", type_="check")
    op.execute("ALTER TABLE price_history ADD CONSTRAINT ck_price_history_ck_price_history_source "
               "CHECK (source IN ('discovery', 'refresh', 'manual'))")
    for t in ("publications", "dispatch_settings", "channel_destinations", "channels"):
        op.drop_table(t)
