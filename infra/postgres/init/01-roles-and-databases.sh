#!/bin/sh
# Executado UMA VEZ pelo entrypoint oficial do Postgres, na criação do volume.
# Alterações posteriores de papéis/permissões devem ir para migrations ou runbook.
# Sem "set -u"/"exit": o entrypoint oficial faz "source" de .sh não executáveis, e essas
# opções vazariam para ele. Erros de SQL param o init via ON_ERROR_STOP (entrypoint usa -e).

: "${PROMOFACIL_OWNER_PASSWORD:?obrigatório}"
: "${PROMOFACIL_APP_PASSWORD:?obrigatório}"
: "${N8N_DB_PASSWORD:?obrigatório}"

# Senhas passadas como variáveis do psql (:'var') => quoting seguro, sem injeção.
psql -v ON_ERROR_STOP=1 \
     --username "$POSTGRES_USER" --dbname "$POSTGRES_DB" \
     -v owner_pw="$PROMOFACIL_OWNER_PASSWORD" \
     -v app_pw="$PROMOFACIL_APP_PASSWORD" \
     -v n8n_pw="$N8N_DB_PASSWORD" <<'EOSQL'
-- Dono do schema: roda migrations. Não é superusuário.
CREATE ROLE promofacil_owner LOGIN NOSUPERUSER NOCREATEDB NOCREATEROLE PASSWORD :'owner_pw';
-- Runtime da API: sem BYPASSRLS, não é dono de tabelas => sujeito ao RLS.
CREATE ROLE promofacil_app LOGIN NOSUPERUSER NOCREATEDB NOCREATEROLE NOBYPASSRLS PASSWORD :'app_pw';
ALTER ROLE promofacil_app SET statement_timeout = '30s';
ALTER ROLE promofacil_app SET idle_in_transaction_session_timeout = '60s';
-- n8n: banco próprio, isolado do banco de negócio.
CREATE ROLE n8n LOGIN NOSUPERUSER NOCREATEDB NOCREATEROLE PASSWORD :'n8n_pw';

CREATE DATABASE promofacil OWNER promofacil_owner ENCODING 'UTF8' TEMPLATE template0;
CREATE DATABASE n8n OWNER n8n ENCODING 'UTF8' TEMPLATE template0;

REVOKE ALL ON DATABASE promofacil FROM PUBLIC;
REVOKE ALL ON DATABASE n8n FROM PUBLIC;
GRANT CONNECT, TEMPORARY ON DATABASE promofacil TO promofacil_app;

\connect promofacil
REVOKE CREATE ON SCHEMA public FROM PUBLIC;
GRANT USAGE ON SCHEMA public TO promofacil_app;
-- Tudo que o owner criar fica acessível (DML apenas) ao papel de runtime.
ALTER DEFAULT PRIVILEGES FOR ROLE promofacil_owner IN SCHEMA public
    GRANT SELECT, INSERT, UPDATE, DELETE ON TABLES TO promofacil_app;
ALTER DEFAULT PRIVILEGES FOR ROLE promofacil_owner IN SCHEMA public
    GRANT USAGE, SELECT ON SEQUENCES TO promofacil_app;

\connect n8n
REVOKE CREATE ON SCHEMA public FROM PUBLIC;
EOSQL
