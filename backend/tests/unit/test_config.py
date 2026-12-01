import pytest
from pydantic import ValidationError

from app.core.config import Settings


def _settings(**overrides):
    base = {
        "database_url": "postgresql+psycopg://u:s3cr3t@h:5432/d",
        "redis_url": "redis://:s3cr3t@h:6379/0",
        "jwt_secret": "j" * 40,
    }
    base.update(overrides)
    return Settings(_env_file=None, **base)


def test_valid_settings():
    assert _settings().database_url.get_secret_value().startswith("postgresql+psycopg://")


def test_rejects_wrong_db_driver():
    with pytest.raises(ValidationError):
        _settings(database_url="postgresql://u:p@h/d")


def test_rejects_invalid_redis_scheme():
    with pytest.raises(ValidationError):
        _settings(redis_url="http://h:6379")


def test_rejects_unknown_environment():
    with pytest.raises(ValidationError):
        _settings(app_env="prod")


def test_secrets_not_exposed_in_repr_or_dump():
    s = _settings()
    assert "s3cr3t" not in repr(s)
    assert "s3cr3t" not in str(s.model_dump())


def test_docs_disabled_in_production():
    assert _settings(app_env="production", cookie_secure=True).docs_enabled is False
    assert _settings(app_env="local").docs_enabled is True


def test_rejects_short_jwt_secret():
    with pytest.raises(ValidationError):
        _settings(jwt_secret="curto")


def test_production_requires_secure_cookie():
    with pytest.raises(ValidationError):
        _settings(app_env="production", cookie_secure=False)
    assert _settings(app_env="production", cookie_secure=True).cookie_secure


def test_encryption_keys_and_version_must_come_together():
    with pytest.raises(ValidationError):
        _settings(credentials_encryption_keys="1:abc")
    with pytest.raises(ValidationError):
        _settings(credentials_encryption_active_version=1)
