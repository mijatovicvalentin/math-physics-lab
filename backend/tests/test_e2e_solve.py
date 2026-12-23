import json
from pathlib import Path

import pytest


pytestmark = pytest.mark.anyio
FIXTURE = Path(__file__).parent / "fixtures" / "expressions.json"
GAUSSIAN = next(
    item for item in json.loads(FIXTURE.read_text(encoding="utf-8"))
    if item["title"] == "Gaussian integral"
)


async def test_gaussian_solve_comment_and_reload(client, database):
    response = await client.post("/solve", json={
        "latex": GAUSSIAN["latex"], "domain": GAUSSIAN["domain"], "symbol_context": {},
    })
    assert response.status_code == 200
    solution = response.json()
    assert solution["status"] == "solved_symbolic"
    assert solution["verification_status"] == "verified"
    steps = solution["steps_json"]
    assert len(steps) >= 2
    assert all("$" not in step["latex"] for step in steps)
    assert steps[-1]["latex"] == solution["final_latex"] == r"\sqrt{\pi}"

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
