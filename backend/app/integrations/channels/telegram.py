"""Telegram Bot API (oficial): https://core.telegram.org/bots/api

- getMe valida o token; getChat valida o destino (o bot precisa estar no grupo/canal,
  e em canais precisa ser administrador para postar).
- sendPhoto aceita legenda de até 1024 caracteres; acima disso, enviamos só o texto
  (lição do pega-oferta). Mensagens de texto vão até 4096.
"""

import httpx

from app.core.config import get_settings
from app.integrations.channels.base import ChannelError, SendResult, safe_image_url

API = "https://api.telegram.org"
CAPTION_MAX = 1024
TEXT_MAX = 4096


class TelegramClient:
    def __init__(self, token: str, client: httpx.Client | None = None):
        self._token = token
        self._client = client or httpx.Client(
            timeout=get_settings().integration_http_timeout_seconds)

    def _call(self, method: str, payload: dict) -> dict:
        try:
            resp = self._client.post(f"{API}/bot{self._token}/{method}", json=payload)
        except httpx.HTTPError as exc:
            raise ChannelError("telegram_unreachable", "Falha de rede ao contatar o Telegram",
                               retryable=True) from exc
        try:
            data = resp.json()
        except ValueError as exc:
            raise ChannelError("telegram_invalid_response", "Resposta inválida do Telegram") \
                from exc
        if resp.status_code == 401:
            raise ChannelError("telegram_unauthorized", "Token do bot inválido ou revogado")
        if resp.status_code == 429:
            raise ChannelError("telegram_rate_limited", "Telegram limitou os envios; tente depois",
                               retryable=True)
        if not data.get("ok"):
            # A descrição do Telegram não contém o token; é segura para mostrar.
            desc = str(data.get("description") or f"HTTP {resp.status_code}")[:200]
            raise ChannelError("telegram_error", f"Telegram recusou: {desc}")
        return data["result"]

    def get_me(self) -> dict:
        return self._call("getMe", {})

    def get_chat(self, chat_id: str) -> dict:
        return self._call("getChat", {"chat_id": chat_id})

    def send(self, chat_id: str, html_text: str, image_url: str | None) -> SendResult:
        image = safe_image_url(image_url)
        if image and len(html_text) <= CAPTION_MAX:
            result = self._call("sendPhoto", {"chat_id": chat_id, "photo": image,
                                              "caption": html_text, "parse_mode": "HTML"})
        else:
            if len(html_text) > TEXT_MAX:
                raise ChannelError("message_too_long", "Mensagem acima de 4096 caracteres")
            result = self._call("sendMessage", {"chat_id": chat_id, "text": html_text,
                                                "parse_mode": "HTML",
                                                "link_preview_options": {"is_disabled": False}})
        return SendResult(str(result.get("message_id")) if result.get("message_id") else None)
