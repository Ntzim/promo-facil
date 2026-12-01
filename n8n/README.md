# Workflows n8n

Este diretório guarda os **exports JSON versionados** dos workflows. Ele é montado como somente leitura em `/workflows` no container, para importação. Configuração da credencial: [docs/MARKETPLACES.md §3](../docs/MARKETPLACES.md#3-n8n-wf-01-captura-e-wf-02-preços).

## Regras (valem para todo workflow)

1. **O n8n orquestra; a API decide.** Nós de workflow chamam endpoints de `PROMOFACIL_API_BASE_URL` (`http://api:8000/api/v1`). Nada de SQL direto no banco de negócio e nada de regra de negócio em nó Code.
2. **Nome:** `WF-0X — <Módulo>` (ex.: `WF-01 — Product Discovery`). O arquivo é `wf-0x-<slug>.json`.
3. **Idempotência:** reprocessar precisa ser seguro. Em WF-01 e WF-02 isso é garantido pela API (trava por tenant no Redis + intervalo de cada busca). Endpoints com efeito único (publicação, Sprint 4) exigirão o cabeçalho `Idempotency-Key`.
4. **Erros:** nós HTTP com 3 tentativas e 5 s de espera. A API registra cada execução, com o erro classificado, em `sync_runs` (tela **Captura → Execuções recentes**). O *Error Workflow* comum (WF-08) e os alertas entram na Sprint 5.
5. **Limites:** lote máximo por execução e respeito aos rate limits devolvidos pela API (`429` + `Retry-After`).
6. **Credenciais:** apenas o service token da API fica no n8n. Credenciais de marketplace e canais ficam cifradas na API.
7. **Exportar após alterar:** a UI do n8n não é a fonte da verdade, este diretório é.

| Código | Workflow | Gatilho | Sprint |
|---|---|---|---|
| WF-01 | Product Discovery ✅ `wf-01-product-discovery.json` | a cada 15 min → `POST /automation/discovery/run-due` | 2 |
| WF-02 | Price Intelligence ✅ `wf-02-price-intelligence.json` | a cada 30 min → `POST /automation/prices/refresh` | 2 |
| WF-03 | Offer Scoring | após WF-02 | 3 |
| WF-04 | AI Copywriter | após WF-03 | 3 |
| WF-05 | Affiliate Link Manager | cron + evento | 3 |
| WF-06 | Distribution Engine ✅ `wf-06-distribution-engine.json` | a cada 5 min → `POST /automation/publications/run` | antecipado |
| WF-07 | Performance Tracker | cron + upload de relatório | 5 |
| WF-08 | Monitoring | cron + error workflow | 5 |
