"""Fumaça da stack em execução (docker compose up): API e n8n."""

import httpx
import pytest

from tests.integration.conftest import API_URL, N8N_URL

pytestmark = pytest.mark.stack


def test_api_ready_reports_all_components_ok():
    r = httpx.get(f"{API_URL}/api/v1/health/ready", timeout=10)
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["status"] == "ok"
    assert body["components"]["database"]["detail"].startswith("migration=")
    assert body["components"]["redis"]["status"] == "ok"


def test_n8n_is_up():
    assert httpx.get(f"{N8N_URL}/healthz", timeout=10).status_code == 200
