from fastapi import APIRouter


def test_generates_request_id_when_absent(client):
    r = client.get("/api/v1/health/live")
    assert len(r.headers["X-Request-ID"]) == 32


def test_propagates_safe_request_id(client):
    r = client.get("/api/v1/health/live", headers={"X-Request-ID": "abc-12345678"})
    assert r.headers["X-Request-ID"] == "abc-12345678"


def test_replaces_unsafe_request_id(client):
    unsafe = "<script>alert(1)</script>"
    r = client.get("/api/v1/health/live", headers={"X-Request-ID": unsafe})
    assert r.headers["X-Request-ID"] != unsafe
    assert len(r.headers["X-Request-ID"]) == 32


def test_security_headers(client):
    r = client.get("/api/v1/health/live")
    assert r.headers["X-Content-Type-Options"] == "nosniff"
    assert r.headers["Referrer-Policy"] == "no-referrer"


def test_unhandled_exception_returns_generic_500(app, client):
    router = APIRouter()

    @router.get("/boom")
    def boom():
        raise RuntimeError("detalhe interno token=abc")

    app.include_router(router)
    r = client.get("/boom")
    assert r.status_code == 500
    assert r.json()["error"] == "internal_error"
    assert r.json()["request_id"]
    assert "detalhe interno" not in r.text


def test_unknown_route_is_404(client):
    assert client.get("/api/v1/nao-existe").status_code == 404
