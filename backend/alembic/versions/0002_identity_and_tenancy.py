"""identidade, multitenancy, RBAC, auditoria e planos

Revision ID: 0002
Revises: 0001
Create Date: 2026-11-30
"""
from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects.postgresql import CITEXT, JSONB, UUID

from app.db.rls import enable_tenant_rls, revoke_writes, updated_at_trigger

revision: str = "0002"
down_revision: str | None = "0001"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

def _id() -> sa.Column:
    return sa.Column("id", UUID(as_uuid=True), primary_key=True,
                     server_default=sa.text("gen_random_uuid()"))


def _ts(name: str) -> sa.Column:
    return sa.Column(name, sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now())


def _tenant_fk() -> sa.Column:
    return sa.Column("tenant_id", UUID(as_uuid=True),
                     sa.ForeignKey("tenants.id", ondelete="CASCADE"), nullable=False, index=True)


def _exec(*stmts: str) -> None:
    for s in stmts:
        op.execute(s)


PERMISSIONS = {
    "tenant:read": "Ver dados do tenant",
    "tenant:update": "Alterar dados do tenant",
    "members:read": "Listar membros",
    "members:invite": "Convidar membros",
    "members:update": "Alterar papel/status de membros",
    "members:remove": "Remover membros",
    "service_tokens:manage": "Criar e revogar tokens de serviço",
    "audit:read": "Ler trilha de auditoria",
}
ROLES = {
    # code: (nome, rank, permissões)
    "owner": ("Proprietário", 100, list(PERMISSIONS)),
    "admin": ("Administrador", 80, list(PERMISSIONS)),
    "operator": ("Operador", 50, ["tenant:read", "members:read"]),
    "viewer": ("Leitor", 10, ["tenant:read", "members:read"]),
}
# Preços são hipóteses comerciais (PRD §6). Sem cobrança real.
PLANS = [
    ("starter", "Starter", "29.90",
     '{"users": 1, "channels": 1, "campaigns": 2, "posts_per_day": 20, "service_tokens": 2}'),
    ("pro", "Pro", "59.90",
     '{"users": 3, "channels": 3, "campaigns": 10, "posts_per_day": 100, "service_tokens": 5}'),
    ("business", "Business", "99.90",
     '{"users": 10, "channels": 10, "campaigns": null, "posts_per_day": 400, '
     '"service_tokens": 10}'),
]


def upgrade() -> None:
    op.execute("CREATE EXTENSION IF NOT EXISTS citext")
    op.execute(
        """
        CREATE FUNCTION app_current_user_id() RETURNS uuid
        LANGUAGE sql STABLE
        AS $$ SELECT NULLIF(current_setting('app.user_id', true), '')::uuid $$;
        """
    )

    # ---------------- globais ----------------
    op.create_table(
        "tenants",
        _id(),
        sa.Column("name", sa.Text, nullable=False),
        sa.Column("slug", sa.Text, nullable=False),
        sa.Column("status", sa.Text, nullable=False, server_default="active"),
        sa.Column("settings", JSONB, nullable=False, server_default=sa.text("'{}'::jsonb")),
        _ts("created_at"), _ts("updated_at"),
        sa.UniqueConstraint("slug", name="uq_tenants_slug"),
        sa.CheckConstraint("status IN ('active', 'suspended', 'cancelled')",
                           name="ck_tenants_status"),
        sa.CheckConstraint(r"slug ~ '^[a-z0-9][a-z0-9-]{1,48}[a-z0-9]$'",
                           name="ck_tenants_slug_format"),
        sa.CheckConstraint("char_length(name) BETWEEN 2 AND 120", name="ck_tenants_name_length"),
    )
    op.create_table(
        "users",
        _id(),
        sa.Column("email", CITEXT, nullable=False),
        sa.Column("password_hash", sa.Text, nullable=False),
        sa.Column("full_name", sa.Text, nullable=False),
        sa.Column("status", sa.Text, nullable=False, server_default="active"),
        sa.Column("last_login_at", sa.DateTime(timezone=True)),
        _ts("created_at"), _ts("updated_at"),
        sa.UniqueConstraint("email", name="uq_users_email"),
        sa.CheckConstraint("status IN ('active', 'disabled')", name="ck_users_status"),
    )
    op.create_table(
        "permissions",
        _id(),
        sa.Column("code", sa.Text, nullable=False),
        sa.Column("description", sa.Text, nullable=False),
        sa.UniqueConstraint("code", name="uq_permissions_code"),
    )
    op.create_table(
        "roles",
        _id(),
        sa.Column("code", sa.Text, nullable=False),
        sa.Column("name", sa.Text, nullable=False),
        sa.Column("rank", sa.Integer, nullable=False),
        sa.UniqueConstraint("code", name="uq_roles_code"),
    )
    op.create_table(
        "role_permissions",
        sa.Column("role_id", UUID(as_uuid=True), sa.ForeignKey("roles.id", ondelete="CASCADE"),
                  primary_key=True),
        sa.Column("permission_id", UUID(as_uuid=True),
                  sa.ForeignKey("permissions.id", ondelete="CASCADE"), primary_key=True),
    )
    op.create_table(
        "subscription_plans",
        _id(),
        sa.Column("code", sa.Text, nullable=False),
        sa.Column("name", sa.Text, nullable=False),
        sa.Column("price_brl", sa.Numeric(10, 2), nullable=False),
        sa.Column("limits", JSONB, nullable=False),
        sa.Column("active", sa.Boolean, nullable=False, server_default=sa.text("true")),
        _ts("created_at"), _ts("updated_at"),
        sa.UniqueConstraint("code", name="uq_subscription_plans_code"),
        sa.CheckConstraint("price_brl >= 0", name="ck_subscription_plans_price"),
    )

    # ---------------- por tenant ----------------
    op.create_table(
        "tenant_memberships",
        _id(), _tenant_fk(),
        sa.Column("user_id", UUID(as_uuid=True), sa.ForeignKey("users.id", ondelete="CASCADE"),
                  nullable=False, index=True),
        sa.Column("role_id", UUID(as_uuid=True), sa.ForeignKey("roles.id"), nullable=False),
        sa.Column("status", sa.Text, nullable=False, server_default="active"),
        _ts("created_at"), _ts("updated_at"),
        sa.UniqueConstraint("tenant_id", "user_id", name="uq_tenant_memberships_tenant_id_user_id"),
        sa.CheckConstraint("status IN ('active', 'disabled')",
                           name="ck_tenant_memberships_status"),
    )
    op.create_table(
        "invitations",
        _id(), _tenant_fk(),
        sa.Column("email", CITEXT, nullable=False),
        sa.Column("role_id", UUID(as_uuid=True), sa.ForeignKey("roles.id"), nullable=False),
        sa.Column("token_hash", sa.LargeBinary, nullable=False),
        sa.Column("invited_by", UUID(as_uuid=True),
                  sa.ForeignKey("users.id", ondelete="SET NULL")),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("accepted_at", sa.DateTime(timezone=True)),
        sa.Column("revoked_at", sa.DateTime(timezone=True)),
        _ts("created_at"),
        sa.UniqueConstraint("token_hash", name="uq_invitations_token_hash"),
    )
    op.create_index("uq_invitations_pending_email", "invitations", ["tenant_id", "email"],
                    unique=True,
                    postgresql_where=sa.text("accepted_at IS NULL AND revoked_at IS NULL"))
    op.create_table(
        "refresh_tokens",
        _id(), _tenant_fk(),
        sa.Column("user_id", UUID(as_uuid=True), sa.ForeignKey("users.id", ondelete="CASCADE"),
                  nullable=False, index=True),
        sa.Column("token_hash", sa.LargeBinary, nullable=False),
        sa.Column("family_id", UUID(as_uuid=True), nullable=False, index=True),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("revoked_at", sa.DateTime(timezone=True)),
        sa.Column("replaced_by_id", UUID(as_uuid=True)),
        _ts("created_at"),
        sa.UniqueConstraint("token_hash", name="uq_refresh_tokens_token_hash"),
    )
    op.create_table(
        "service_tokens",
        _id(), _tenant_fk(),
        sa.Column("name", sa.Text, nullable=False),
        sa.Column("token_prefix", sa.String(16), nullable=False),
        sa.Column("token_hash", sa.LargeBinary, nullable=False),
        sa.Column("role_id", UUID(as_uuid=True), sa.ForeignKey("roles.id"), nullable=False),
        sa.Column("created_by", UUID(as_uuid=True),
                  sa.ForeignKey("users.id", ondelete="SET NULL")),
        sa.Column("expires_at", sa.DateTime(timezone=True)),
        sa.Column("last_used_at", sa.DateTime(timezone=True)),
        sa.Column("revoked_at", sa.DateTime(timezone=True)),
        _ts("created_at"),
        sa.UniqueConstraint("token_hash", name="uq_service_tokens_token_hash"),
        sa.CheckConstraint("char_length(name) BETWEEN 2 AND 80",
                           name="ck_service_tokens_name_length"),
    )
    op.create_table(
        "subscriptions",
        _id(), _tenant_fk(),
        sa.Column("plan_id", UUID(as_uuid=True), sa.ForeignKey("subscription_plans.id"),
                  nullable=False),
        sa.Column("status", sa.Text, nullable=False),
        sa.Column("current_period_start", sa.DateTime(timezone=True), nullable=False,
                  server_default=sa.text("now()")),
        sa.Column("current_period_end", sa.DateTime(timezone=True)),
        _ts("created_at"), _ts("updated_at"),
        sa.CheckConstraint("status IN ('trialing', 'active', 'past_due', 'cancelled')",
                           name="ck_subscriptions_status"),
    )
    op.create_index("uq_subscriptions_one_open_per_tenant", "subscriptions", ["tenant_id"],
                    unique=True, postgresql_where=sa.text("status <> 'cancelled'"))
    op.create_table(
        "audit_logs",
        _id(),
        sa.Column("tenant_id", UUID(as_uuid=True)),
        sa.Column("actor_type", sa.Text, nullable=False),
        sa.Column("actor_id", UUID(as_uuid=True)),
        sa.Column("action", sa.Text, nullable=False),
        sa.Column("entity_type", sa.Text),
        sa.Column("entity_id", UUID(as_uuid=True)),
        sa.Column("details", JSONB, nullable=False, server_default=sa.text("'{}'::jsonb")),
        sa.Column("ip_hash", sa.Text),
        sa.Column("request_id", sa.Text),
        _ts("created_at"),
        sa.CheckConstraint(
            "actor_type IN ('user', 'service_token', 'system', 'anonymous')",
            name="ck_audit_logs_actor_type",
        ),
    )
    op.create_index("ix_audit_logs_tenant_id_created_at", "audit_logs",
                    ["tenant_id", "created_at"])

    # ---------------- seeds (antes de forçar RLS) ----------------
    perms = sa.table("permissions", sa.column("code"), sa.column("description"))
    op.bulk_insert(perms, [{"code": c, "description": d} for c, d in PERMISSIONS.items()])
    roles = sa.table("roles", sa.column("code"), sa.column("name"), sa.column("rank"))
    op.bulk_insert(roles, [{"code": c, "name": n, "rank": r} for c, (n, r, _) in ROLES.items()])
    for code, (_, _, perm_codes) in ROLES.items():
        op.execute(
            sa.text(
                "INSERT INTO role_permissions (role_id, permission_id) "
                "SELECT r.id, p.id FROM roles r, permissions p "
                "WHERE r.code = :role AND p.code = ANY(:perms)"
            ).bindparams(role=code, perms=perm_codes)
        )
    for code, name, price, limits in PLANS:
        op.execute(
            sa.text(
                "INSERT INTO subscription_plans (code, name, price_brl, limits) "
                "VALUES (:c, :n, CAST(:p AS numeric), CAST(:l AS jsonb))"
            ).bindparams(c=code, n=name, p=price, l=limits)
        )

    # ---------------- triggers updated_at ----------------
    for t in ("tenants", "users", "subscription_plans", "tenant_memberships", "subscriptions"):
        op.execute(updated_at_trigger(t))

    # ---------------- grants ----------------
    for t in ("permissions", "roles", "role_permissions", "subscription_plans"):
        op.execute(revoke_writes(t))
    _exec(
        "REVOKE DELETE ON users FROM promofacil_app",  # LGPD: anonimizar, não apagar
        "REVOKE UPDATE, DELETE ON audit_logs FROM promofacil_app",  # trilha imutável
        "REVOKE DELETE ON tenants FROM promofacil_app",
    )

    # ---------------- RLS ----------------
    for t in ("invitations", "refresh_tokens", "service_tokens", "subscriptions"):
        _exec(*enable_tenant_rls(t))

    # tenants: enxerga o tenant corrente e aqueles em que o usuário corrente é membro.
    _exec(
        "ALTER TABLE tenants ENABLE ROW LEVEL SECURITY",
        "ALTER TABLE tenants FORCE ROW LEVEL SECURITY",
        """CREATE POLICY tenant_select ON tenants FOR SELECT USING (
               id = app_current_tenant_id()
               OR id IN (SELECT tenant_id FROM tenant_memberships
                         WHERE user_id = app_current_user_id()))""",
        "CREATE POLICY tenant_insert ON tenants FOR INSERT "
        "WITH CHECK (id = app_current_tenant_id())",
        "CREATE POLICY tenant_update ON tenants FOR UPDATE "
        "USING (id = app_current_tenant_id()) WITH CHECK (id = app_current_tenant_id())",
    )
    # memberships: escrita só no tenant corrente; leitura também das próprias associações
    # (necessário no login para escolher o tenant).
    _exec(
        "ALTER TABLE tenant_memberships ENABLE ROW LEVEL SECURITY",
        "ALTER TABLE tenant_memberships FORCE ROW LEVEL SECURITY",
        "CREATE POLICY membership_select ON tenant_memberships FOR SELECT USING ("
        "tenant_id = app_current_tenant_id() OR user_id = app_current_user_id())",
        "CREATE POLICY membership_insert ON tenant_memberships FOR INSERT "
        "WITH CHECK (tenant_id = app_current_tenant_id())",
        "CREATE POLICY membership_update ON tenant_memberships FOR UPDATE "
        "USING (tenant_id = app_current_tenant_id()) "
        "WITH CHECK (tenant_id = app_current_tenant_id())",
        "CREATE POLICY membership_delete ON tenant_memberships FOR DELETE "
        "USING (tenant_id = app_current_tenant_id())",
    )
    # audit: lê só o próprio tenant; insere no próprio tenant ou sem tenant (eventos anônimos).
    _exec(
        "ALTER TABLE audit_logs ENABLE ROW LEVEL SECURITY",
        "ALTER TABLE audit_logs FORCE ROW LEVEL SECURITY",
        "CREATE POLICY audit_select ON audit_logs FOR SELECT "
        "USING (tenant_id = app_current_tenant_id())",
        "CREATE POLICY audit_insert ON audit_logs FOR INSERT "
        "WITH CHECK (tenant_id IS NULL OR tenant_id = app_current_tenant_id())",
    )


def downgrade() -> None:
    # A política de tenants referencia tenant_memberships: precisa sair antes das tabelas.
    op.execute("DROP POLICY IF EXISTS tenant_select ON tenants")
    for t in ("audit_logs", "subscriptions", "service_tokens", "refresh_tokens", "invitations",
              "tenant_memberships", "subscription_plans", "role_permissions", "roles",
              "permissions", "users", "tenants"):
        op.drop_table(t)
    op.execute("DROP FUNCTION IF EXISTS app_current_user_id()")
    # citext permanece: extensão pode ser usada por outros objetos.
