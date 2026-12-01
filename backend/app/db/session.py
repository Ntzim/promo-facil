"""Engine e sessões SQLAlchemy, com contexto de tenant para o RLS.

Todas as sessões da aplicação são ``TenantSession``. O tenant e o usuário correntes ficam
em ``session.info``, e um listener ``after_begin`` aplica ``set_config(..., is_local=true)``
**a cada transação**. Por isso:

- o contexto nunca vaza para outra requisição que reutilize a conexão do pool;
- um ``commit()`` no meio da requisição não perde o contexto na transação seguinte;
- sem contexto definido, as funções retornam NULL e o RLS não devolve linhas (fail-closed).
"""

import uuid
from collections.abc import Iterator
from functools import lru_cache

from sqlalchemy import Connection, Engine, create_engine, event, text
from sqlalchemy.orm import Session, SessionTransaction, sessionmaker

from app.core.config import get_settings

_SET_CONTEXT = text(
    "SELECT set_config('app.tenant_id', :tenant_id, true), "
    "set_config('app.user_id', :user_id, true)"
)


class TenantSession(Session):
    def set_context(
        self, *, tenant_id: uuid.UUID | None = None, user_id: uuid.UUID | None = None
    ) -> None:
        """Define o contexto. Aplica já na transação em curso e nas próximas."""
        if tenant_id is not None:
            self.info["tenant_id"] = tenant_id
        if user_id is not None:
            self.info["user_id"] = user_id
        if self.in_transaction():
            _apply_context(self, self.connection())

    @property
    def tenant_id(self) -> uuid.UUID | None:
        return self.info.get("tenant_id")


def _apply_context(session: Session, connection: Connection) -> None:
    tid, uid = session.info.get("tenant_id"), session.info.get("user_id")
    connection.execute(
        _SET_CONTEXT, {"tenant_id": str(tid) if tid else "", "user_id": str(uid) if uid else ""}
    )


@event.listens_for(TenantSession, "after_begin")
def _after_begin(session: Session, transaction: SessionTransaction, connection: Connection) -> None:
    _apply_context(session, connection)


@lru_cache
def get_engine() -> Engine:
    settings = get_settings()
    return create_engine(
        settings.database_url.get_secret_value(),
        pool_pre_ping=True,
        pool_size=5,
        max_overflow=5,
        pool_recycle=1800,
        connect_args={"connect_timeout": 5, "application_name": "promofacil-api"},
    )


@lru_cache
def get_sessionmaker() -> sessionmaker[TenantSession]:
    return sessionmaker(
        bind=get_engine(), class_=TenantSession, autoflush=False, expire_on_commit=False
    )


def get_db() -> Iterator[TenantSession]:
    """Sessão por requisição. O que não foi commitado explicitamente é descartado."""
    session = get_sessionmaker()()
    try:
        yield session
    finally:
        session.close()
