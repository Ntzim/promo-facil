# PromoFacil

Plataforma de descoberta, curadoria e distribuição automática de ofertas de afiliados (Amazon e Mercado Livre), com arquitetura multitenant preparada para SaaS.

**Status:** marketplaces, captura, inteligência de preços e distribuição (Telegram e WhatsApp por QR) prontos; integrações aguardando credenciais reais. Ver [ROADMAP](docs/ROADMAP.md), [marketplaces](docs/MARKETPLACES.md) e [canais](docs/CHANNELS.md).

Partes adaptadas do [pega-oferta](https://github.com/matheusmongarde/pega-oferta) (MIT): ver [THIRD_PARTY_NOTICES.md](THIRD_PARTY_NOTICES.md).

## Estrutura

```
backend/            API FastAPI (Python 3.12), Alembic, testes
  app/core/         config, logging com redação, segurança, criptografia, rate limit
  app/db/           sessão com contexto de tenant (RLS), base, SQL de RLS
  app/models/       identidade, RBAC, auditoria, planos
  app/services/     regras de negócio (auth, equipe, acesso, auditoria)
  app/api/v1/       rotas HTTP (/api/v1/...)
  app/cli.py        bootstrap de tenant, geração de chave
  alembic/          migrations
  tests/            unit/ (sem dependências) e integration/ (Postgres/Redis reais)
frontend/           Next.js 16 + React 19 + TypeScript + Tailwind 4
infra/postgres/     criação de papéis e bancos (1º boot)
n8n/workflows/      exports versionados dos workflows
scripts/            gen_env.py (gera .env), it-env.sh (variáveis dos testes de integração)
docs/               arquitetura, requisitos, schema, roadmap, runbook
.github/workflows/  CI
services/whatsapp/  serviço interno de WhatsApp por QR (Baileys, não oficial, opt-in)
docker-compose.yml  Postgres 17, Redis 8, n8n, migrate, API, web (+ whatsapp no profile `whatsapp`)
```

## Começando

```bash
python scripts/gen_env.py
docker compose up -d --build --wait
docker compose exec api python -m app.cli bootstrap --tenant-name "Minha Operação" \
  --slug minha-operacao --email voce@seudominio.com --full-name "Seu Nome"
# acesse http://127.0.0.1:3010
```

Detalhes em [docs/RUNBOOK.md](docs/RUNBOOK.md).

## Documentação

- [Arquitetura](docs/ARCHITECTURE.md)
- [Requisitos de produto](docs/PRODUCT_REQUIREMENTS.md)
- [Modelo de dados](docs/DATABASE_SCHEMA.md)
- [Roadmap](docs/ROADMAP.md)
- [Configuração de marketplaces e n8n](docs/MARKETPLACES.md)
- [Canais, envio e piloto automático](docs/CHANNELS.md)
- [Workflows n8n](n8n/README.md)
