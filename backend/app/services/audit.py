"""Trilha de auditoria (somente inserção).

Inserido via Core sem RETURNING: eventos sem tenant (ex.: falha de login) não passam na
política de SELECT do RLS, e um RETURNING exigiria isso.
"""

import uuid
from typing import Any

from sqlalchemy import insert

from app.core.logging import redact
from app.db.session import TenantSession
from app.models import AuditLog


def record(
    session: TenantSession,
    *,
    action: str,
    actor_type: str,
    tenant_id: uuid.UUID | None,
    actor_id: uuid.UUID | None = None,
    entity_type: str | None = None,
    entity_id: uuid.UUID | None = None,
    details: dict[str, Any] | None = None,
    ip_hash: str | None = None,
    request_id: str | None = None,
) -> None:
    session.execute(
        insert(AuditLog).values(
            id=uuid.uuid4(),
            tenant_id=tenant_id,
            actor_type=actor_type,
            actor_id=actor_id,
            action=action,
            entity_type=entity_type,
            entity_id=entity_id,
            details=redact(details or {}),
            ip_hash=ip_hash,
            request_id=request_id,
        )
    )
