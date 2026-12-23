import os

import pytest


pytestmark = pytest.mark.anyio
ORIGIN = os.getenv("FRONTEND_ORIGIN", "http://127.0.0.1:5500").rstrip("/")


@pytest.mark.parametrize("path", ["/solve", "/problems/1/discussions"])
async def test_frontend_cors_preflight(client, path):
    headers = {
        "Origin": ORIGIN,
        "Access-Control-Request-Method": "POST",
        "Access-Control-Request-Headers": "content-type",
    }
    allowed = await client.options(path, headers=headers)
    assert allowed.status_code == 200
    assert allowed.headers["access-control-allow-origin"] == ORIGIN
    blocked = await client.options(path, headers={**headers, "Origin": "https://other.invalid"})
    assert "access-control-allow-origin" not in blocked.headers


@pytest.fixture
async def solved(client, database):
    response = await client.post("/solve", json={
        "domain": "math", "latex": r"\frac{d}{dx} x^3", "symbol_context": {},
    })
    assert response.status_code == 200
    result = response.json()
    assert len(result["steps_json"]) == 2
    return result


async def test_step_threads_are_scoped_to_the_solution(client, database, solved):
    url = f"/problems/{solved['problem_id']}/discussions"
    link = {"solution_id": solved["solution_id"], "linked_step_index": 0}
    assert (await client.get(url, params=link)).json() == []
    messages = []
    for body in ["How does the power rule apply?", "<em>Check the exponent.</em>"]:
        response = await client.post(url, json={**link, "body": body}, headers={"Origin": ORIGIN})
        assert response.status_code == 201
        assert response.headers["access-control-allow-origin"] == ORIGIN
        message = response.json()
        assert message["body"] == body
        assert message["linked_step_index"] == 0
        assert message["solution_id"] == solved["solution_id"]
        messages.append(message)
    assert (await client.get(url, params=link)).json() == messages
    assert (await client.get(url, params={**link, "linked_step_index": 1})).json() == []

    other_id, = database.execute(
        """
        INSERT INTO solutions (problem_id, steps_json)
        SELECT problem_id, steps_json FROM solutions WHERE id = %s RETURNING id
        """,
        (solved["solution_id"],),
    ).fetchone()
    assert (await client.get(url, params={**link, "solution_id": other_id})).json() == []


@pytest.mark.parametrize("meaning", ["wavelength", "eigenvalue", "decay_constant"])
async def test_keypad_choice_and_discussion_survive_reload(client, database, meaning):
    payload = {"domain": "physics", "latex": r"\lambda", "symbol_context": {}}
    pending = await client.post("/solve", json=payload)
    assert pending.status_code == 200
    assert meaning in pending.json()["candidates"][r"\lambda"]

    payload["symbol_context"] = {r"\lambda": meaning}
    response = await client.post("/solve", json=payload)
    assert response.status_code == 200
    result = response.json()
    assert result["verification_status"] == "verified"
    assert result["final_latex"] == r"\lambda"
    assert [step["latex"] for step in result["steps_json"]] == [r"\lambda", r"\lambda"]

    path = f"/problems/{result['problem_id']}"
    link = {"solution_id": result["solution_id"], "linked_step_index": 1}
    posted = await client.post(path + "/discussions", json={**link, "body": "Which units apply?"})
    assert posted.status_code == 201
    restored = await client.get(path, params={"include_solution": True})
    assert restored.status_code == 200
    problem = restored.json()
    assert problem["raw_latex"] == payload["latex"]
    assert problem["symbol_context"] == payload["symbol_context"]
    assert problem["solution"] == result
    thread = await client.get(path + "/discussions", params=link)
    assert thread.json() == [posted.json()]
    assert database.execute(
        "SELECT solution_id, linked_step_index, body FROM discussions WHERE id = %s",
        (posted.json()["id"],),
    ).fetchone() == (result["solution_id"], 1, "Which units apply?")


async def test_invalid_thread_or_empty_post_writes_nothing(client, database, solved):
    link = {"solution_id": solved["solution_id"], "linked_step_index": 0}
    url = f"/problems/{solved['problem_id']}/discussions"
    for path, params, code in [
        (url, {**link, "linked_step_index": -1}, 422),
        (url, {**link, "linked_step_index": len(solved["steps_json"])}, 404),
        (url, {**link, "solution_id": 0}, 404),
        ("/problems/1/discussions", link, 404),
    ]:
        assert (await client.get(path, params=params)).status_code == code
        assert (await client.post(path, json={**params, "body": "test"})).status_code == code
    assert (await client.post(url, json={**link, "body": " \n "})).status_code == 422
    assert database.execute(
        "SELECT count(*) FROM discussions WHERE solution_id = %s", (solved["solution_id"],)
    ).fetchone() == (0,)
