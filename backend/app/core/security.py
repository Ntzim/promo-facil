"""Primitivas de segurança: senhas, JWT de acesso, tokens opacos e hash de IP."""

import hashlib
import hmac
import re
import secrets
import uuid
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta

import jwt
from argon2 import PasswordHasher
from argon2.exceptions import InvalidHashError, VerificationError, VerifyMismatchError

from app.core.config import get_settings

# ---------------- senhas ----------------

# Parâmetros padrão do argon2-cffi (perfil RFC 9106 "low memory"): Argon2id.
_hasher = PasswordHasher()
# Usado quando o e-mail não existe, para o tempo de resposta não revelar a existência da conta.
_DUMMY_HASH = _hasher.hash(secrets.token_urlsafe(16))

PASSWORD_MIN = 10
PASSWORD_MAX = 128  # limita custo de hashing (DoS)


def validate_password_policy(password: str, email: str | None = None) -> None:
    if not PASSWORD_MIN <= len(password) <= PASSWORD_MAX:
        raise ValueError(f"A senha deve ter entre {PASSWORD_MIN} e {PASSWORD_MAX} caracteres")
    if password.strip() != password or not password.strip():
        raise ValueError("A senha não pode começar ou terminar com espaços")
    if email and password.lower() == email.lower():
        raise ValueError("A senha não pode ser igual ao e-mail")
    if len(set(password)) < 4:
        raise ValueError("A senha é repetitiva demais")


def hash_password(password: str) -> str:
    return _hasher.hash(password)


def verify_password(password_hash: str | None, password: str) -> tuple[bool, bool]:
    """Retorna (válida, precisa_rehash). Com hash None, gasta o mesmo tempo e falha."""
    try:
        _hasher.verify(password_hash or _DUMMY_HASH, password)
    except (VerifyMismatchError, VerificationError, InvalidHashError):
        return False, False
    if password_hash is None:
        return False, False
    return True, _hasher.check_needs_rehash(password_hash)


# ---------------- tokens opacos ----------------
# Formato: <prefixo>_<tenant_id hex>_<segredo>. O tenant no prefixo permite buscar o
# token já dentro do contexto RLS do tenant, sem papel privilegiado. Só o hash é salvo.

REFRESH_PREFIX = "pfr"
INVITE_PREFIX = "pfi"
SERVICE_PREFIX = "pfs"
_OPAQUE = re.compile(r"^(pf[a-z])_([0-9a-f]{32})_([A-Za-z0-9_\-]{40,64})$")


def new_opaque_token(prefix: str, tenant_id: uuid.UUID) -> str:
    return f"{prefix}_{tenant_id.hex}_{secrets.token_urlsafe(32)}"


def parse_opaque_token(token: str | None, prefix: str) -> uuid.UUID | None:
    """Devolve o tenant_id embutido, ou None se o formato/prefixo não confere."""
    if not token:
        return None
    m = _OPAQUE.match(token)
    if not m or m.group(1) != prefix:
        return None
    return uuid.UUID(hex=m.group(2))


def hash_token(token: str) -> bytes:
    # Tokens têm 256 bits de entropia: SHA-256 é suficiente (não precisa de KDF lento).
    return hashlib.sha256(token.encode()).digest()


def token_display_prefix(token: str) -> str:
    """Trecho não secreto para identificar o token na UI."""
    return token.rsplit("_", 1)[-1][:8]


# ---------------- JWT de acesso ----------------

JWT_ALG = "HS256"
JWT_ISSUER = "promofacil"


@dataclass(frozen=True)
class AccessClaims:
    user_id: uuid.UUID
    tenant_id: uuid.UUID


def create_access_token(user_id: uuid.UUID, tenant_id: uuid.UUID) -> tuple[str, int]:
    s = get_settings()
    now = datetime.now(UTC)
    payload = {
        "iss": JWT_ISSUER,
        "sub": str(user_id),
        "tid": str(tenant_id),
        "typ": "access",
        "iat": now,
        "exp": now + timedelta(seconds=s.access_token_ttl_seconds),
        "jti": uuid.uuid4().hex,
    }
    token = jwt.encode(payload, s.jwt_secret.get_secret_value(), algorithm=JWT_ALG)
    return token, s.access_token_ttl_seconds


def decode_access_token(token: str) -> AccessClaims | None:
    try:
        data = jwt.decode(
            token,
            get_settings().jwt_secret.get_secret_value(),
            algorithms=[JWT_ALG],
            issuer=JWT_ISSUER,
            options={"require": ["exp", "iat", "sub", "tid", "typ", "iss"]},
        )
        if data.get("typ") != "access":
            return None
        return AccessClaims(user_id=uuid.UUID(data["sub"]), tenant_id=uuid.UUID(data["tid"]))
    except (jwt.PyJWTError, ValueError):
        return None


# ---------------- privacidade ----------------


def hash_ip(ip: str | None) -> str | None:
    """IP pseudonimizado (LGPD): HMAC com chave derivada do segredo da aplicação."""
    if not ip:
        return None
    key = hmac.new(
        get_settings().jwt_secret.get_secret_value().encode(), b"ip-hash-v1", hashlib.sha256
    ).digest()
    return hmac.new(key, ip.encode(), hashlib.sha256).hexdigest()[:32]
