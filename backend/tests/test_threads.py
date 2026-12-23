import anyio
import psycopg
import pytest


pytestmark = pytest.mark.anyio


async def solve(client, latex, context=None, domain="math"):
    response = await client.post("/solve", json={
        "latex": latex, "domain": domain, "symbol_context": context or {},
    })
    assert response.status_code == 200
    result = response.json()
    assert result["solution_id"] is not None
    return result


async def test_tagged_step_survives_spacing_changes(client, database):
    latex = r"  \int_0^1 x^2\,dx  "
    first = await solve(client, latex)
    url = f"/problems/{first['problem_id']}"
    link = {"solution_id": first["solution_id"], "linked_step_index": 1}
    tags = ["assumption_challenge", "unit_domain_note", "alternative_derivation", None]
    for tag in tags:
        body = {**link, "body": "Check the bounds."}
        if tag:
            body["tag"] = tag
        posted = await client.post(url + "/discussions", json=body)
        assert posted.status_code == 201
        assert posted.json()["tag"] == tag

    bad = await client.post(url + "/discussions", json={**link, "body": "Invalid", "tag": "other"})
    assert bad.status_code == 422
    with pytest.raises(psycopg.errors.CheckViolation):
        database.execute("UPDATE discussions SET tag = 'other' WHERE solution_id = %s",
                         (first["solution_id"],))

    repeated = await solve(client, r"\int_0^1   x ^ 2 dx")
    assert repeated == first
    assert (await client.get(url)).json()["raw_latex"] == latex
    thread = await client.get(url + "/discussions", params=link)
    assert [comment["tag"] for comment in thread.json()] == tags
    other = await solve(client, latex, domain="physics")
    assert other["problem_id"] != first["problem_id"]
    matches = await client.get("/problems/similar", params={"domain": "math", "symbols": "x"})
    assert [r["solution_id"] for r in matches.json() if r["problem_id"] == first["problem_id"]] == [
        first["solution_id"]
    ]


async def test_context_switch_and_return_preserve_each_thread(client, database):
    symbol = r"\lambda"
    wavelength = {symbol: {"meaning": "wavelength", "unit": "m"}}
    eigenvalue = {symbol: {"meaning": "eigenvalue", "unit": "dimensionless"}}
    latex = r"\lambda^2-4=0"
    first = await solve(client, latex, wavelength)
    assert first["verification_status"] == "unverified"
    assert first["assumption_choices"][symbol] == ["wavelength", "eigenvalue", "decay_constant"]
    second = await solve(client, latex, eigenvalue)
    assert second["verification_status"] == "verified"
    assert first["problem_id"] != second["problem_id"]
    for result, context in [(first, wavelength), (second, eigenvalue)]:
        saved = await client.get(f"/problems/{result['problem_id']}?include_solution=true")
        assert saved.json()["symbol_context"] == context
        assert saved.json()["solution"] == result
    assert await solve(client, r"\lambda ^ 2 - 4 = 0", {
        symbol: {"unit": "m", "meaning": "wavelength"},
    }) == first


async def test_concurrent_equivalent_submissions_share_one_attempt(client, database):
    results = []

    async def submit(latex):
        results.append(await solve(client, latex, domain="concurrent"))

    async with anyio.create_task_group() as group:
        group.start_soon(submit, r"\frac{d}{dx} x^3")
        group.start_soon(submit, r"\frac {d} {dx} x ^ 3")
    assert results[0] == results[1]
    assert database.execute(
        "SELECT count(*) FROM problems p JOIN solutions s ON s.problem_id = p.id "
        "WHERE p.domain = 'concurrent'"
    ).fetchone() == (1,)


async def test_draft_and_solve_share_a_thread_without_merging_distinct_inputs(client, database):
    async def create(latex):
        response = await client.post("/problems", json={
            "title": "Field", "domain": "physics", "raw_latex": latex,
        })
        assert response.status_code == 201
        return response.json()

    draft = await create(r"\oint \vec{E} \cdot d\vec{A}")
    assert await create(r"\oint\vec{E}\cdot\,d\vec{A}") == draft
    review = await solve(client, draft["raw_latex"], domain="physics")
    assert review["problem_id"] == draft["id"]
    assert review["assumption_choices"] == {}
    assert review["verification_status"] == "unverified"
    assert (await create("x-x"))["id"] != (await create("0"))["id"]
