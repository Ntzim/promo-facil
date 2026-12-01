"""baseline: funções utilitárias para RLS multitenant e updated_at

Não cria tabelas de negócio (isso começa na continuação da Sprint 1).
Cria apenas as primitivas das quais todas as tabelas tenant-scoped dependerão.

Revision ID: 0001
Revises:
Create Date: 2026-11-30
"""
from collections.abc import Sequence

from alembic import op

revision: str = "0001"
down_revision: str | None = None
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    # Tenant corrente da transação. NULL quando não definido => políticas RLS
    # comparam tenant_id = NULL e não retornam nenhuma linha (fail-closed).
    op.execute(
        """
        CREATE FUNCTION app_current_tenant_id() RETURNS uuid
        LANGUAGE sql STABLE
        AS $$ SELECT NULLIF(current_setting('app.tenant_id', true), '')::uuid $$;
        """
    )
    op.execute(
        """
        CREATE FUNCTION set_updated_at() RETURNS trigger
        LANGUAGE plpgsql
        AS $$
        BEGIN
            NEW.updated_at = now();
            RETURN NEW;
        END;
        $$;
        """
    )


def downgrade() -> None:
    op.execute("DROP FUNCTION IF EXISTS set_updated_at()")
    op.execute("DROP FUNCTION IF EXISTS app_current_tenant_id()")
