"""Cliente do serviço interno de WhatsApp por QR code (services/whatsapp, Baileys).

⚠️ NÃO OFICIAL. Automatizar o WhatsApp Web viola os Termos do WhatsApp; o número pode ser
banido. O canal só pode ser criado com ciência explícita do risco (registrada no banco) e
nunca é o canal recomendado. Alternativa oficial: WhatsApp Business Platform (Cloud API).

O serviço só ENVIA para grupos e lista os grupos da própria conta. Ele não lê mensagens
(não há "espelho" de grupos de terceiros).
"""

import httpx

from app.core.config import get_settings
from app.integrations.channels.base import ChannelError, SendResult, safe_image_url


class WhatsAppWebClient:
    def __init__(self, session_id: str, client: httpx.Client | None = None):
        s = get_settings()
        if not s.whatsapp_service_url or not s.whatsapp_service_token:
            raise ChannelError("whatsapp_service_not_configured",
                               "Serviço de WhatsApp não configurado (WHATSAPP_SERVICE_URL/TOKEN)")
        self.session_id = session_id
        self._base = s.whatsapp_service_url.rstrip("/")
        self._client = client or httpx.Client(
            timeout=30.0,
            headers={"Authorization": f"Bearer {s.whatsapp_service_token.get_secret_value()}"})

    def _req(self, method: str, path: str, **kw) -> dict | list:
        try:
            resp = self._client.request(method, f"{self._base}/sessions/{self.session_id}{path}",
                                        **kw)
        except httpx.HTTPError as exc:
            raise ChannelError("whatsapp_service_unreachable",
                               "Serviço de WhatsApp indisponível", retryable=True) from exc
        try:
            data = resp.json()
        except ValueError:
            data = {}
        if resp.status_code >= 400:
            code = data.get("error", "whatsapp_error") if isinstance(data, dict) else "whatsapp_error"
            msg = data.get("message", f"HTTP {resp.status_code}") if isinstance(data, dict) else ""
            raise ChannelError(str(code), str(msg)[:200], retryable=resp.status_code >= 500)
        return data

    def connect(self) -> dict:
        return self._req("POST", "/connect")  # type: ignore[return-value]

    def status(self) -> dict:
        """{state: disconnected|waiting_qr|connecting|connected, qr: dataURL|None, number}"""
        return self._req("GET", "")  # type: ignore[return-value]

    def groups(self, refresh: bool = False) -> list[dict]:
        return self._req("GET", "/groups", params={"refresh": "1" if refresh else "0"})  # type: ignore[return-value]

    def send(self, jid: str, text: str, image_url: str | None) -> SendResult:
        data = self._req("POST", "/send", json={"jid": jid, "text": text,
                                                "image_url": safe_image_url(image_url)})
        return SendResult(data.get("message_id") if isinstance(data, dict) else None)

    def logout(self) -> None:
        self._req("DELETE", "")
