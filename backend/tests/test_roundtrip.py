import json
from pathlib import Path

import pytest

FIXTURE = Path(__file__).parent / "fixtures" / "expressions.json"
EXPRESSIONS = json.loads(FIXTURE.read_text(encoding="utf-8"))
pytestmark = pytest.mark.anyio


async def test_health(client):
    response = await client.get("/health")
    assert response.status_code == 200
    assert response.json() == {"status": "ok"}


@pytest.mark.parametrize(
    "expression",
    [
        *EXPRESSIONS,
        {"title": "Whitespace and Unicode", "domain": "math", "latex": "  \\lambda + α\r\n\t"},
    ],
    ids=lambda item: item["title"],
)
async def test_roundtrip(client, database, expression):
    original = expression["latex"]
    payload = {
        "title": expression["title"],
        "domain": expression["domain"],
        "raw_latex": original,
    }
    created = await client.post("/problems", json=payload)
    assert created.status_code == 201
    problem_id = created.json()["id"]
    assert created.json() == {"id": problem_id, **payload}

    stored = database.execute(
        "SELECT convert_to(latex, 'UTF8') FROM problems WHERE id = %s", (problem_id,)
    ).fetchone()
    assert stored == (original.encode("utf-8"),)

    fetched = await client.get(f"/problems/{problem_id}")
    assert fetched.status_code == 200
    assert fetched.json()["raw_latex"] == original
    assert fetched.json() == created.json()


@pytest.mark.parametrize("delimiter", ["$", "$$"])
async def test_rejects_delimiters(client, database, delimiter):
    payload = {
        "title": "Wrapped",
        "domain": "math",
        "raw_latex": delimiter + "x" + delimiter,
    }
    assert (await client.post("/problems", json=payload)).status_code == 422


async def test_missing_problem(client, database):
    assert (await client.get("/problems/0")).status_code == 404
