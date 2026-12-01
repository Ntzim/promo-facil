import base64
import os

import pytest

from app.core import crypto
from app.core.config import get_settings


def _k() -> str:
    return base64.b64encode(os.urandom(32)).decode()


def test_roundtrip_with_aad():
    kr = crypto.Keyring.parse(f"1:{_k()}", 1)
    blob = kr.encrypt(b"token-secreto", aad="channels:credentials:abc")
    assert b"token-secreto" not in blob
    assert kr.decrypt(blob, aad="channels:credentials:abc") == b"token-secreto"


def test_same_plaintext_produces_different_ciphertexts():
    kr = crypto.Keyring.parse(f"1:{_k()}", 1)
    assert kr.encrypt(b"x", "a") != kr.encrypt(b"x", "a")


def test_aad_mismatch_fails():
    kr = crypto.Keyring.parse(f"1:{_k()}", 1)
    blob = kr.encrypt(b"segredo", aad="linha-1")
    with pytest.raises(crypto.DecryptionError):
        kr.decrypt(blob, aad="linha-2")


def test_tampering_fails():
    kr = crypto.Keyring.parse(f"1:{_k()}", 1)
    blob = bytearray(kr.encrypt(b"segredo", aad="a"))
    blob[-1] ^= 1
    with pytest.raises(crypto.DecryptionError):
        kr.decrypt(bytes(blob), aad="a")


def test_rotation_old_blobs_still_decrypt_and_flag_rotation():
    k1, k2 = _k(), _k()
    old = crypto.Keyring.parse(f"1:{k1}", 1)
    blob = old.encrypt(b"segredo", "a")
    rotated = crypto.Keyring.parse(f"1:{k1},2:{k2}", 2)
    assert rotated.decrypt(blob, "a") == b"segredo"
    assert rotated.needs_rotation(blob) is True
    assert rotated.needs_rotation(rotated.encrypt(b"segredo", "a")) is False


def test_missing_key_version_fails():
    blob = crypto.Keyring.parse(f"1:{_k()}", 1).encrypt(b"s", "a")
    with pytest.raises(crypto.DecryptionError):
        crypto.Keyring.parse(f"2:{_k()}", 2).decrypt(blob, "a")


@pytest.mark.parametrize(
    "spec,active",
    [
        ("1:" + base64.b64encode(b"curta").decode(), 1),
        ("1:nao-base64!!", 1),
        ("x:" + base64.b64encode(os.urandom(32)).decode(), 1),
        ("1:" + base64.b64encode(os.urandom(32)).decode(), 2),
    ],
)
def test_invalid_keyring(spec, active):
    with pytest.raises(ValueError):
        crypto.Keyring.parse(spec, active)


def test_not_configured_raises_explicit_error(monkeypatch):
    monkeypatch.delenv("CREDENTIALS_ENCRYPTION_KEYS", raising=False)
    monkeypatch.delenv("CREDENTIALS_ENCRYPTION_ACTIVE_VERSION", raising=False)
    get_settings.cache_clear()
    try:
        with pytest.raises(crypto.CryptoNotConfiguredError):
            crypto.get_keyring()
    finally:
        get_settings.cache_clear()
