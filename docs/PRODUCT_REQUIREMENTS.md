# PromoFacil — Requisitos de Produto (PRD)

> Status: rascunho v1 · 2026-11-30

## 1. Problema e proposta

Afiliados gastam horas garimpando ofertas, conferindo se o desconto é real, montando mensagens e postando em vários canais. O resultado é pouco consistente e, muitas vezes, viola regras dos programas de afiliados (preço desatualizado, desconto inventado).

O **PromoFacil** automatiza esse ciclo com garantias: descobre produtos por fontes oficiais, valida preço e disponibilidade, pontua a oportunidade, gera a copy sem inventar fatos e publica nos canais autorizados, medindo cliques e comissões.

## 2. Personas

| Persona | Necessidade | Fase |
|---|---|---|
| **Operador (nós)** | gerar comissão com pouca operação manual | MVP |
| **Afiliado assinante** | mesma automação, com as próprias contas e canais | SaaS (pós-MVP) |
| **Admin da plataforma** | ver a saúde de todos os tenants, planos e limites | SaaS |

## 3. Escopo do MVP (recomendação)

O MVP **valida o objetivo 1 (operação própria)** antes de investir no objetivo 2 (SaaS). A arquitetura já nasce multitenant, mas cobrança, onboarding self-service e gestão de planos ficam para depois de haver resultado medido.

**Dentro do MVP:**
- 1 tenant em operação (nós), com isolamento já ativo.
- Mercado Livre e Amazon, **nos limites do acesso que conseguirmos** (ver R1 e R2).
- **Telegram como canal principal.** A API é gratuita e permite publicar em canais e grupos onde o bot é administrador.
- Scoring, validação de preço, IA com grounding, links e campanhas.
- Dashboard com cliques, publicações e comissões importadas.

**Fora do MVP:** cobrança real, WhatsApp em escala (custo, ver R3), Metabase, marketplaces adicionais.

## 4. Requisitos funcionais (por módulo)

Formato: **ID — requisito** · *critério de aceite*.

### M1 Dashboard
- **DSH-1** — KPIs: produtos, ofertas (identificadas, aprovadas, descartadas), publicações, cliques, vendas atribuídas, comissões aprovadas. · *Cada número tem link para a lista que o origina; não há número sem fonte.*
- **DSH-2** — Painel de saúde mostrando o estado de cada integração e as últimas execuções dos workflows. · *Uma integração `not_configured` aparece como tal, nunca como erro genérico.*

### M2 Marketplaces
- **MKT-1** — Contrato `MarketplaceAdapter` com `search`, `get_items`, `capabilities`, `status`. · *Os testes de contrato rodam para cada adapter.*
- **MKT-2** — Amazon via API oficial vigente para afiliados (Creators API / sucessora da PA-API), conforme elegibilidade. · *Sem credencial ou aprovação, o status é `pending_approval` ou `not_configured`, sem chamadas simuladas.*
- **MKT-3** — Mercado Livre via APIs oficiais e links gerados no portal oficial de afiliados (importação manual ou CSV, se não houver API de geração). · *O link importado é validado contra a allowlist de domínios.*

### M3 Product Discovery
- **DSC-1** — Busca por categoria e palavra-chave, agendada por campanha.
- **DSC-2** — Normalização e deduplicação por `(marketplace, external_id)`. · *Reprocessar a mesma busca não cria duplicata.*
- **DSC-3** — Histórico de consultas e logs por execução.

### M4 Price Intelligence
- **PRC-1** — Cada observação de preço gera uma linha em `price_history`, com fonte e horário.
- **PRC-2** — O desconto só é considerado "validado" se calculado a partir de preços **observados por nós** ou de **preço de referência fornecido pela API oficial**. Nunca é inferido. · *Teste: oferta sem histórico não exibe desconto.*
- **PRC-3** — Preço com idade maior que `max_price_age` (configurável, padrão 1h) bloqueia a publicação até ser revalidado.
- **PRC-4** — Detecção de inconsistência: variação acima do limiar sem confirmação em uma segunda leitura vira `needs_review`.

### M5 Offer Scoring
- **SCR-1** — Nota de 0 a 100 com pesos configuráveis por tenant (padrão 25/20/20/15/10/10). · *A soma dos pesos é 100, garantida por constraint.*
- **SCR-2** — Faixas: ≥90 prioridade, 75–89 normal, 60–74 revisão, <60 descarte.
- **SCR-3** — A nota guarda a decomposição por critério (explicável na UI).
- **SCR-4** — Critério sem dado (por exemplo, sem avaliações) é tratado de forma explícita: peso redistribuído ou nota neutra, configurável. Nunca se inventa dado.

### M6 AI Copywriter
- **AIC-1** — Gera título, descrição, CTA, versões para Telegram e WhatsApp e aviso de afiliado.
- **AIC-2** — Saída em JSON validada; o validador rejeita copy com números ou claims ausentes dos fatos de entrada.
- **AIC-3** — Templates por categoria, versionados.
- **AIC-4** — Fallback determinístico (template sem IA) se a IA falhar ou estourar o orçamento.

### M7 Affiliate Link Manager
- **LNK-1** — CRUD de links por tenant, com marketplace, conta, tag, campanha, produto e status.
- **LNK-2** — Validação de domínio (allowlist) e verificação HTTP periódica. · *Link inválido bloqueia a publicação.*
- **LNK-3** — Histórico de alterações (auditoria).

### M8 Distribution Engine
- **DST-1** — Telegram: publicação com imagem e legenda formatada, guarda o `message_id`, respeita o limite de frequência por canal.
- **DST-2** — WhatsApp (Cloud API oficial): apenas templates aprovados, apenas para contatos com consentimento registrado, com registro de status de entrega via webhook. · *Sem automação de WhatsApp Web e sem envio a grupos, a menos que a conta tenha a capacidade oficialmente habilitada.*
- **DST-3** — Idempotência: constraint única em `(tenant, offer, channel, janela)` impede publicação duplicada.
- **DST-4** — Pré-condições para publicar: preço recente (PRC-3), link válido (LNK-2), copy validada (AIC-2), canal ativo, campanha ativa e dentro da janela de horário.

### M9 Campaign Manager
- **CMP-1** — Campanha com categorias, palavras-chave, canais, horários, frequência, teto diário, pausa e reativação.

### M10 Analytics
- **ANL-1** — Separação explícita entre **cliques internos** (nosso redirect), **vendas atribuídas** (relatório do marketplace) e **comissões aprovadas** (status final do relatório).
- **ANL-2** — Importação de relatórios (CSV ou API, quando houver) com deduplicação.

### M11 Monitoring
- **MON-1** — `workflow_executions` e `workflow_logs` para todo workflow.
- **MON-2** — Alertas (Telegram para o operador) para: integração em erro, token expirando, workflow sem rodar há mais de N vezes o seu intervalo, fila travada.

## 5. Requisitos não funcionais

| Tema | Requisito |
|---|---|
| Segurança | ver ARCHITECTURE §5; sem segredo em log (teste automatizado) |
| Isolamento | RLS obrigatório em toda tabela tenant-scoped; teste de vazamento entre tenants no CI |
| Disponibilidade | MVP com melhor esforço em VPS única; RPO de 24h, RTO de 4h |
| Desempenho | p95 da API < 300 ms nas rotas de leitura do dashboard |
| LGPD | consentimento registrado; IP com hash; exclusão de contato sob pedido; retenção de `click_events` brutos por 13 meses |
| Custo | infraestrutura de R$ 150–300/mês; teto de gasto de IA por tenant |
| Qualidade | toda funcionalidade com teste; CI bloqueia merge se falhar |

## 6. Planos SaaS (hipótese, sem cobrança no MVP)

| Plano | Preço (hipótese) | Canais | Campanhas | Publicações/dia | Usuários |
|---|---|---|---|---|---|
| Starter | R$ 29,90 | 1 | 2 | 20 | 1 |
| Pro | R$ 59,90 | 3 | 10 | 100 | 3 |
| Business | R$ 99,90 | 10 | ilimitadas | 400 | 10 |

> Atenção à margem: se o cliente usar WhatsApp com mensagens pagas pela nossa conta, o custo por mensagem pode superar a mensalidade. **O WhatsApp no SaaS deve usar a conta Meta do próprio cliente**, que paga a Meta diretamente.

## 7. Riscos e dependências externas

| # | Risco / dependência | Impacto | Mitigação | Ação necessária |
|---|---|---|---|---|
| R1 | **Acesso à API da Amazon** (Creators API, que substituiu a PA-API 5, já descontinuada) exige conta de Associados com vendas qualificadas recentes; o acesso é suspenso após 30 dias sem vendas. Limite inicial de 1 TPS e 8.640/dia. A API **não fornece avaliações**. | Discovery da Amazon bloqueado no início | começar pelo ML; adapter Amazon em `pending_approval`; gerar as primeiras vendas com links manuais | **Você:** confirmar o status da conta Associados BR e a elegibilidade à API vigente |
| R2 | **Mercado Livre:** a documentação oficial não pôde ser lida automaticamente (403), e há relatos de que a busca pública (`/sites/MLB/search`) responde 403 para muitos apps. Links de afiliado: sem API pública conhecida (portal). Adapter implementado e marcado como não verificado. | Discovery e links do ML podem exigir passo manual | importação de links via CSV ou formulário; validar escopo do app no DevCenter na Sprint 2 | **Você:** criar app no DevCenter ML e conta no programa de afiliados |
| R3 | **WhatsApp:** canal por QR (não oficial) implementado como opt-in por decisão do produto; risco de banimento do número assumido pelo operador (termo registrado). Para a API oficial (Cloud API): mensagens de marketing são cobradas por mensagem, exigem template aprovado e opt-in, e publicação livre em grupos não é o caso padrão. | custo pode estourar o orçamento; alcance menor que o esperado | Telegram como canal principal; WhatsApp só para lista opt-in pequena, com teto de custo | decisão de produto: confirmar o WhatsApp fora do MVP |
| R4 | **Políticas dos programas de afiliados** sobre canais privados, redirecionamento por domínio próprio, exibição de preço (atualidade) e divulgação de link de afiliado. | descredenciamento da conta e perda de comissões | ler e registrar as regras de cada programa na Sprint 2, implementadas como validações | revisão das políticas antes da 1ª publicação |
| R5 | **Licença do n8n** (Sustainable Use License): uso interno é permitido; oferecer automação a clientes no SaaS exige verificar os termos. | jurídico/comercial na fase SaaS | ADR-001: lógica na API e n8n substituível por scheduler próprio | revisar antes de vender |
| R6 | **IA inventando dados** | dano à reputação e violação de política | grounding com validador numérico e fallback por template | — |
| R7 | **Escopo amplo demais** para validar o negócio | atraso sem receita | MVP enxuto (§3) e métrica de sucesso (§8) | — |

## 8. Métricas de sucesso do MVP

- Ao menos 1 canal no Telegram publicando automaticamente sem duplicatas por 14 dias.
- Zero publicações com preço vencido ou desconto não validado (auditável).
- Primeira comissão aprovada atribuída a uma publicação do sistema.
- Custo mensal dentro de R$ 300.
