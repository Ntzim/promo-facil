#!/bin/sh
# Banco isolado para testes de integração (mesmos papéis e permissões do principal).
# Só é criado se PROMOFACIL_CREATE_TEST_DB=true. Em produção, deixe false.
# Executado UMA VEZ, na criação do volume. Em volume já existente, rode manualmente:
#   docker compose exec -e PROMOFACIL_CREATE_TEST_DB=true postgres \
#     sh /docker-entrypoint-initdb.d/02-test-database.sh
# Sem "set -u"/"exit": este arquivo pode ser carregado via "source" pelo entrypoint.

if [ "${PROMOFACIL_CREATE_TEST_DB:-false}" != "true" ]; then
    echo "02-test-database: PROMOFACIL_CREATE_TEST_DB != true, ignorando"
else
psql -v ON_ERROR_STOP=1 --username "${POSTGRES_USER:-postgres}" --dbname postgres <<'EOSQL'
SELECT 'CREATE DATABASE promofacil_test OWNER promofacil_owner ENCODING ''UTF8'' TEMPLATE template0'
WHERE NOT EXISTS (SELECT FROM pg_database WHERE datname = 'promofacil_test')\gexec

REVOKE ALL ON DATABASE promofacil_test FROM PUBLIC;
GRANT CONNECT, TEMPORARY ON DATABASE promofacil_test TO promofacil_app;

\connect promofacil_test
REVOKE CREATE ON SCHEMA public FROM PUBLIC;
GRANT USAGE ON SCHEMA public TO promofacil_app;
ALTER DEFAULT PRIVILEGES FOR ROLE promofacil_owner IN SCHEMA public
    GRANT SELECT, INSERT, UPDATE, DELETE ON TABLES TO promofacil_app;
ALTER DEFAULT PRIVILEGES FOR ROLE promofacil_owner IN SCHEMA public
    GRANT USAGE, SELECT ON SEQUENCES TO promofacil_app;
EOSQL
fi
