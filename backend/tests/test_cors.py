from pathlib import Path

import httpx
import psycopg
import pytest
from fastapi import FastAPI


pytestmark = pytest.mark.anyio
LOCAL = "http://127.0.0.1:5500"
LOCALHOST = "http://localhost:5500"
CUSTOM = "https://lab.example.org"
PREVIEW = "https://preview.example.org:8443"
PRIVATE_ERROR = "Traceback: postgresql://user:private-password@db.example.org/lab"


@pytest.mark.parametrize(
    ("configured", "allowed", "blocked"),
    [
        (None, [LOCAL, LOCALHOST], [CUSTOM]),
        (f" {CUSTOM}/, , {PREVIEW} ,*", [CUSTOM, PREVIEW], [LOCAL, LOCALHOST, "https://other.invalid"]),
        ("*", [], [CUSTOM, LOCAL]),
    ],
)
async def test_configured_origins(monkeypatch, configured, allowed, blocked):
    monkeypatch.syspath_prepend(str(Path(__file__).resolve().parents[2]))
    from backend.main import configure_cors, health

    if configured is None:
        monkeypatch.delenv("FRONTEND_ORIGINS", raising=False)
    else:
        monkeypatch.setenv("FRONTEND_ORIGINS", configured)
    app = FastAPI()
    app.get("/health")(health)
    configure_cors(app)
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test") as api:
        for origin in allowed + blocked:
            preflight = await api.options("/solve", headers={
                "Origin": origin,
                "Access-Control-Request-Method": "POST",
                "Access-Control-Request-Headers": "content-type",
            })
            assert preflight.status_code == (200 if origin in allowed else 400)
            response = await api.get("/health", headers={"Origin": origin})
            assert response.status_code == 200
            for result in (preflight, response):
                expected = origin if origin in allowed else None
                assert result.headers.get("access-control-allow-origin") == expected
                assert "access-control-allow-credentials" not in result.headers


async def test_storage_errors_do_not_expose_connection_details(client, monkeypatch):
    from backend import db

    def unavailable():
        raise db.DatabaseUnavailable(PRIVATE_ERROR)

    monkeypatch.setattr(db, "connect", unavailable)
    response = await client.get("/problems/1", headers={"Origin": LOCAL})
    assert response.status_code == 503
    assert response.headers["access-control-allow-origin"] == LOCAL
    assert response.json() == {"detail": "Database temporarily unavailable."}
    result = await client.post("/solve", json={"latex": "x=2"})
    assert result.status_code == 200
    assert "not saved" in result.json()["storage_warning"]
    assert "private-password" not in result.text
    assert "Traceback" not in result.text


@pytest.mark.parametrize("error_type", [psycopg.OperationalError, RuntimeError])
async def test_internal_error_body_is_generic(client, monkeypatch, error_type):
    from backend import db
    from backend.main import app

    def fail():
        raise error_type(PRIVATE_ERROR)

    monkeypatch.setattr(db, "connect", fail)
    transport = httpx.ASGITransport(app=app, raise_app_exceptions=False)
    async with httpx.AsyncClient(transport=transport, base_url="http://test") as api:
        response = await api.get("/problems/1")
    assert response.status_code == 500
    assert response.json() == {"detail": "Internal server error."}


async def test_validation_does_not_echo_invalid_input(client):
    response = await client.post("/solve", json={"latex": "x", "DATABASE_URL": PRIVATE_ERROR})
    assert response.status_code == 422
    assert response.json()["detail"][0]["msg"]
    assert "private-password" not in response.text
    assert "Traceback" not in response.text
