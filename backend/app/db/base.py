"""Base declarativa compartilhada pelos models e pelo Alembic (autogenerate)."""

from sqlalchemy import MetaData
from sqlalchemy.orm import DeclarativeBase

# Convenção de nomes estável: constraints com nome previsível facilitam migrations.
# ATENÇÃO (migrations): em CHECK, passe só o sufixo (name="status"); a convenção monta
# "ck_<tabela>_status". As migrations 0002/0003 passaram o nome completo e por isso os CHECKs
# delas ficaram com o prefixo duplicado (ex.: ck_tenants_ck_tenants_status). É só estético;
# para alterá-los, use o nome real que está no banco.
NAMING_CONVENTION = {
    "ix": "ix_%(table_name)s_%(column_0_N_name)s",
    "uq": "uq_%(table_name)s_%(column_0_N_name)s",
    "ck": "ck_%(table_name)s_%(constraint_name)s",
    "fk": "fk_%(table_name)s_%(column_0_name)s_%(referred_table_name)s",
    "pk": "pk_%(table_name)s",
}


class Base(DeclarativeBase):
    metadata = MetaData(naming_convention=NAMING_CONVENTION)
