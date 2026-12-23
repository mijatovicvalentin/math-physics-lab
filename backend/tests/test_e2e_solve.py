import json
from pathlib import Path

import pytest


pytestmark = pytest.mark.anyio
FIXTURE = Path(__file__).parent / "fixtures" / "expressions.json"
GAUSSIAN = next(
    item for item in json.loads(FIXTURE.read_text(encoding="utf-8"))
    if item["title"] == "Gaussian integral"
)
GAUSS_LAW = r"\oint \vec{E} \cdot d\vec{A} = \frac{Q_{enc}}{\varepsilon_0}"


async def _solve(client, latex, domain):
    response = await client.post("/solve", json={
        "latex": latex, "domain": domain, "symbol_context": {},
    })
    assert response.status_code == 200
    solution = response.json()
    assert solution["problem_id"] is not None
    assert solution["solution_id"] is not None
    return solution


async def test_gaussian_recalled_from_verified_library(client, database):
    solution = await _solve(client, GAUSSIAN["latex"], GAUSSIAN["domain"])
    assert solution["status"] == "solved_symbolic"
    assert solution["verification_status"] == "verified"
    steps = solution["steps_json"]
    assert len(steps) >= 2
    assert all("$" not in step["latex"] for step in steps)
    assert steps[-1]["latex"] == solution["final_latex"] == r"\sqrt{\pi}"

    recalled = await client.get("/problems/similar", params={
        "domain": GAUSSIAN["domain"], "symbols": solution["symbols_found"],
    })
    assert recalled.status_code == 200
    match, = [row for row in recalled.json() if row["solution_id"] == solution["solution_id"]]
    assert match["problem_id"] == solution["problem_id"]
    assert match["raw_latex"] == GAUSSIAN["latex"]
    assert match["verification_status"] == "verified"
    assert match["steps_json"] == steps


async def test_gauss_law_saved_for_review_but_never_promoted(client, database):
    from backend.solver import learner

    solution = await _solve(client, GAUSS_LAW, "physics")
    assert solution["verification_status"] == "unverified"
    assert solution["error_notes"]
    assert "E" in solution["symbols_found"]

    with pytest.raises(ValueError, match="not eligible"):
        learner.learn({**solution, "raw_latex": GAUSS_LAW, "domain": "physics"})

    # Check the committed attempt independently of the library's read filters.
    rows = database.execute(
        """
        SELECT p.latex, s.id, s.verification_status, s.is_reusable
        FROM problems p JOIN solutions s ON s.problem_id = p.id
        WHERE p.id = %s
        """,
        (solution["problem_id"],),
    ).fetchall()
    assert rows == [(GAUSS_LAW, solution["solution_id"], "unverified", False)]
    assert learner.find_similar("physics", solution["symbols_found"]) == []
    recalled = await client.get("/problems/similar", params={
        "domain": "physics", "symbols": solution["symbols_found"],
    })
    assert recalled.status_code == 200
    assert recalled.json() == []


async def test_step_comment_persists_and_reloads_with_problem(client, database):
    solution = await _solve(client, GAUSSIAN["latex"], GAUSSIAN["domain"])
    steps = solution["steps_json"]
    path = f"/problems/{solution['problem_id']}"
    link = {"solution_id": solution["solution_id"], "linked_step_index": len(steps) - 1}
    body = "How does switching to polar coordinates give this result?"
    posted = await client.post(path + "/discussions", json={**link, "body": body})
    assert posted.status_code == 201
    comment = posted.json()
    assert comment["problem_id"] == solution["problem_id"]
    assert comment["solution_id"] == link["solution_id"]
    assert comment["linked_step_index"] == link["linked_step_index"]
    assert comment["body"] == body
    assert database.execute(
        "SELECT problem_id, solution_id, linked_step_index, body FROM discussions WHERE id = %s",
        (comment["id"],),
    ).fetchone() == (solution["problem_id"], link["solution_id"], link["linked_step_index"], body)

    # Follow the same two GETs as the viewer, without solving a second time.
    reloaded = await client.get(path, params={
        "include_solution": True, "solution_id": solution["solution_id"],
    })
    assert reloaded.status_code == 200
    problem = reloaded.json()
    assert problem["raw_latex"] == GAUSSIAN["latex"]
    assert problem["solution"] == solution

    thread = await client.get(path + "/discussions", params=link)
    assert thread.status_code == 200
    assert thread.json() == [comment]
    first_step = await client.get(path + "/discussions", params={**link, "linked_step_index": 0})
    assert first_step.status_code == 200
    assert first_step.json() == []


async def test_ambiguous_lambda_returns_choices_without_saving(client, database):
    response = await client.post("/solve", json={
        "latex": r"\lambda", "domain": "physics", "symbol_context": {},
    })
    assert response.status_code == 200
    assert response.json() == {
        "status": "needs_disambiguation",
        "candidates": {r"\lambda": ["wavelength", "eigenvalue", "decay_constant"]},
    }
    assert database.execute(
        "SELECT id FROM problems WHERE latex = %s", (r"\lambda",),
    ).fetchone() is None
