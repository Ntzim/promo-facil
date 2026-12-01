# PromoFacil — Arquitetura

> Status: Sprint 2 + distribuição (antecipada da Sprint 4 com base no pega-oferta) · Última revisão: 2026-11-30

## 1. Princípios

1. **A regra de negócio mora na API, não no n8n.** O n8n agenda, encadeia e refaz tentativas; quem decide (validar preço, pontuar, gerar copy, publicar) são endpoints da API, que têm testes, versionamento e auditoria. Assim o n8n fica substituível, seja por questão de escala ou de licença (ver Riscos).
2. **Integração não configurada é um estado explícito, não um erro silencioso.** Cada adapter declara um `IntegrationStatus`: `not_configured`, `pending_approval`, `active`, `degraded`, `credentials_expired` ou `error`. Isso aparece na UI e no health.
3. **Fail-closed.** Sem tenant no contexto, o RLS não retorna nenhuma linha. Sem preço validado e recente, a oferta não é publicada. Sem link válido, não há publicação.
4. **Idempotência em toda operação que o n8n chamar.** Toda chamada leva uma `idempotency_key`, e as constraints únicas impedem publicação duplicada.
5. **Simplicidade e custo baixo.** São um monólito modular (FastAPI), um Postgres, um Redis e um n8n. Microserviços só entram se houver motivo medido.

## 2. Visão de componentes

```
                        ┌───────────────── VPS (Docker Compose) ─────────────────┐
 Usuário ──HTTPS──► Nginx ──► Frontend (Next.js)  ──► API FastAPI  /api/v1       │
                        │                               │   │  │                 │
 Telegram/WhatsApp ◄────┼──── Distribution adapters ◄───┘   │  └──► Redis        │
 Amazon / Mercado Livre ◄┼─── Marketplace adapters ◄────────┘       (rate limit, │
 OpenAI ◄───────────────┼──── AI Copywriter                         locks, cache)│
                        │                               ▲                         │
 Clique (/r/{code}) ────┼──► Redirect + click_events    │ HTTP + service token    │
                        │                               │                         │
                        │        n8n (cron, retry) ─────┘  WF-01 … WF-08          │
                        │          │                                              │
                        │          ▼                                              │
                        │   PostgreSQL 17: db "promofacil" (RLS) | db "n8n"       │
                        └─────────────────────────────────────────────────────────┘
```

## 3. Backend (FastAPI)

```
backend/app/
  core/        config, logging JSON com redação, security (senhas/JWT/tokens), crypto (AES-GCM),
               ratelimit (Redis)
  db/          engine, TenantSession (contexto RLS por transação), base, rls (SQL padrão)
  models/      identity.py (tenants, users, RBAC, tokens, auditoria), billing.py (planos)
  api/         deps.py (autenticação, Principal, RBAC), errors.py (formato de erro)
  api/v1/      health, auth, tenant (membros, convites, tokens de serviço, auditoria)
  services/    auth, team, access (hierarquia e limites de plano), audit
  cli.py       bootstrap de tenant e geração de chave
  integrations/ http.py (retry, throttle, cota), marketplaces/ (base, amazon, mercadolivre,
               registry); channels/ e ai/ nas próximas sprints
```

- **Camadas:** o router chama o service, que chama o repository e os adapters. Routers não falam com o banco diretamente.
- **Adapters** implementam interfaces (`MarketplaceAdapter`, `ChannelAdapter`, `CopywriterAdapter`) com `capabilities()` e `status()`. Novo marketplace significa novo adapter, sem mudar o core.
- **SQLAlchemy síncrono + psycopg 3.** Foi uma escolha consciente: o volume previsto não justifica a complexidade de async no ORM. Endpoints `def` rodam em threadpool.
- **Erros:** formato único `{"error": <código estável>, "message": <texto pt-BR>, "request_id"}`. O frontend decide pelo `error`. Exceções não tratadas viram 500 genérico, sem stack trace nem mensagem interna. Erros de validação (422) seguem o formato padrão do FastAPI.
- **Logs:** JSON em stdout, com `request_id` (cabeçalho `X-Request-ID`) e redação automática de URLs com senha, `Bearer`, `token=`, `api_key=` e chaves sensíveis em dicts.

### Health checks (implementado)

| Endpoint | Uso | Verifica |
|---|---|---|
| `GET /api/v1/health/live` | Docker healthcheck | processo de pé |
| `GET /api/v1/health/ready` | balanceador / monitoramento | `SELECT 1`, revisão do Alembic (falha se as migrations não estiverem aplicadas), `PING` no Redis. Retorna 503 se algo falhar e expõe só o tipo do erro. |

A partir da Sprint 5, `/ready` ganha o status das integrações (tokens expirados, adapters em erro) separado da saúde de infraestrutura.

## 4. Multitenancy

- **Modelo:** banco compartilhado e schema compartilhado, com `tenant_id` em toda tabela de dados de cliente.
- **Isolamento em duas camadas:**
  1. Na aplicação, toda query passa por um repository que exige `tenant_id`.
  2. No banco, RLS com `FORCE ROW LEVEL SECURITY` e a política `tenant_id = app_current_tenant_id()`.
- **Papéis do Postgres** (criados em [`infra/postgres/init`](../infra/postgres/init/01-roles-and-databases.sh)):

  | Papel | Uso | Privilégios |
  |---|---|---|
  | `postgres` | administração e backup | superusuário, nunca usado pela aplicação |
  | `promofacil_owner` | migrations (Alembic) | dono do schema |
  | `promofacil_app` | runtime da API | só DML, `NOBYPASSRLS`, sem `CREATE`, `statement_timeout=30s` |
  | `n8n` | n8n | dono apenas do banco `n8n`; o `promofacil_app` não consegue conectar nele |

- **Contexto do tenant:** `TenantSession` guarda `tenant_id` e `user_id` em `session.info`. Um listener `after_begin` executa `set_config('app.tenant_id'|'app.user_id', …, true)` **em toda transação**. É transaction-local, não vaza para a próxima requisição do pool e sobrevive a `commit()` no meio da requisição (há testes cobrindo os dois casos).
- **Autenticação sem papel privilegiado:** `users` é a única tabela global consultada antes de saber o tenant. Os tokens opacos (refresh, convite, serviço) têm o formato `pf?_<tenant_id hex>_<segredo>`: a API extrai o tenant, entra no contexto RLS dele e só então busca o hash do token. Um prefixo forjado leva a outro tenant, onde o hash não existe.
- **Exceções controladas ao isolamento:**
  - `tenant_memberships` (SELECT) libera também as associações do próprio usuário (`user_id = app_current_user_id()`), necessário no login para escolher o tenant. Por isso **toda checagem de acesso filtra `tenant_id` explicitamente**; a regressão está coberta por teste.
  - `tenants` (SELECT) libera os tenants em que o usuário é membro (para listar no `/auth/me`).
  - `audit_logs` aceita INSERT com `tenant_id NULL` (ex.: falha de login), que ninguém no app consegue ler.
- **Jobs do n8n** chamam a API com *token de serviço* do tenant (`Authorization: Bearer pfs_…`), com permissões do papel associado. Nunca acessam o banco de negócio diretamente.

## 5. Segurança

| Tema | Decisão |
|---|---|
| Autenticação | ✅ Argon2id (rehash automático), access token JWT HS256 de 15 min **só em memória** no frontend, refresh token opaco rotativo em cookie `HttpOnly; SameSite=Strict; Path=/api/v1/auth` (`Secure` obrigatório em produção). Reuso de refresh já rotacionado revoga a família inteira (detecção de roubo). Login com resposta idêntica para e-mail inexistente e senha errada (inclusive no tempo, via hash fictício). |
| Rate limit de login | ✅ Redis, 3 chaves: conta+IP (5/15 min), só IP (20/15 min) e só conta (20/15 min; barra IP forjado). **Fail-open** se o Redis cair (decisão consciente: o Argon2 continua limitando; o health acusa). |
| Autorização | ✅ RBAC: papéis de sistema `owner > admin > operator > viewer` com `rank`. Permissões carregadas do banco **a cada requisição**, então rebaixar, desativar ou remover vale na hora. Só se gerencia ou atribui papel de rank menor que o próprio (exceto owner); ninguém altera o próprio acesso. |
| Credenciais de terceiros | ✅ Módulo pronto (`core/crypto.py`): AES-256-GCM, keyring versionado (`CREDENTIALS_ENCRYPTION_KEYS`), AAD amarrando o ciphertext à linha e coluna, detecção de blob a rotacionar. Primeiro uso na Sprint 2 (contas de marketplace). Sem chave configurada, o erro é explícito (`CryptoNotConfiguredError`). |
| Tokens de serviço | ✅ Criados por quem tem `service_tokens:manage`, exibidos **uma vez**, guardados como SHA-256, com expiração opcional e revogação imediata. Não podem ter papel owner nem acessar rotas exclusivas de pessoas. |
| Convites | ✅ Link `/convite#token=…`: o token vai no **fragmento**, que não chega a logs de servidor, e o frontend o remove do histórico. Validade de 72h, reenvio invalida o anterior, uso único. |
| Proxy reverso e IP do cliente | ⚠️ A API só confia em `X-Forwarded-For` vindo da sub-rede interna (`FORWARDED_ALLOW_IPS`). O Next.js **preserva** um `X-Forwarded-For` enviado pelo cliente; por isso o **Nginx de produção precisa sobrescrevê-lo** (`proxy_set_header X-Forwarded-For $remote_addr;`). Sem isso, o rate limit por IP pode ser contornado (o limite por conta continua valendo). |
| Segredos | `.env` fora do git; segredos tipados como `SecretStr`; redação nos logs. |
| Webhooks | Validação de assinatura HMAC (Meta: `X-Hub-Signature-256`; Telegram: `secret_token`) e janela de tempo. |
| Rate limiting geral | Login e aceite de convite já limitados (ver acima). Limites por tenant/plano nas rotas de negócio entram junto com elas (Sprint 2+). Cotas de plano já aplicadas a usuários e tokens. |
| Redirecionamento | `/r/{code}` só redireciona para URLs já cadastradas e validadas contra a allowlist de domínios do marketplace. Nunca para uma URL vinda da query string (evita open redirect). |
| XSS / SQLi | ORM com parâmetros vinculados; React escapa por padrão; conteúdo gerado pela IA é tratado como texto e escapado por canal (HTML do Telegram, texto do WhatsApp). |
| Exposição de rede | Todas as portas em `127.0.0.1`; em produção só o Nginx abre 80/443. A UI do n8n fica atrás de autenticação própria e restrição por IP ou VPN. |
| Backups | `pg_dump` diário, cifrado, com cópia fora da VPS e retenção de 7 diários e 4 semanais. Teste de restauração mensal (Sprint 6). |

## 6. Marketplaces, captura e preços (Sprint 2)

- **Contrato único** (`integrations/marketplaces/base.py`): `check()`, `search()`, `get_items()` devolvendo `NormalizedItem`. Falhas viram `MarketplaceError` com código estável (`authentication_failed`, `access_denied`, `rate_limited`, `daily_quota_exceeded`, `provider_unavailable`, `invalid_response`…), e cada código define o novo status da conta. Cada adapter declara `verified_live` e suas capacidades (ex.: Amazon sem avaliações). Campo que a API não devolve fica `None`, nunca é estimado.
- **HTTP de integração** (`integrations/http.py`): timeout, até 2 retries só em erro transitório (429/5xx/rede) respeitando `Retry-After`, throttle por conta via Redis (Amazon 1/s, ML 5/s) e cota diária local (Amazon 8.640). Corpo e cabeçalhos nunca são logados.
- **Credenciais**: cifradas com AES-GCM (AAD = id da conta), decifradas só em memória no momento do uso. Amazon: credenciais por conta, cadastradas na UI. Mercado Livre: **um app da plataforma** (env) e OAuth por conta, com `state` de uso único no Redis (10 min) e refresh token de uso único persistido imediatamente.
- **Pipeline** (`services/catalog.py`): produto global por (marketplace, id); oferta por (tenant, produto); toda leitura vira observação no histórico (repetição idêntica em menos de 10 min é ignorada); cada execução gera um `sync_runs` com contagens e erro classificado. Execuções agendadas usam trava por tenant no Redis, com **fail-closed** se o Redis cair (não roda duas vezes).
- **Inteligência de preços** (`services/pricing.py`, funções puras): status do preço (`unverified` → `confirmed`, ou `needs_review` em variação ≥ 50%); referência = mediana dos **nossos** preços em 30 dias (≥ 2 leituras com ≥ 24h de diferença) ou preço de lista da API; desconto só com preço confirmado, em estoque e ≥ 1%. Constraint no banco: não existe desconto sem referência rastreável. Preço com mais de 60 min é marcado como desatualizado.
- **URLs de produto**: só `https` em domínios oficiais (allowlist); encurtadores não são seguidos (evita SSRF e redirecionamento malicioso).
- **n8n**: WF-01 (15 min) e WF-02 (30 min) só chamam `POST /automation/...` com token de serviço; toda a lógica fica na API.

## 7. Distribuição (canais, travas, piloto)

- **Canais:** Telegram (Bot API oficial; token cifrado) e **WhatsApp por QR (Baileys, NÃO oficial)**. O WhatsApp é um serviço Node separado (`services/whatsapp`), atrás do profile `whatsapp` do compose, só na rede interna e com token. Ele só envia para grupos e lista os grupos da própria conta; **não lê mensagens**. O canal só pode ser criado com o aceite literal do termo de risco, registrado no banco (`risk_acknowledged_at/by`) e protegido por `CHECK`.
- **Portão** (`services/dispatch.py`), em ordem:
  1. Conferência da oferta, **nunca ignorável**: preço presente, não "a revisar", verificado há ≤ 60 min, em estoque, link montado a partir do produto com a **nossa** tag e domínio oficial.
  2. Duplicidade no mesmo dia, nunca ignorável e checada **antes** do envio.
  3. Repetição em N dias.
  4. Travas por canal: janela (inclusive virando a meia-noite), limite diário e intervalo.
  5. Modo teste: simula tudo e registra como `simulated`.
- **Concorrência:** trava por canal no Redis (fail-closed) serializa envios; índice único parcial `(tenant, offer:destino:dia)` é a última barreira; `publications` é imutável para o app.
- **Mensagens** (`services/messages.py`): variáveis com remoção da linha quando o valor é vazio (desconto só se validado); conversão para HTML do Telegram sem tocar nos links.
- **Piloto** (`POST /automation/publications/run`, WF-06): por destino com envio automático, candidatos com preço **confirmado** e recente, filtrados pelas regras do destino e ordenados por desconto validado.
- **Leitor de página** (`integrations/page_reader.py`): só domínios oficiais, redirecionamentos só dentro da allowlist, limite de 3 MB, ritmo por loja; preço com origem `page`; captcha vira erro explícito.

## 8. Frontend

- Next.js 16 (App Router, `cacheComponents`), React 19.3, Tailwind 4, TypeScript estrito. Saída `standalone` em imagem Node 24 não-root.
- **Mesma origem:** o Next faz rewrite de `/api/v1/*` para a API. Não há CORS, e o cookie de refresh fica `SameSite=Strict`. Rewrites são resolvidos no build: `API_INTERNAL_URL` é argumento de build da imagem.
- Sessão: `AuthProvider` restaura a sessão via refresh ao abrir o app. O cliente HTTP (`lib/api.ts`) renova o token em 401 com **refresh single-flight**: requisições paralelas não disparam a detecção de reuso.
- Componentes próprios (`components/ui.tsx`): Button, Field, Input, Select, Alert, Badge, Table, diálogo de confirmação (`<dialog>` nativo) e exibição de segredo de uso único. Paleta neutra com uma cor de marca, sem gradientes. Não usamos biblioteca externa de UI: o conjunto é pequeno e evita dependência. Adotar o shadcn/ui segue possível, porque ele usa o mesmo modelo.
- **O menu só mostra telas que funcionam**, filtradas por permissão. Os módulos futuros entram conforme forem entregues.
- Cabeçalhos: `X-Frame-Options: DENY`, `nosniff`, `Referrer-Policy`, `Permissions-Policy`, sem `X-Powered-By`. CSP com nonce fica para a Sprint 6.

## 9. Rastreamento de cliques

Link publicado → `https://<dominio>/r/{short_code}` → registra `click_event` (sem IP em claro: hash com sal rotativo, por LGPD) → `302` para o link de afiliado oficial.

> ⚠️ É preciso confirmar se cada programa de afiliados permite redirecionar por domínio próprio (o "cloaking" é restrito em alguns). Se não permitir, o rastreamento interno fica desativado para aquele marketplace e usamos só as tags e etiquetas oficiais. Ver [PRODUCT_REQUIREMENTS.md §7](PRODUCT_REQUIREMENTS.md#7-riscos-e-dependências-externas).

## 10. Inteligência artificial

- Prompts versionados no banco (`prompt_templates`) com `version` e template por categoria.
- Saída em JSON validada por schema Pydantic. Se a resposta for inválida, a copy é rejeitada e não publicada.
- **Grounding obrigatório:** o prompt recebe só fatos validados (título, preço atual, preço anterior *se verificado*, avaliações *se vierem da API*). Um validador pós-geração confere que todo número presente na copy existe nos fatos de entrada; se não existir, a copy é rejeitada.
- **Custo:** modelo pequeno por padrão, cache por `(produto, preço, template_version)` e fallback para template determinístico sem IA.

## 11. Infraestrutura e custo

| Item | Escolha | Custo estimado/mês |
|---|---|---|
| VPS | 2–4 vCPU, 4–8 GB RAM, 80 GB SSD | R$ 60–150 |
| Backup externo | object storage S3-compatível | R$ 5–20 |
| Domínio + TLS | Let's Encrypt | ~R$ 5 |
| OpenAI | modelo pequeno + cache, com teto por tenant | R$ 20–80 (depende do volume) |
| WhatsApp Cloud API | cobrança por mensagem de template | **variável, ver risco R3** |
| **Total sem WhatsApp** | | **≈ R$ 90–255** |

A VPS de 4 GB comporta Postgres, Redis, API, n8n, Next.js e Nginx com folga para o MVP.

## 12. Decisões registradas (ADR resumido)

| # | Decisão | Motivo |
|---|---|---|
| 001 | Lógica na API; n8n só orquestra | testabilidade, auditoria, n8n substituível |
| 002 | Postgres único com dois bancos (`promofacil`, `n8n`) e papéis separados | custo; isolamento de privilégios |
| 003 | RLS com `FORCE` e papel de runtime sem `BYPASSRLS` | defesa em profundidade contra vazamento entre tenants |
| 004 | SQLAlchemy síncrono | simplicidade; volume baixo |
| 005 | Nginx fica para a sprint de deploy | não agrega no ambiente local |
| 006 | Metabase fora do MVP | dashboard próprio cobre o necessário; economiza RAM |
| 007 | Portas do host configuráveis e presas em 127.0.0.1 | evita conflito local e exposição acidental |
| 008 | n8n fixado em `2.50.5` (estável), sem tags `v3-rc` | estabilidade |
| 009 | Tenant embutido no prefixo dos tokens opacos | autenticar dentro do RLS sem papel `BYPASSRLS` |
| 010 | Papéis e permissões lidos do banco a cada requisição, fora do JWT | revogação imediata; custo de uma query pequena |
| 011 | Papéis de sistema globais (sem papéis customizados por tenant por ora) | simplicidade; tabela já tem `rank` e pode ganhar `tenant_id` depois |
| 012 | Cadastro aberto desligado (`REGISTRATION_ENABLED=false`); bootstrap via CLI | evita abuso antes da fase SaaS |
| 013 | Rate limit fail-open | indisponibilidade do Redis não derruba o login |
| 014 | Frontend e API na mesma origem via rewrite do Next | sem CORS; cookie `SameSite=Strict` |
| 015 | `products` global só com identidade; título/preço/imagem na oferta do tenant | termos dos programas de afiliados restringem compartilhar dados obtidos por uma conta |
| 016 | Referência de desconto preferencialmente observada por nós (mediana 30d) | preço de lista costuma ser inflado; transparência ao usuário |
| 017 | Mercado Livre: app da plataforma + OAuth por conta | modelo SaaS; clientes não criam apps |
| 018 | Trava de execução agendada fail-closed (sem Redis, não roda) | evita execução duplicada; diferente do rate limit de login (fail-open) |
| 019 | Adapter do ML implementado sem verificação da documentação atual | portal bloqueou leitura automatizada; marcado `verified_live=False`, com risco documentado |
| 020 | **WhatsApp por QR (Baileys) implementado como opt-in**, por decisão do responsável pelo produto, revogando a regra original | risco recai sobre a conta do próprio operador; mitigado com profile desligado, termo de risco registrado, só grupos, sem leitura de mensagens, travas |
| 021 | **Leitura de página da loja implementada como opt-in**, idem | risco de termos (Amazon exige preço via API) assumido pelo operador; preço marcado como `page` |
| 022 | **Não implementados:** espelho de grupos de terceiros com troca de link de afiliado e coleta de agregadores (Promobit/Pechinchou) | desviam comissão e curadoria de outros afiliados/sites e leem mensagens de terceiros sem consentimento (LGPD); alternativa: fontes RSS que descartam itens com tag de outro afiliado |
| 023 | Link de afiliado sempre **montado a partir do produto**, nunca reescrito a partir de link de terceiros | evita desvio de comissão; garante domínio oficial |
| 024 | Duplicidade do dia checada antes do envio e não ignorável | bug encontrado em teste: com travas ignoradas, a oferta era reenviada e só o registro era barrado |
