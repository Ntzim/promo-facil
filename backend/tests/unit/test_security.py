import time
import uuid

import jwt
import pytest

from app.core import security as sec
from app.core.config import get_settings


@pytest.mark.parametrize(
    "password",
    ["curta", "x" * 129, " espaco-inicial", "aaaaaaaaaaaa", "dono@exemplo.com"],
)
def test_password_policy_rejects(password):
    with pytest.raises(ValueError):
        sec.validate_password_policy(password, email="dono@exemplo.com")


def test_password_policy_accepts_reasonable_password():
    sec.validate_password_policy("Correta-Cavalo-42", email="dono@exemplo.com")


def test_hash_and_verify():
    h = sec.hash_password("Correta-Cavalo-42")
    assert h.startswith("$argon2id$")
    assert sec.verify_password(h, "Correta-Cavalo-42") == (True, False)
    assert sec.verify_password(h, "errada-123456")[0] is False


def test_verify_with_missing_hash_fails_without_error():
    assert sec.verify_password(None, "qualquer-coisa") == (False, False)


def test_opaque_token_roundtrip_and_prefix_check():
    tid = uuid.uuid4()
    tok = sec.new_opaque_token(sec.REFRESH_PREFIX, tid)
    assert sec.parse_opaque_token(tok, sec.REFRESH_PREFIX) == tid
    assert sec.parse_opaque_token(tok, sec.SERVICE_PREFIX) is None
    assert sec.parse_opaque_token(tok + "!", sec.REFRESH_PREFIX) is None
    assert sec.parse_opaque_token(None, sec.REFRESH_PREFIX) is None
    assert sec.hash_token(tok) != sec.hash_token(sec.new_opaque_token(sec.REFRESH_PREFIX, tid))


def test_access_token_roundtrip():
    uid, tid = uuid.uuid4(), uuid.uuid4()
    token, ttl = sec.create_access_token(uid, tid)
    assert ttl == get_settings().access_token_ttl_seconds
    claims = sec.decode_access_token(token)
    assert claims == sec.AccessClaims(user_id=uid, tenant_id=tid)


def _forge(payload, key=None):
    return jwt.encode(payload, key or get_settings().jwt_secret.get_secret_value(), "HS256")


def test_access_token_rejects_expired_wrong_type_wrong_key_and_alg_none():
    now = int(time.time())
    base = {"iss": "promofacil", "sub": str(uuid.uuid4()), "tid": str(uuid.uuid4()),
            "typ": "access", "iat": now, "exp": now + 60}
    assert sec.decode_access_token(_forge(base)) is not None
    assert sec.decode_access_token(_forge({**base, "exp": now - 1})) is None
    assert sec.decode_access_token(_forge({**base, "typ": "refresh"})) is None
    assert sec.decode_access_token(_forge({**base, "iss": "outro"})) is None
    assert sec.decode_access_token(_forge(base, key="k" * 40)) is None
    unsigned = jwt.encode(base, key="", algorithm="none")
    assert sec.decode_access_token(unsigned) is None
    assert sec.decode_access_token("lixo") is None


def test_hash_ip_is_stable_and_not_reversible():
    assert sec.hash_ip("10.0.0.1") == sec.hash_ip("10.0.0.1")
    assert sec.hash_ip("10.0.0.1") != sec.hash_ip("10.0.0.2")
    assert "10.0.0.1" not in sec.hash_ip("10.0.0.1")
    assert sec.hash_ip(None) is None
