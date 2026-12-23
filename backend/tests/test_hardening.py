import ast
from pathlib import Path

import httpx
import pytest
from fastapi import FastAPI, Request


ROOT = Path(__file__).resolve().parents[2]
ORIGIN = "http://localhost:5500"


@pytest.fixture
def limited(monkeypatch):
    monkeypatch.syspath_prepend(str(ROOT))
    from backend.limits import RequestLimits
    from backend.main import configure_cors

    clock = [1.0]
    api = FastAPI()
    api.add_middleware(RequestLimits, max_bytes=8, solves_per_minute=2, clock=lambda: clock[0])
    configure_cors(api)

    @api.post("/solve")
    @api.post("/problems")
    @api.get("/problems/1")
    async def echo(request: Request):
        return (await request.body()).decode()

    return api, clock


@pytest.mark.anyio
async def test_declared_and_streamed_body_limit(limited):
    app, _ = limited
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test",
                                 headers={"Origin": ORIGIN}) as api:
        assert (await api.post("/problems", content="α" * 4)).json() == "α" * 4
        assert (await api.post("/problems", content="α" * 5)).status_code == 413

        async def chunks():
            yield b"12345678"
            yield b"9"
            pytest.fail("The middleware read past the limit")

        for headers in [{}, {"Content-Length": "1"}]:
            response = await api.post("/problems", content=chunks(), headers=headers)
            assert response.status_code == 413
            assert response.headers["access-control-allow-origin"] == ORIGIN


@pytest.mark.anyio
async def test_solve_budget_expires_and_is_scoped_to_peer(limited):
    app, clock = limited
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test") as api:
        assert (await api.post("/solve")).status_code == 200
        assert (await api.get("/problems/1?auto_solve=true")).status_code == 200
        clock[0] += 10
        blocked = await api.post("/solve", headers={"Origin": ORIGIN, "X-Forwarded-For": "192.0.2.1"})
        assert blocked.status_code == 429
        assert blocked.headers["retry-after"] == "50"
        assert blocked.headers["access-control-allow-origin"] == ORIGIN
        assert (await api.post("/problems")).status_code == 200
        assert (await api.get("/problems/1")).status_code == 200
        other = httpx.ASGITransport(app=app, client=("192.0.2.2", 123))
        async with httpx.AsyncClient(transport=other, base_url="http://test") as peer:
            assert (await peer.post("/solve")).status_code == 200
        clock[0] += 50
        assert (await api.post("/solve")).status_code == 200


@pytest.mark.anyio
async def test_real_api_rejects_oversize_before_validation(client):
    for path in ("/solve", "/problems", "/problems/1/discussions"):
        response = await client.post(path, content=b"x" * 65537)
        assert response.status_code == 413


def test_runtime_sql_uses_literal_statements_and_bound_values():
    for path in (ROOT / "backend").rglob("*.py"):
        if {"tests", ".venv", "__pycache__"}.intersection(path.parts):
            continue
        for call in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
            if not isinstance(call, ast.Call) or not isinstance(call.func, ast.Attribute):
                continue
            if call.func.attr not in {"execute", "executemany"}:
                continue
            location = f"{path.name} line {call.lineno}"
            query = call.args[0]
            assert isinstance(query, ast.Constant) and isinstance(query.value, str), location
            if "%s" in query.value or "%(" in query.value:
                assert len(call.args) > 1, location


@pytest.mark.anyio
async def test_quoted_values_roundtrip_as_data(client, database):
    text = "O'Brien's 50% — %s and %(domain)s"
    payload = {"title": text, "domain": text, "raw_latex": r"\lambda"}
    created = await client.post("/problems", json=payload)
    assert created.status_code == 201
    problem = (await client.get(f"/problems/{created.json()['id']}")).json()
    assert problem == {**payload, "id": created.json()["id"]}
    solved = await client.post("/solve", json={"latex": "x=2", "domain": text})
    assert solved.status_code == 200
    matches = await client.get("/problems/similar", params={"domain": text, "symbols": "x"})
    assert [row["domain"] for row in matches.json()] == [text]
