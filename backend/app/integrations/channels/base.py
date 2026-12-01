"""Contrato dos canais de envio e validação de imagem."""

from dataclasses import dataclass
from urllib.parse import urlsplit


class ChannelError(Exception):
    """Falha de envio com código estável (vai para publications.reason_code)."""

    def __init__(self, code: str, message: str, *, retryable: bool = False):
        super().__init__(message)
        self.code = code
        self.retryable = retryable


@dataclass(frozen=True)
class SendResult:
    external_message_id: str | None


# Imagens só de CDNs oficiais dos marketplaces: o serviço que envia baixa a URL, então uma
# URL arbitrária seria vetor de SSRF.
_IMAGE_HOSTS = ("media-amazon.com", "ssl-images-amazon.com", "mlstatic.com")


def safe_image_url(url: str | None) -> str | None:
    if not url:
        return None
    u = urlsplit(url)
    host = (u.hostname or "").lower()
    if u.scheme != "https" or u.username or u.port not in (None, 443):
        return None
    if not any(host == h or host.endswith(f".{h}") for h in _IMAGE_HOSTS):
        return None
    return url
