from app.api.v1.health import HealthCheck, get_health_checks


def _ok() -> str:
    return "migration=0001"


def _boom() -> None:
    raise ConnectionError("password=hunter2 host=db")


def test_live_returns_ok(client):
    r = client.get("/api/v1/health/live")
    assert r.status_code == 200
    assert r.json() == {"status": "ok"}


def test_ready_ok_when_all_components_ok(app, client):
    app.dependency_overrides[get_health_checks] = lambda: [
        HealthCheck("database", _ok),
        HealthCheck("redis", lambda: None),
    ]
    r = client.get("/api/v1/health/ready")
    assert r.status_code == 200
    body = r.json()
    assert body["status"] == "ok"
    assert body["components"]["database"]["status"] == "ok"
    assert body["components"]["database"]["detail"] == "migration=0001"
    assert body["components"]["redis"]["status"] == "ok"


def test_ready_503_when_a_component_fails(app, client):
    app.dependency_overrides[get_health_checks] = lambda: [
        HealthCheck("database", _boom),
        HealthCheck("redis", lambda: None),
    ]
    r = client.get("/api/v1/health/ready")
    assert r.status_code == 503
    body = r.json()
    assert body["status"] == "degraded"
    assert body["components"]["database"]["status"] == "error"
    assert body["components"]["redis"]["status"] == "ok"


def test_ready_never_leaks_error_message(app, client):
    app.dependency_overrides[get_health_checks] = lambda: [HealthCheck("database", _boom)]
    r = client.get("/api/v1/health/ready")
    assert r.json()["components"]["database"]["detail"] == "ConnectionError"
    assert "hunter2" not in r.text


def test_ready_with_real_probes_fails_closed_when_services_unreachable(client):
    # Sem override: as URLs de teste apontam para a porta 1 (nada escutando).
    r = client.get("/api/v1/health/ready")
    assert r.status_code == 503
    comps = r.json()["components"]
    assert comps["database"]["status"] == "error"
    assert comps["redis"]["status"] == "error"
    assert "unit-test-pw" not in r.text
