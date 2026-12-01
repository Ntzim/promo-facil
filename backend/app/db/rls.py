"""SQL padronizado de Row Level Security, usado pelas migrations.

Regra: toda tabela com coluna ``tenant_id`` precisa de RLS habilitado e FORÇADO.
O teste ``test_every_tenant_table_has_forced_rls`` falha se alguma escapar.
"""

APP_ROLE = "promofacil_app"


def enable_tenant_rls(table: str) -> list[str]:
    """Isolamento padrão: o tenant só enxerga e grava as próprias linhas."""
    return [
        f"ALTER TABLE {table} ENABLE ROW LEVEL SECURITY",
        f"ALTER TABLE {table} FORCE ROW LEVEL SECURITY",
        f"CREATE POLICY tenant_isolation ON {table} "
        f"USING (tenant_id = app_current_tenant_id()) "
        f"WITH CHECK (tenant_id = app_current_tenant_id())",
    ]


def revoke_writes(table: str) -> str:
    """Tabela de catálogo/seed: o runtime só lê."""
    return f"REVOKE INSERT, UPDATE, DELETE ON {table} FROM {APP_ROLE}"


def updated_at_trigger(table: str) -> str:
    return (
        f"CREATE TRIGGER trg_{table}_updated_at BEFORE UPDATE ON {table} "
        f"FOR EACH ROW EXECUTE FUNCTION set_updated_at()"
    )
