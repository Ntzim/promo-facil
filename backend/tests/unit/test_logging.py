import json
import logging

from app.core.logging import REDACTED, JsonFormatter, redact, redact_text, request_id_ctx


def test_redacts_url_credentials():
    out = redact_text("conn postgresql+psycopg://app:supersecret@db:5432/x")
    assert "supersecret" not in out
    assert f"app:{REDACTED}@db" in out


def test_redacts_url_with_empty_user():
    out = redact_text("redis://:r3d1spw@redis:6379/0")
    assert "r3d1spw" not in out
    assert f"redis://:{REDACTED}@redis" in out


def test_redacts_bearer_token():
    out = redact_text("Authorization: Bearer abc.def.ghi")
    assert "abc.def.ghi" not in out


def test_redacts_key_value_pairs():
    out = redact_text("api_key=sk-123 token: 'xyz' password=\"p w\"")
    for leaked in ("sk-123", "xyz", "p w"):
        assert leaked not in out


def test_keeps_non_sensitive_text():
    assert redact_text("produto 123 preço=99.90") == "produto 123 preço=99.90"


def test_redacts_sensitive_dict_keys_recursively():
    out = redact({"user": "ana", "nested": {"access_token": "t0k", "items": [{"secret": "s"}]}})
    assert out["user"] == "ana"
    assert out["nested"]["access_token"] == REDACTED
    assert out["nested"]["items"][0]["secret"] == REDACTED


def test_json_formatter_includes_request_id_and_redacts_extra():
    record = logging.makeLogRecord(
        {"name": "t", "levelname": "INFO", "msg": "hello", "args": None, "api_key": "k-1"}
    )
    token = request_id_ctx.set("req-12345678")
    try:
        line = JsonFormatter().format(record)
    finally:
        request_id_ctx.reset(token)
    data = json.loads(line)
    assert data["msg"] == "hello"
    assert data["request_id"] == "req-12345678"
    assert data["extra"]["api_key"] == REDACTED
    assert "k-1" not in line
