# Avisos de terceiros

## pega-oferta

Partes do PromoFacil foram adaptadas do projeto **pega-oferta**
(https://github.com/matheusmongarde/pega-oferta), sob licença MIT:

| Arquivo no PromoFacil | Origem no pega-oferta | O que foi adaptado |
|---|---|---|
| `backend/app/services/affiliate_links.py` | `src/lib/afiliado.ts` | formato da tag do Mercado Livre (matt_word + matt_tool), detecção de tag colada errada, domínios oficiais |
| `backend/app/services/dispatch.py` | `src/lib/disparador.ts` | travas de envio (janela que vira a meia-noite, limite diário, intervalo) e modo teste |
| `backend/app/services/messages.py` | `src/lib/disparador.ts`, editor de mensagem | variáveis de mensagem; legenda do Telegram até 1024 caracteres; links com `_` |
| `backend/app/integrations/page_reader.py` | `src/lib/scraper-og.ts` | extração por JSON-LD/OpenGraph e parse de preço no formato brasileiro |
| `services/whatsapp/src/index.ts` | `servicos/whatsapp/src/index.ts` | conexão por QR (Baileys) e cache de grupos |

Não foram portados, por decisão do projeto: o "espelho" de grupos de terceiros com troca de link
de afiliado e a coleta de agregadores (Promobit, Pechinchou). Ver `docs/ARCHITECTURE.md`, ADR 020–022.

```
MIT License

Copyright (c) 2026 Matheus Mongarde & Comunidade Pega Oferta

Permission is hereby granted, free of charge, to any person obtaining a copy
of this software and associated documentation files (the "Software"), to deal
in the Software without restriction, including without limitation the rights
to use, copy, modify, merge, publish, distribute, sublicense, and/or sell
copies of the Software, and to permit persons to whom the Software is
furnished to do so, subject to the following conditions:

The above copyright notice and this permission notice shall be included in all
copies or substantial portions of the Software.

THE SOFTWARE IS PROVIDED "AS IS", WITHOUT WARRANTY OF ANY KIND, EXPRESS OR
IMPLIED, INCLUDING BUT NOT LIMITED TO THE WARRANTIES OF MERCHANTABILITY,
FITNESS FOR A PARTICULAR PURPOSE AND NONINFRINGEMENT. IN NO EVENT SHALL THE
AUTHORS OR COPYRIGHT HOLDERS BE LIABLE FOR ANY CLAIM, DAMAGES OR OTHER
LIABILITY, WHETHER IN AN ACTION OF CONTRACT, TORT OR OTHERWISE, ARISING FROM,
OUT OF OR IN CONNECTION WITH THE SOFTWARE OR THE USE OR OTHER DEALINGS IN THE
SOFTWARE.
```
