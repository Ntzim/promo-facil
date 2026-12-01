# Marketplaces: guia de configuração

> Para quem opera a plataforma. Siga na ordem. Tudo aqui é configuração: o código já está pronto e testado com simulações. O que **só** pode ser confirmado com credenciais reais está marcado com 🔎.

## Situação atual

| Integração | Código | Validação real | O que falta |
|---|---|---|---|
| Amazon (Creators API) | ✅ pela documentação oficial | Parcial: o endpoint de token real foi contatado e recusou credenciais fictícias com 401, tratado corretamente | Credenciais reais aprovadas |
| Mercado Livre | ✅ pelo contrato público histórico | Nenhuma: o portal de desenvolvedores bloqueou a leitura automatizada da documentação | App no DevCenter + autorização |
| n8n (WF-01, WF-02) | ✅ importados e executados contra a API real | ✅ | Seu token de serviço na credencial |

Enquanto algo não estiver configurado, a interface mostra o estado explícito ("Não configurada", "Aguardando autorização", "Não testada"…) e **nenhuma chamada externa é feita**.

---

## 1. Amazon

### Pré-requisitos (dependem da Amazon)
1. Conta no **Amazon Associados Brasil** aprovada, com a **partner tag** (ID de rastreamento, ex.: `minhaloja-20`).
2. Acesso à **Creators API**. Segundo a documentação oficial, exige conta de Associados com **vendas qualificadas recentes**, e o acesso é suspenso após 30 dias seguidos sem vendas. Contas novas podem ficar sem acesso até gerar as primeiras vendas pelos links manuais.
3. No painel do Associados, gere as credenciais da Creators API: **Credential ID**, **Credential Secret** e a **versão** (3.1 para o Brasil, região "NA").

### Cadastro
1. Acesse **Integrações → Marketplaces → Adicionar conta Amazon**.
2. Preencha nome, partner tag, Credential ID, Credential Secret e versão 3.1.
3. Clique em **Testar conexão**. Ela faz 1 busca mínima.
   - `Ativa`: pronto.
   - `Credencial expirada`: credenciais erradas ou acesso não liberado.
   - `Parcial`: credencial aceita, mas algum recurso foi negado (ex.: marketplace/tag).

### Limites aplicados pela plataforma
1 chamada/s e 8.640 chamadas/dia por conta (limite inicial documentado). A plataforma respeita isso sozinha e para antes de estourar (`daily_quota_exceeded`).

### 🔎 Confirmar no primeiro uso real
- O valor do marketplace brasileiro (`www.amazon.com.br`). A documentação só mostra o exemplo `www.amazon.co.uk`.
- O nome do bloco de resultados do `getItems` (implementado como `itemsResult.items`).
- Se algum desses divergir, o erro aparece em **Captura → Execuções recentes** com o código `invalid_response`, e o ajuste é pontual em `backend/app/integrations/marketplaces/amazon.py`.

### O que a Amazon NÃO fornece
Avaliações de clientes: a Creators API não as devolve. O sistema nunca inventa esse dado, e o critério de avaliações do scoring (Sprint 3) tratará a ausência explicitamente.

---

## 2. Mercado Livre

O modelo é **um app da plataforma** (registrado por você no DevCenter) e **cada conta autoriza o próprio acesso** via OAuth. É o modelo certo para o SaaS: clientes não precisam criar apps.

### Passo 1: criar o app (uma vez)
1. Acesse o DevCenter do Mercado Livre (developers.mercadolivre.com.br) e crie uma aplicação.
2. **Redirect URI:** `https://SEU-DOMINIO/api/v1/integrations/mercadolivre/callback`
   - O Mercado Livre exige uma URL pública. Em desenvolvimento local, use um túnel HTTPS (ex.: Cloudflare Tunnel) apontando para `http://127.0.0.1:3010`.
3. Anote o **Client ID** e o **Client Secret**.
4. 🔎 Confira os escopos/permissões do app: leitura de itens e de busca.

### Passo 2: configurar o servidor
No `.env`:
```
MERCADOLIVRE_CLIENT_ID=...
MERCADOLIVRE_CLIENT_SECRET=...
MERCADOLIVRE_REDIRECT_URI=https://SEU-DOMINIO/api/v1/integrations/mercadolivre/callback
APP_PUBLIC_URL=https://SEU-DOMINIO
```
Depois: `docker compose up -d api`.

### Passo 3: conectar a conta
1. **Marketplaces → Mercado Livre → Adicionar**, e depois **Autorizar**.
2. Você é levado ao Mercado Livre, aprova o acesso e volta para a plataforma com a mensagem de sucesso.
3. **Testar conexão** consulta `/users/me`.

Os tokens ficam cifrados no banco. O refresh token é renovado automaticamente e salvo a cada uso, porque é de uso único.

### 🔎 Riscos a confirmar com a conta real
- **Busca pública restrita:** há relatos de que `/sites/MLB/search` responde 403 para muitos apps. Se acontecer, a conta fica `Parcial`, a execução mostra o motivo, e **a importação por link e a atualização de preços continuam funcionando** (usam consulta por ID). A captura automática por busca no ML ficaria dependente de liberação do Mercado Livre.
- **Links de afiliado:** são gerados no portal oficial do Programa de Afiliados. Não há API pública conhecida para isso, então a importação será manual na Sprint 3. Lembre: o programa exige divulgação em canais públicos.

---

## 3. n8n (WF-01 Captura e WF-02 Preços)

1. Em **Configurações → Tokens de API**, crie um token com papel **Operador** (ex.: "n8n produção"). Copie o valor, que só é exibido uma vez.
2. No n8n (http://127.0.0.1:5678), abra **Credentials → "PromoFacil API"** (tipo *Header Auth*) e defina:
   - Name: `Authorization`
   - Value: `Bearer pfs_…` (o token copiado)

   Se a credencial não existir, crie com esse nome e tipo.
3. Os workflows `WF-01 — Product Discovery` (a cada 15 min) e `WF-02 — Price Intelligence` (a cada 30 min) já estão no n8n local. Em outra instalação:
   ```bash
   docker compose exec n8n sh -c 'for f in /workflows/*.json; do n8n import:workflow --input="$f"; done'
   ```
4. Teste com **Execute workflow** e então ative os dois.

Rodar mais vezes que o necessário é seguro: a API respeita o intervalo de cada busca e trava execuções concorrentes do mesmo tenant.

> Limitação conhecida: cada token de serviço pertence a um tenant. Para a fase SaaS (vários clientes), entra um endpoint de sistema que percorre os tenants (planejado na Sprint 6), e um único par de workflows atende todos.

---

## 4. Diagnóstico rápido

| Status da conta | Significado | O que fazer |
|---|---|---|
| Não configurada | Falta credencial ou app da plataforma | Siga os passos acima |
| Aguardando autorização | Conta ML criada, OAuth não concluído | Clique em Autorizar |
| Não testada | Credenciais salvas, nunca testadas | Testar conexão |
| Ativa | Última chamada OK | — |
| Parcial | Parte dos recursos negada (ex.: busca ML) | Veja o detalhe; consulta por ID segue |
| Credencial expirada | Credencial recusada ou autorização revogada | Recadastre ou reautorize |
| Com erro | Falha não classificada | Veja **Captura → Execuções recentes** |

Erros de servidor:
- `crypto_not_configured`: falta `CREDENTIALS_ENCRYPTION_KEYS` no `.env` (gere com `docker compose exec api python -m app.cli generate-key`).
- `credentials_unreadable`: a chave de criptografia foi trocada sem rotação. Recadastre a conta.
