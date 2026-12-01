#!/bin/sh
# Exporta as variáveis dos testes de integração a partir do .env.
# Uso (a partir da raiz):  . scripts/it-env.sh && (cd backend && pytest)
set -a
. ./.env
set +a
export PF_IT_DATABASE_URL="postgresql+psycopg://promofacil_app:${PROMOFACIL_APP_PASSWORD}@127.0.0.1:${POSTGRES_HOST_PORT:-5442}/promofacil_test"
export PF_IT_MIGRATIONS_DATABASE_URL="postgresql+psycopg://promofacil_owner:${PROMOFACIL_OWNER_PASSWORD}@127.0.0.1:${POSTGRES_HOST_PORT:-5442}/promofacil_test"
export PF_IT_REDIS_URL="redis://:${REDIS_PASSWORD}@127.0.0.1:${REDIS_HOST_PORT:-6389}/15"
export PF_IT_API_URL="http://127.0.0.1:${API_HOST_PORT:-8010}"
export PF_IT_N8N_URL="http://127.0.0.1:${N8N_HOST_PORT:-5678}"
# Evita que variáveis da aplicação vazem para os testes (eles definem as próprias).
unset DATABASE_URL REDIS_URL JWT_SECRET COOKIE_SECURE REGISTRATION_ENABLED \
      CREDENTIALS_ENCRYPTION_KEYS CREDENTIALS_ENCRYPTION_ACTIVE_VERSION LOG_LEVEL APP_ENV
