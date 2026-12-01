# Runbook: ambiente local

## Pré-requisitos
Docker Desktop (Compose v2), Python 3.12 e Node 24 (estes dois só para rodar testes fora dos containers).

## Primeira execução
```bash
python scripts/gen_env.py          # gera .env com segredos aleatórios (não sobrescreve um existente)
docker compose up -d --build --wait
```

Crie a sua organização e o usuário dono. A senha é pedida no terminal, sem eco:
```bash
docker compose exec api python -m app.cli bootstrap \
  --tenant-name "Minha Operação" --slug minha-operacao \
  --email voce@seudominio.com --full-name "Seu Nome"
```
Depois, acesse http://127.0.0.1:3010 e entre.

| Serviço | URL local |
|---|---|
| **Aplicação (frontend)** | http://127.0.0.1:3010 |
| API (Swagger) | http://127.0.0.1:8010/docs |
| Health | http://127.0.0.1:8010/api/v1/health/ready |
| n8n | http://127.0.0.1:5678 (cria o usuário owner no 1º acesso) |
| Postgres | 127.0.0.1:5442 |
| Redis | 127.0.0.1:6389 |

Portas ocupadas? Ajuste `*_HOST_PORT` no `.env`. Sub-rede em conflito? Ajuste `DOCKER_SUBNET`.

> Os scripts em `infra/postgres/init/` rodam **só na criação do volume**. Para criar o banco de testes num volume que já existe:
> ```bash
> MSYS_NO_PATHCONV=1 docker compose exec -e PROMOFACIL_CREATE_TEST_DB=true postgres \
>   sh /docker-entrypoint-initdb.d/02-test-database.sh
> ```
> (`MSYS_NO_PATHCONV=1` só é necessário no Git Bash do Windows.)

## Testes

### Backend
```bash
cd backend
python -m venv .venv && .venv/Scripts/pip install -r requirements-dev.txt   # Linux/macOS: .venv/bin/
.venv/Scripts/ruff check .
.venv/Scripts/python -m pytest tests/unit          # sem dependências externas
```

Integração (stack no ar). Os testes usam o banco **`promofacil_test`** e o Redis DB 15, que são recriados e limpos a cada execução; o banco de desenvolvimento não é tocado:
```bash
. scripts/it-env.sh            # a partir da raiz do repositório
cd backend && .venv/Scripts/python -m pytest -rs
```
Sem as variáveis `PF_IT_*`, os testes de integração aparecem como *skipped*. No CI, um teste pulado faz o job falhar.

### Frontend
```bash
cd frontend
npm ci
npm run lint && npm run typecheck && npm run format:check && npm test && npm run build
```

## Migrations
```bash
docker compose run --rm migrate alembic upgrade head
docker compose run --rm migrate alembic downgrade -1
cd backend && .venv/Scripts/alembic revision -m "descricao"   # cria o arquivo localmente
```
Regras: toda migration precisa de `downgrade` funcional (o teste de integração faz downgrade até a base e upgrade até a head) e os models precisam bater com o banco (o teste de drift falha se divergirem). Toda tabela com `tenant_id` precisa de `enable_tenant_rls()` (`app/db/rls.py`).

## WhatsApp por QR (opcional, não oficial)
```bash
docker compose --profile whatsapp up -d --build
```
Detalhes e riscos em [CHANNELS.md](CHANNELS.md).

## Marketplaces e n8n
Ver [MARKETPLACES.md](MARKETPLACES.md): credenciais Amazon, app e OAuth do Mercado Livre, credencial e ativação dos workflows no n8n.

## Operação
- **Logs:** `docker compose logs -f api`. É JSON por linha, com `request_id` igual ao cabeçalho `X-Request-ID` da resposta.
- **Chave de criptografia nova:** `docker compose exec api python -m app.cli generate-key`. Para rotacionar, acrescente `2:<chave>` em `CREDENTIALS_ENCRYPTION_KEYS`, mude a versão ativa e reinicie a API. Mantenha a chave antiga até recriptografar os dados.
- **Trocar `JWT_SECRET`** invalida todos os access tokens; os usuários fazem login de novo depois de no máximo 15 min (o refresh continua valendo).
- **Cadastro aberto:** `REGISTRATION_ENABLED=true` habilita `POST /api/v1/auth/register`. Mantenha desligado até a fase SaaS.
