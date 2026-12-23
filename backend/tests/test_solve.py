import json
from pathlib import Path

import anyio
import pytest
from psycopg.types.json import Jsonb


pytestmark = pytest.mark.anyio
FIXTURE = Path(__file__).parent / "fixtures" / "expressions.json"
EXPRESSIONS = {
    item["title"]: item["latex"]
    for item in json.loads(FIXTURE.read_text(encoding="utf-8"))
}


def _counts(database):
    return database.execute(
        "SELECT (SELECT count(*) FROM problems), (SELECT count(*) FROM solutions)"
    ).fetchone()


@pytest.mark.parametrize("origin", ["http://127.0.0.1:5500", "http://localhost:5500"])
async def test_keypad_requests_without_storage(client, monkeypatch, origin):
    monkeypatch.delenv("DATABASE_URL", raising=False)
    headers = {"Origin": origin}
    gaussian = await client.post("/solve", headers=headers, json={
        "latex": EXPRESSIONS["Gaussian integral"], "domain": "math", "symbol_context": {},
    })
    assert gaussian.status_code == 200
    assert gaussian.headers["access-control-allow-origin"] == origin
    result = gaussian.json()
    assert result["final_latex"] == r"\sqrt{\pi}"
    assert result["verification_status"] == "verified"
    assert result["problem_id"] is None and result["solution_id"] is None
    assert "not saved" in result["storage_warning"]

    # Older keypad clients omitted domain.
    ambiguity = await client.post("/solve", headers=headers, json={
        "latex": r"\lambda", "symbol_context": {},
    })
    assert ambiguity.status_code == 200
    assert ambiguity.json()["status"] == "needs_disambiguation"
    assert "wavelength" in ambiguity.json()["candidates"][r"\lambda"]
    assert (await client.get("/problems/1")).status_code == 503


@pytest.mark.parametrize(
    ("title", "expected", "symbol"),
    [("Gaussian integral", r"\sqrt{\pi}", "x"), ("Euler limit", "e", "n")],
)
async def test_solve_golden(client, database, title, expected, symbol):
    from backend.solver import learner

    latex = EXPRESSIONS[title]
    response = await client.post(
        "/solve", json={"latex": latex, "domain": "math", "symbol_context": {}}
    )
    assert response.status_code == 200
    result = response.json()
    assert result["solver_engine"] == "sympy"
    assert result["status"] == "solved_symbolic"
    assert result["verification_status"] == "verified"
    assert result["error_notes"] == []
    assert result["final_latex"] == result["steps_json"][-1]["latex"] == expected

    stored = database.execute(
        """
        SELECT p.latex, p.symbols_found, s.final_latex, s.verification_status, s.is_reusable
        FROM problems p JOIN solutions s ON s.problem_id = p.id
        WHERE p.id = %s AND s.id = %s
        """,
        (result["problem_id"], result["solution_id"]),
    ).fetchone()
    assert stored == (latex, [symbol], expected, "verified", True)
    assert result["solution_id"] in {
        row["solution_id"] for row in learner.find_similar("math", [symbol])
    }
    fetched = await client.get(f"/problems/{result['problem_id']}?include_solution=true")
    assert fetched.json()["solution"] == result


async def test_unresolved_symbols_stop_before_solving_or_writing(client, database, monkeypatch):
    from backend.solver import engine

    monkeypatch.setattr(engine, "solve", lambda *_: pytest.fail("unresolved symbols reached solver"))
    before = _counts(database)
    response = await client.post("/solve", json={
        "domain": "physics", "latex": EXPRESSIONS["de Broglie wavelength"],
        "symbol_context": {r"\lambda": {"unit": "m"}},
    })
    assert response.status_code == 200
    assert response.json() == {
        "status": "needs_disambiguation",
        "candidates": {r"\lambda": ["wavelength", "eigenvalue", "decay_constant"]},
    }
    assert _counts(database) == before


async def test_resolved_multivariable_equation_is_saved_for_review(client, database):
    context = {r"\lambda": "wavelength"}
    response = await client.post("/solve", json={
        "domain": "physics", "latex": EXPRESSIONS["de Broglie wavelength"],
        "symbol_context": context,
    })
    result = response.json()
    assert result["status"] == "needs_review"
    assert result["verification_status"] == "unverified"
    assert result["error_notes"]
    assert database.execute(
        """
        SELECT p.symbol_context, s.is_reusable, s.verification_status
        FROM problems p JOIN solutions s ON p.id = s.problem_id WHERE s.id = %s
        """, (result["solution_id"],),
    ).fetchone() == (context, False, "unverified")
    fetched = await client.get(f"/problems/{result['problem_id']}?auto_solve=true")
    assert fetched.json()["solution"] == result


@pytest.mark.parametrize(
    ("latex", "context", "verification"),
    [
        (r"\int_0^1 x^x\,dx", {}, "numerical_only"),
        (r"\int_0^1 x^2\,dx", {"x": {"unit": "m"}}, "unverified"),
    ],
)
async def test_attempts_are_saved_outside_library(client, database, latex, context, verification):
    from backend.solver import learner

    response = await client.post("/solve", json={
        "domain": "attempts", "latex": latex, "symbol_context": context,
    })
    result = response.json()
    assert result["verification_status"] == verification
    assert database.execute(
        "SELECT verification_status, is_reusable FROM solutions WHERE id = %s",
        (result["solution_id"],),
    ).fetchone() == (verification, False)
    assert learner.find_similar("attempts", ["x"], allow_numerical_only=True) == []


async def test_optional_fetch_and_concurrent_auto_solve(client, database):
    problem = (await client.post("/problems", json={
        "title": "Power rule", "domain": "math", "raw_latex": r"\frac{d}{dx} x^3",
    })).json()
    url = f"/problems/{problem['id']}"
    assert (await client.get(url)).json() == problem
    assert (await client.get(url + "?include_solution=true")).json()["solution"] is None
    before = _counts(database)
    results = []

    async def get_or_solve():
        response = await client.get(url + "?auto_solve=true")
        assert response.status_code == 200
        results.append(response.json()["solution"])

    async with anyio.create_task_group() as group:
        group.start_soon(get_or_solve)
        group.start_soon(get_or_solve)
    assert results[0] == results[1]
    assert results[0]["problem_id"] == problem["id"]
    assert results[0]["verification_status"] == "verified"
    assert _counts(database) == (before[0], before[1] + 1)


async def test_auto_solve_uses_saved_symbol_meanings(client, database):
    problem = (await client.post("/problems", json={
        "title": "Eigenvalues", "domain": "math", "raw_latex": r"\lambda^2-4=0",
    })).json()
    url = f"/problems/{problem['id']}?auto_solve=true"
    before = _counts(database)
    pending = (await client.get(url)).json()["solution"]
    assert "eigenvalue" in pending["candidates"][r"\lambda"]
    assert _counts(database) == before

    context = {r"\lambda": {"meaning": "eigenvalue"}}
    database.execute(
        "UPDATE problems SET symbol_context = %s WHERE id = %s", (Jsonb(context), problem["id"])
    )
    solved = (await client.get(url)).json()["solution"]
    assert solved["verification_status"] == "verified"
    assert solved["problem_id"] == problem["id"]
    assert _counts(database) == (before[0], before[1] + 1)


async def test_caller_cannot_set_verification_or_promote(client, database):
    before = _counts(database)
    response = await client.post("/solve", json={
        "domain": "math", "latex": r"\int_0^1 x\,dx",
        "verification_status": "verified", "is_reusable": True,
    })
    assert response.status_code == 422
    assert _counts(database) == before


@pytest.mark.parametrize("latex", ["$x$", "$$x$$", "  ", r"\int_{"])
async def test_invalid_latex_never_writes(client, database, latex):
    before = _counts(database)
    response = await client.post("/solve", json={"domain": "math", "latex": latex})
    assert response.status_code == 422
    assert _counts(database) == before
