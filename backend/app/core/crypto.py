"""Criptografia de credenciais de terceiros (tokens de marketplace, bots etc.).

AES-256-GCM com chaves versionadas. Formato do blob:

    b"\\x01" | key_version (2 bytes, big-endian) | nonce (12) | ciphertext+tag

O ``aad`` (associated data) amarra o ciphertext ao seu contexto, por exemplo
``"marketplace_accounts:credentials:<id>"``. Copiar o blob para outra linha ou
coluna faz a decifragem falhar.

Rotação: adicione a nova chave em CREDENTIALS_ENCRYPTION_KEYS, mude a versão ativa,
rode a recriptografia (``needs_rotation``) e depois remova a chave antiga.
"""

import base64
import binascii
import os
from dataclasses import dataclass

from cryptography.exceptions import InvalidTag
from cryptography.hazmat.primitives.ciphers.aead import AESGCM

from app.core.config import get_settings

_FORMAT = 1
_HEADER = 3
_NONCE = 12


class CryptoNotConfiguredError(RuntimeError):
    """Chaves ausentes: a funcionalidade que depende de credenciais fica indisponível."""


class DecryptionError(ValueError):
    pass


@dataclass(frozen=True)
class Keyring:
    keys: dict[int, bytes]
    active_version: int

    @classmethod
    def parse(cls, spec: str, active_version: int) -> "Keyring":
        keys: dict[int, bytes] = {}
        for item in filter(None, (p.strip() for p in spec.split(","))):
            version_s, _, b64 = item.partition(":")
            try:
                version = int(version_s)
                key = base64.b64decode(b64, validate=True)
            except (ValueError, binascii.Error) as exc:
                raise ValueError("entrada de chave inválida (esperado 'versão:base64')") from exc
            if not 1 <= version <= 65535:
                raise ValueError("versão de chave fora de 1..65535")
            if len(key) != 32:
                raise ValueError(f"chave da versão {version} deve ter 32 bytes")
            if version in keys:
                raise ValueError(f"versão de chave duplicada: {version}")
            keys[version] = key
        if active_version not in keys:
            raise ValueError("versão ativa não existe no keyring")
        return cls(keys=keys, active_version=active_version)

    def encrypt(self, plaintext: bytes, aad: str) -> bytes:
        nonce = os.urandom(_NONCE)
        ct = AESGCM(self.keys[self.active_version]).encrypt(nonce, plaintext, aad.encode())
        return bytes([_FORMAT]) + self.active_version.to_bytes(2, "big") + nonce + ct

    def decrypt(self, blob: bytes, aad: str) -> bytes:
        if len(blob) < _HEADER + _NONCE + 16 or blob[0] != _FORMAT:
            raise DecryptionError("formato de blob desconhecido")
        version = int.from_bytes(blob[1:3], "big")
        key = self.keys.get(version)
        if key is None:
            raise DecryptionError(f"chave versão {version} indisponível")
        nonce, ct = blob[_HEADER : _HEADER + _NONCE], blob[_HEADER + _NONCE :]
        try:
            return AESGCM(key).decrypt(nonce, ct, aad.encode())
        except InvalidTag as exc:
            raise DecryptionError("falha de autenticação do ciphertext") from exc

    def needs_rotation(self, blob: bytes) -> bool:
        return int.from_bytes(blob[1:3], "big") != self.active_version


def get_keyring() -> Keyring:
    s = get_settings()
    if s.credentials_encryption_keys is None or s.credentials_encryption_active_version is None:
        raise CryptoNotConfiguredError(
            "CREDENTIALS_ENCRYPTION_KEYS/CREDENTIALS_ENCRYPTION_ACTIVE_VERSION não configurados"
        )
    return Keyring.parse(
        s.credentials_encryption_keys.get_secret_value(), s.credentials_encryption_active_version
    )


def generate_key_b64() -> str:
    return base64.b64encode(AESGCM.generate_key(bit_length=256)).decode()
