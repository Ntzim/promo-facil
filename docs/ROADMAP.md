# PromoFacil — Roadmap

> Cada sprint só fecha com critérios de saída verificados (testes verdes, documentação atualizada, sem falha crítica aberta).

## Ajuste proposto ao plano original

A Sprint 1 foi dividida em **1A (fundação de infraestrutura, concluída)** e **1B (identidade e multitenancy)**. Os marketplaces da Sprint 2 dependem de tenants, autenticação e credenciais cifradas; começar sem isso geraria retrabalho e risco de vazamento entre tenants.

As **dependências externas têm prazo de aprovação**, então devem ser solicitadas já, em paralelo à 1B (ver tabela no final).

---

## Sprint 1A — Fundação de infraestrutura ✅
- Docker Compose com Postgres 17, Redis 8, n8n 2.50 e API FastAPI, portas restritas a 127.0.0.1.
- Papéis do Postgres separados (owner / app sem BYPASSRLS / n8n) e bancos isolados.
- Alembic com baseline (`app_current_tenant_id()`, `set_updated_at()`).
- Logging JSON com request_id e redação de segredos; handler de erro genérico.
- Health `live` e `ready`.
- 24 testes unitários e 8 de integração.

## Sprint 1B — Identidade, multitenancy e esqueleto do frontend ✅
- Migration `0002`: `tenants`, `users`, `tenant_memberships`, `roles`, `permissions`, `role_permissions`, `invitations`, `refresh_tokens`, `service_tokens`, `audit_logs`, `subscription_plans`, `subscriptions`, com seeds de papéis, permissões e planos.
- `enable_tenant_rls()` e teste que falha se houver tabela com `tenant_id` sem RLS forçado e política; testes de vazamento entre tenants no banco e via API.
- Contexto de tenant por transação (`TenantSession` + `after_begin`).
- Autenticação: login, refresh rotativo com detecção de reuso, logout, convites, cadastro (desligado por padrão) e CLI de bootstrap; Argon2id; rate limit de login.
- RBAC com hierarquia, permissões lidas a cada requisição e limites de plano (usuários, tokens).
- Criptografia AES-256-GCM com keyring versionado.
- Tokens de serviço para o n8n.
- Frontend: login, aceite de convite, visão geral (saúde), organização, equipe, tokens de API e auditoria.
- CI (GitHub Actions): lint, unitários, integração com a stack completa e frontend (lint, tipos, formato, testes, build).
- **Saída verificada:** dono criado via CLI faz login pelo frontend, convida um operador que aceita e entra, e o teste de isolamento passa. Números finais no relatório da sprint.

## Sprint 2 — Marketplaces e captura ✅ (estrutura) · ⏳ validação real
- Contrato de adapter, `IntegrationStatus`, HTTP com retry/throttle/cota; tela de Marketplaces com credenciais cifradas.
- Adapter Amazon Creators API (pela documentação oficial); adapter Mercado Livre (contrato público histórico, **não verificado**) com OAuth por conta.
- `products`, `offers`, `price_history`, `discovery_searches`, `sync_runs`; deduplicação; inteligência de preços.
- Telas Produtos (com histórico) e Captura (buscas e execuções); importação por link.
- WF-01 e WF-02 versionados, importados e executados contra a API real.
- Guia de configuração: [MARKETPLACES.md](MARKETPLACES.md).
- **Pendente (depende de você):** credenciais reais para validar a busca real gravando ofertas. Também fica pendente o levantamento formal das políticas dos programas de afiliados, que passa para o início da Sprint 3, antes de qualquer publicação.

## Antecipado: distribuição (base pega-oferta) ✅
Por decisão do responsável pelo produto, com o pega-oferta (MIT) como referência:
- Canais Telegram (oficial) e WhatsApp por QR (não oficial, opt-in), destinos com regras por grupo.
- Portão de validação, travas, modo teste, publicações imutáveis, piloto automático (WF-06).
- Tag de afiliado do ML (`matt_word` + `matt_tool`), links montados a partir do produto.
- Leitura de produto pela página (opt-in).
- Guia: [CHANNELS.md](CHANNELS.md).
- Não implementado por decisão técnica e ética: espelho de grupos de terceiros e coleta de agregadores (ADR 022).

## Sprint 3 — Inteligência
- Scoring configurável e explicável (WF-03).
- Validação de preço (idade, consistência, desconto só se validado).
- AI Copywriter com prompts versionados, grounding, validador e fallback (WF-04).
- Affiliate Link Manager com allowlist, verificação e short codes (WF-05).
- **Saída:** a oferta passa de `identified` a `approved` com copy válida e link válido, ou é descartada com motivo registrado.

## Sprint 4 — Distribuição (restante)
- Telegram (canal principal): publicação com imagem, frequência, segmentação (WF-06).
- Campanhas: janelas, teto diário, pausa e reativação.
- WhatsApp Cloud API **somente se** houver decisão de produto e conta aprovada: templates, opt-in, webhooks de status.
- **Saída:** 7 dias publicando no Telegram sem duplicatas e sem preço vencido.

## Sprint 5 — Analytics e monitoramento
- Redirect `/r/{code}` com `click_events` (se permitido pelas políticas).
- Importação de relatórios de vendas e comissões (WF-07).
- Dashboard com KPIs que separam cliques, vendas atribuídas e comissões aprovadas.
- WF-08 Monitoring: workflows parados, tokens expirando, alertas no Telegram do operador.

## Sprint 6 — Preparação SaaS
- Limites por plano aplicados; gestão de usuários do tenant.
- Hardening: revisão de segurança, backups cifrados com teste de restauração, política de retenção.
- Nginx + TLS + deploy na VPS; runbook de incidentes.
- Revisão da licença do n8n para uso comercial (R5).
- Documentação de onboarding de clientes.

---

## Dependências externas: iniciar agora

| Dependência | Para quê | Sprint | Responsável |
|---|---|---|---|
| Conta Amazon Associados BR aprovada + elegibilidade à API vigente | discovery e links Amazon | 2 | você |
| App no Mercado Livre DevCenter + cadastro no Programa de Afiliados ML | discovery e links ML | 2 | você |
| Bot do Telegram (@BotFather) + canal de testes | distribuição | 4 (testes antes) | você |
| Chave da OpenAI com limite de gasto configurado | copywriter | 3 | você |
| Meta Business verificado + número no WhatsApp Cloud API | WhatsApp (opcional) | 4 | você, se aprovado |
| VPS e domínio | deploy | 6 (pode antecipar) | você |
