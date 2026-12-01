# PromoFacil — Modelo de Dados

> Status: **parcialmente implementado.** Migrations aplicadas: `0001` (primitivas), `0002` (identidade, multitenancy, RBAC, auditoria, planos) `0003` (marketplaces, catálogo, ofertas, preços, captura) e `0004` (canais, destinos, configurações de envio, publicações; origem `page` no histórico). As tabelas marcadas com ✅ existem; as demais são projeto para as próximas sprints.
>
> Garantias verificadas por testes de integração: RLS forçado em toda tabela com `tenant_id`, nenhum dado visível sem contexto, escrita entre tenants bloqueada, grants restritos, migrations reversíveis (downgrade até a base e upgrade até a head) e **models sem drift em relação às migrations**.

## 1. Convenções

- PK `id uuid DEFAULT gen_random_uuid()` (nativo no PG 13+).
- `created_at timestamptz NOT NULL DEFAULT now()`, `updated_at timestamptz NOT NULL DEFAULT now()` com trigger `set_updated_at()`.
- Dinheiro em `numeric(12,2)` com moeda em `char(3)` (`BRL`). Nunca `float`.
- Enums como `text` com `CHECK` (mais fácil de migrar que `ENUM` nativo).
- Nomes de constraints seguem a convenção em [`app/db/base.py`](../backend/app/db/base.py).
- Exclusão: soft delete (`deleted_at`) apenas onde houver requisito de auditoria; nos demais casos, FK com `ON DELETE` explícito.
- Toda mudança de schema passa por migration do Alembic, revisada e reversível.

## 2. Escopo: global × tenant

| Escopo | Tabelas |
|---|---|
| **Global, só leitura para o app** (seed via migration) | `permissions`, `roles`, `role_permissions`, `subscription_plans` ✅ |
| **Global, só inserção** | `products` ✅ (identidade; o app não altera nem apaga) |
| **Global com escrita** (sem RLS, acesso só pelo serviço de autenticação) | `users` ✅ (sem DELETE para o app: LGPD prevê anonimização, não exclusão física) |
| **Tenant** (`tenant_id NOT NULL` + RLS forçado) | todas as demais |
| **Raiz** | `tenants` ✅ (RLS: tenant corrente + tenants em que o usuário corrente é membro; sem DELETE para o app) |

`products` é um **catálogo de identidade**: guarda só `(marketplace, external_id)`, URL canônica e dados estáveis. Preço, título comercial e imagens obtidos pela credencial de um tenant ficam em tabelas **do tenant** (`offers`, `price_history`). Os programas de afiliados costumam restringir o compartilhamento de dados obtidos por uma conta com terceiros, e esse desenho evita esse problema.

## 3. Primitivas (migration 0001, já aplicada)

```sql
app_current_tenant_id() RETURNS uuid  -- NULLIF(current_setting('app.tenant_id', true), '')::uuid
app_current_user_id()   RETURNS uuid  -- idem para app.user_id (migration 0002)
set_updated_at()        RETURNS trigger
```

Extensão `citext` (e-mails sem diferenciar maiúsculas), criada na `0002`.

## 4. Política RLS padrão (para toda tabela tenant-scoped)

```sql
ALTER TABLE <t> ENABLE ROW LEVEL SECURITY;
ALTER TABLE <t> FORCE ROW LEVEL SECURITY;
CREATE POLICY tenant_isolation ON <t>
  USING      (tenant_id = app_current_tenant_id())
  WITH CHECK (tenant_id = app_current_tenant_id());
```

Sem `app.tenant_id` definido, a função retorna NULL e a consulta não traz linhas (fail-closed). Um helper de migration (`enable_tenant_rls(table)`) vai padronizar isso, e um teste no CI vai falhar se existir tabela com `tenant_id` sem política.

## 5. Entidades

### Identidade e acesso ✅ (migration 0002)
| Tabela | Colunas principais | Constraints / índices |
|---|---|---|
| `tenants` ✅ | name, slug, status (`active`/`suspended`/`cancelled`), settings jsonb | `UNIQUE(slug)`; `CHECK` de formato do slug e tamanho do nome |
| `users` ✅ | email `citext`, password_hash (argon2id), full_name, status, last_login_at | `UNIQUE(email)`. Um usuário pode estar em vários tenants. MFA: Sprint 6. |
| `tenant_memberships` ✅ | tenant_id, user_id, role_id, status | `UNIQUE(tenant_id, user_id)`; RLS de leitura também libera as associações do próprio usuário |
| `roles` ✅ | code, name, rank | `UNIQUE(code)`. **Diferente do projeto inicial:** só papéis de sistema (owner 100, admin 80, operator 50, viewer 10), sem `tenant_id`. Papéis customizados por tenant ficam para quando houver demanda. |
| `permissions` ✅ | code (`members:invite`…), description | `UNIQUE(code)`; 8 permissões no seed |
| `role_permissions` ✅ | role_id, permission_id | PK composta |
| `invitations` ✅ | tenant_id, email citext, role_id, token_hash, invited_by, expires_at, accepted_at, revoked_at | `UNIQUE(token_hash)`; índice único parcial `(tenant_id, email)` para convites pendentes |
| `refresh_tokens` ✅ | tenant_id, user_id, token_hash, family_id, expires_at, revoked_at, replaced_by_id | `UNIQUE(token_hash)`; índices `(user_id)`, `(family_id)` |
| `service_tokens` ✅ | tenant_id, name, token_prefix, token_hash, role_id, created_by, expires_at, last_used_at, revoked_at | `UNIQUE(token_hash)` |

### Marketplaces e catálogo ✅ (migration 0003)
| Tabela | Colunas principais | Constraints / índices |
|---|---|---|
| `marketplace_accounts` ✅ | tenant_id, marketplace (`amazon`/`mercadolivre`), label, affiliate_tag (partner tag), external_account_id (ex.: user_id do ML), **credentials_enc** bytea + credentials_key_version, status (IntegrationStatus), status_detail, token_expires_at, last_checked_at | `UNIQUE(tenant_id, marketplace, label)`; `CHECK` credencial e versão juntas |
| `products` ✅ | marketplace, external_id (ASIN / MLB…), created_at | `UNIQUE(marketplace, external_id)`. **Só identidade**: título, preço e imagem ficam na oferta do tenant |
| `discovery_searches` ✅ | tenant_id, marketplace_account_id (CASCADE), name, keywords, category_id, max_results (1–50), interval_minutes (15 min–7 dias), active, last_run_at, next_run_at | `CHECK` keywords ou categoria; índice `(tenant_id, active, next_run_at)` |
| `sync_runs` ✅ | tenant_id, kind (`discovery`/`price_refresh`/`manual_import`), trigger (`manual`/`schedule`), status (`running`/`succeeded`/`partial`/`failed`/`skipped`), search_id, marketplace_account_id, items_found/new/updated, error_code, error_detail, started_at, finished_at | índice `(tenant_id, started_at)`. Substitui o `discovery_runs` do projeto inicial e cobre também preços e importação |

`categories` foi adiada: as buscas usam o ID de categoria do próprio marketplace. A tabela entra quando houver segmentação por categoria nas campanhas (Sprint 4).

### Ofertas e preço ✅ (migration 0003)
| Tabela | Colunas principais | Constraints / índices |
|---|---|---|
| `offers` ✅ | tenant_id, product_id, marketplace_account_id (SET NULL), marketplace, external_id, title, product_url, image_url, category_id, currency, current_price, list_price (da API), availability, rating/rating_count (só se a API fornecer), price_checked_at, price_status (`unverified`/`confirmed`/`needs_review`), reference_price, reference_price_source (`observed_median_30d`/`api_list_price`), discount_pct, lowest_price_30d, status | `UNIQUE(tenant_id, product_id)`; **`CHECK` desconto exige referência rastreável**; índices `(tenant_id, price_checked_at)`, `(tenant_id, status)` |
| `price_history` ✅ | tenant_id, offer_id (CASCADE), price (NULL = sem preço na leitura), list_price, currency, availability, source (`discovery`/`refresh`/`manual`), observed_at | índice `(offer_id, observed_at)`; **sem UPDATE para o app** (evidência imutável) |
| `scoring_configs` | tenant_id, weights jsonb, thresholds jsonb, version, active | Sprint 3 |

### Links, IA e conteúdo
| Tabela | Colunas principais | Constraints / índices |
|---|---|---|
| `affiliate_links` | tenant_id, offer_id, marketplace_account_id, campaign_id, url, short_code, tracking_tag, status (`pending`/`valid`/`invalid`/`expired`), last_validated_at, validation_error | `UNIQUE(short_code)`; `UNIQUE(tenant_id, offer_id, campaign_id)` |
| `prompt_templates` | tenant_id (NULL = padrão), category_id, channel, version, body, output_schema jsonb, active | `UNIQUE(tenant_id, category_id, channel, version)` |
| `ai_generations` | tenant_id, offer_id, prompt_template_id, input_facts jsonb, output jsonb, model, tokens_in, tokens_out, cost_usd, validation_status, rejected_reason | índice `(tenant_id, created_at)` |

### Distribuição ✅ (migration 0004)
| Tabela | Colunas principais | Constraints / índices |
|---|---|---|
| `channels` ✅ | tenant_id, type (`telegram`/`whatsapp_web`), name, status, status_detail, external_id (@bot / número), **credentials_enc** (token do bot), risk_acknowledged_at/by | `UNIQUE(tenant_id, type, name)`; **`CHECK` WhatsApp exige aceite de risco** |
| `channel_destinations` ✅ | tenant_id, channel_id (CASCADE), external_id (chat id / JID do grupo), name, active, **auto_enabled**, min_discount_pct, max_price, marketplaces[], keywords[], posts_per_run | `UNIQUE(channel_id, external_id)` |
| `dispatch_settings` ✅ | **PK tenant_id**, test_mode (padrão true), window_start/end, timezone, daily_limit, min_interval_seconds, repeat_after_days, message_template | `CHECK`s de faixa |
| `publications` ✅ | tenant_id, offer_id, channel_id, destination_id, status (`simulated`/`sent`/`failed`/`blocked`), reason_code, detail, message, link_url, price_at_send, external_message_id, dedupe_key, trigger, actor_id | **índice único parcial `(tenant_id, dedupe_key)` para enviadas/simuladas**; **sem UPDATE/DELETE para o app** |

`campaigns`/`campaign_channels` ficaram para depois: as regras por destino cobrem o uso atual (modelo do pega-oferta). `contacts`/`consent_records` só serão necessários para WhatsApp oficial 1:1.

### Analytics
| Tabela | Colunas principais | Constraints / índices |
|---|---|---|
| `click_events` | tenant_id, affiliate_link_id, publication_id, occurred_at, ip_hash, user_agent_family, referrer_host | índice `(tenant_id, occurred_at)`; particionar por mês; retenção de 13 meses |
| `commissions` | tenant_id, marketplace_account_id, external_order_ref, product_external_id, sale_amount, commission_amount, status (`pending`/`approved`/`cancelled`/`paid`), occurred_at, report_import_id, attributed_publication_id | `UNIQUE(tenant_id, marketplace_account_id, external_order_ref, product_external_id)` |
| `report_imports` | tenant_id, marketplace_account_id, file_sha256, period, rows_total, rows_new, status | `UNIQUE(tenant_id, file_sha256)` |

### Operação e auditoria
| Tabela | Colunas principais | Constraints / índices |
|---|---|---|
| `workflow_executions` | tenant_id (NULL = sistema), workflow_code (`WF-01`…), n8n_execution_id, status, started_at, finished_at, items_processed, error_code | índice `(workflow_code, started_at DESC)` |
| `workflow_logs` | execution_id, level, message, context jsonb (já redigido) | índice `(execution_id)` |
| `notifications` | tenant_id, user_id, severity, type, title, body, read_at | índice `(tenant_id, user_id, read_at)` |
| `audit_logs` ✅ | tenant_id (nullable, sem FK para sobreviver à remoção do tenant), actor_type (`user`/`service_token`/`system`/`anonymous`), actor_id, action, entity_type, entity_id, details jsonb (redigido), ip_hash, request_id | só insert (o `promofacil_app` não tem `UPDATE`/`DELETE`); índice `(tenant_id, created_at)` |

### SaaS
| Tabela | Colunas principais | Constraints / índices |
|---|---|---|
| `subscription_plans` ✅ | code, name, price_brl, limits jsonb (`users`, `channels`, `campaigns`, `posts_per_day`, `service_tokens`), active | `UNIQUE(code)`; seed: starter, pro, business (preços hipotéticos) |
| `subscriptions` ✅ | tenant_id, plan_id, status (`trialing`/`active`/`past_due`/`cancelled`), current_period_start, current_period_end | índice único parcial: uma assinatura não cancelada por tenant |
| `payments` | tenant_id, subscription_id, amount, status, provider, provider_ref, paid_at | estrutura pronta; **sem integração de cobrança no MVP** |

## 6. Criptografia de colunas `*_enc`

- AES-256-GCM na aplicação: `nonce(12) || ciphertext || tag`, com `key_version` ao lado.
- Chave-mestra em `CREDENTIALS_ENCRYPTION_KEY` (env/secret), nunca no banco.
- Rotação: nova versão de chave, job de recriptografia e remoção da versão antiga.
- Para buscas exatas (telefone), coluna `*_hash` com HMAC-SHA256 e chave separada.

## 7. Diagrama (núcleo)

```mermaid
erDiagram
  tenants ||--o{ tenant_memberships : has
  users ||--o{ tenant_memberships : joins
  tenants ||--o{ marketplace_accounts : owns
  products ||--o{ offers : "is offered as"
  marketplace_accounts ||--o{ offers : sources
  offers ||--o{ price_history : tracks
  offers ||--o{ affiliate_links : has
  campaigns ||--o{ campaign_channels : targets
  channels ||--o{ campaign_channels : in
  offers ||--o{ publications : "published as"
  channels ||--o{ publications : via
  affiliate_links ||--o{ click_events : receives
  marketplace_accounts ||--o{ commissions : reports
  tenants ||--o{ subscriptions : has
  subscription_plans ||--o{ subscriptions : defines
```
