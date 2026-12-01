import os

import pytest

# Valores sintéticos para testes unitários: nenhum serviço real é contatado,
# pois as dependências externas são substituídas via dependency_overrides.
os.environ.setdefault("APP_ENV", "test")
os.environ.setdefault("DATABASE_URL", "postgresql+psycopg://u:unit-test-pw@127.0.0.1:1/x")
os.environ.setdefault("REDIS_URL", "redis://:unit-test-pw@127.0.0.1:1/0")
os.environ.setdefault("JWT_SECRET", "unit-test-jwt-secret-0123456789abcdef")
os.environ.setdefault("COOKIE_SECURE", "false")


@pytest.fixture
def app():
    from app.main import create_app

    application = create_app()
    yield application
    application.dependency_overrides.clear()


@pytest.fixture
def client(app):
    from fastapi.testclient import TestClient

    with TestClient(app, raise_server_exceptions=False) as c:
        yield c
