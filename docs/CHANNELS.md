# Canais e envio: guia de configuração

> Para quem opera a plataforma. Envio = **canal** (bot do Telegram ou número de WhatsApp) → **destinos** (grupos/canais) → **publicações**.

## Como uma oferta é publicada

```
Produto ─► conferência (nunca ignorável) ─► repetição ─► travas do canal ─► modo teste? ─► envio
           preço presente, confirmado     mesmo destino    janela, limite     simula e      Telegram /
           e com até 60 min; em estoque;  hoje: barrado;   diário, intervalo  registra      WhatsApp
           link oficial com a SUA tag     últimos N dias                       sem enviar
```

Tudo vira uma linha em **Operação → Publicações** com status (enviada, simulada, barrada, falhou) e o motivo. Nada é reescrito nem apagado.

## 1. Telegram (oficial, recomendado)

1. No Telegram, fale com o **@BotFather** → `/newbot` → copie o **token**.
2. Adicione o bot ao seu grupo ou canal. Em **canais**, ele precisa ser **administrador** com permissão de postar.
3. **Integrações → Canais → Conectar bot do Telegram**: cole o token. A plataforma valida com o Telegram na hora.
4. Adicione os destinos: `@seucanal` para canais públicos, ou o ID numérico para grupos (ex.: `-1001234567890`). A plataforma confere se o bot enxerga o chat.

## 2. WhatsApp por QR code (NÃO oficial)

> ⚠️ Usa automação do WhatsApp Web (biblioteca Baileys). **Viola os Termos do WhatsApp e o número pode ser banido permanentemente.** Use um número dedicado, ritmo baixo, e só grupos seus ou em que você tem autorização. A alternativa oficial é a WhatsApp Business Platform (Cloud API).

1. Garanta que o `.env` tem `WHATSAPP_SERVICE_TOKEN`. O `python scripts/gen_env.py` já gera esse valor.
2. Suba o serviço, que é **desligado por padrão**:
   ```bash
   docker compose --profile whatsapp up -d --build
   ```
3. **Integrações → Canais → Conectar WhatsApp**: leia e aceite o termo de risco. O aceite fica registrado com data e usuário.
4. Escaneie o QR em *WhatsApp → Aparelhos conectados → Conectar aparelho*.
5. **Escolher grupos do WhatsApp** → "Usar este grupo".

O que o serviço faz e não faz:
- ✅ Conecta por QR, lista os **seus** grupos e **envia** para grupos.
- ❌ **Não lê mensagens.** Não há espelho de grupos de terceiros.
- Roda só na rede interna (sem porta publicada) e exige token. A sessão fica no volume `whatsapp_sessions`.
- **Remover o canal** desconecta o número e apaga a sessão.

## 3. Configurações de envio (Configurações → Envio)

| Opção | Padrão | Observação |
|---|---|---|
| Modo teste | **Ligado** | Simula todo o caminho (inclusive travas) sem enviar. Desligar pede confirmação. |
| Janela | 08:00–22:00 (Brasília) | Pode virar a meia-noite (18:00–02:00). |
| Limite por dia | 30 por canal | Conta enviadas e simuladas. |
| Intervalo mínimo | 180 s por canal | Também protege o número de WhatsApp. |
| Não repetir por | 7 dias | Mesma oferta no mesmo destino. |
| Modelo da mensagem | ver tela | Variáveis: `{titulo} {preco} {preco_de} {desconto} {menor_preco_30d} {loja} {link} {verificado_em}`. Linha com variável vazia é removida. |

No **envio manual** (botão *Divulgar* no produto), dá para desmarcar "Respeitar travas". A conferência da oferta (preço, estoque, tag) e a duplicidade do mesmo dia **nunca** são ignoradas.

## 4. Piloto automático (WF-06)

1. Em **Canais → Configurar** de cada destino, ligue **Envio automático** e defina as regras: desconto mínimo, preço máximo, lojas, termos no título e ofertas por rodada.
2. No n8n, ative o `WF-06 — Distribution Engine` (a cada 5 min). Ele usa a mesma credencial "PromoFacil API" dos outros workflows (ver [MARKETPLACES.md §3](MARKETPLACES.md)).
3. A cada rodada, para cada destino, o piloto escolhe ofertas **com preço confirmado, recente, em estoque e com a sua tag**, priorizando maior desconto validado. Por causa do intervalo, sai no máximo uma oferta por canal a cada rodada.

## 5. Tag de afiliado (obrigatória para enviar)

Em **Marketplaces**, cada conta precisa da tag:
- **Amazon:** partner tag (`minhaloja-20`).
- **Mercado Livre:** `usuario:ID`, ou cole a URL longa do Gerador de Links (com `matt_word=` e `matt_tool=`). O link da sua vitrine (`/social/...`) **não** é tag; a tela avisa.

Sem tag, toda publicação daquela loja é barrada com o motivo "Link sem a sua tag de afiliado".

## 6. Ler produto pela página (sem API)

Em **Produtos → Ler produto pela página da loja**. O preço fica marcado como **lido da página** no histórico.

> ⚠️ Pode violar os termos das lojas. O Amazon Associados exige que preços divulgados venham da API oficial, então divulgar preço lido da página com a sua tag pode suspender a conta. Lojas também bloqueiam leitura automática (captcha), o que é mostrado como erro. Sem estoque declarado na página, a disponibilidade fica "desconhecida" e o envio continua barrado.

## 7. Motivos de bloqueio

| Código | Significado |
|---|---|
| `price_stale` | Preço com mais de 60 min: atualize (WF-02 ou reimportar) |
| `price_needs_review` | Variação brusca aguardando confirmação |
| `unavailable` | Sem estoque ou estoque desconhecido |
| `missing_affiliate_tag` | Conta sem tag, ou link não oficial |
| `duplicate` | Já foi para esse destino hoje |
| `recently_published` | Já foi nos últimos N dias |
| `outside_window` / `daily_limit` / `interval` | Travas do canal |
| `channel_inactive` / `destination_inactive` | Canal desconectado ou destino pausado |
| `channel_busy` | Outro envio no mesmo canal em andamento |
| `telegram_*` / `send_failed` / `not_connected` | Falha no canal (o canal vai para "Com erro" se o token for recusado) |
