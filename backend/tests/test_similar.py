import pytest


pytestmark = pytest.mark.anyio


async def test_similar_uses_parsed_symbols_and_restores_verified_attempt(client, database):
    async def solve(latex, domain="math"):
        response = await client.post("/solve", json={"domain": domain, "latex": latex})
        assert response.status_code == 200
        return response.json()

    latex = r"  \int_{-\infty}^{\infty} e^{-x^2}\,dx  "
    gaussian = await solve(latex)
    await solve(latex, "physics")
    await solve(r"\int_0^1 t^2\,dt")
    current = await solve(r"\frac{d}{dx} x^3")
    assert current["symbols_found"] == ["x"]
    # A later attempt must not replace the result selected from the library.
    database.execute(
        "INSERT INTO solutions (problem_id, verification_status) VALUES (%s, 'unverified')",
        (gaussian["problem_id"],),
    )
    response = await client.get("/problems/similar", params={
        "domain": "math", "symbols": current["symbols_found"],
        "exclude_problem_id": current["problem_id"], "limit": 1,
    })
    assert response.status_code == 200
    match, = response.json()
    assert match["raw_latex"] == latex
    assert match["verification_status"] == "verified"
    assert match["overlap"] == 1
    assert match["solution_id"] == gaussian["solution_id"]
    assert match["steps_json"] == gaussian["steps_json"]
    saved = await client.get(
        f"/problems/{match['problem_id']}", params={"solution_id": match["solution_id"]},
    )
    assert saved.json()["solution"] == gaussian
    wrong = await client.get(
        f"/problems/{current['problem_id']}", params={"solution_id": match["solution_id"]},
    )
    assert wrong.status_code == 404


async def test_similar_only_includes_verified_library_rows(client, database):
    from backend.solver import engine, learner, verifier

    domain = "lookup"
    latex = r"\int_0^1 x^x\,dx"
    result = engine.solve(latex)
    record = {"domain": domain, "title": "Estimate", "raw_latex": latex, **result,
              **verifier.verify(latex, result)}
    assert record["verification_status"] == "numerical_only"
    learner.learn(record, allow_numerical_only=True)
    for expr, group in [(r"\frac{d}{dx}(x^2+y)", domain), (r"\int x\,dx", domain),
                        (r"\int z\,dz", domain), (r"\int y\,dy", "physics")]:
        response = await client.post("/solve", json={"domain": group, "latex": expr})
        assert response.json()["verification_status"] == "verified"
    response = await client.get("/problems/similar", params={
        "domain": domain, "symbols": ["y", "x", "x"], "allow_numerical_only": "true",
    })
    assert response.status_code == 200
    matches = response.json()
    assert [row["overlap"] for row in matches] == [2, 1]
    assert all(row["domain"] == domain and row["verification_status"] == "verified"
               for row in matches)
    assert (await client.get("/problems/similar?domain=lookup&symbols=q")).json() == []


async def test_flux_note_survives_reload_and_review_is_excluded(client, database):
    latex = r"\oint \vec{E} \cdot d\vec{A}"
    response = await client.post("/solve", json={"domain": "physics", "latex": latex})
    assert response.status_code == 200
    flux = response.json()
    assert flux["verification_status"] == "unverified"
    assert flux["error_note"] == flux["physics_metadata"]["parse_warning"]
    assert "Vector calculus" in flux["error_note"]
    saved = await client.get(f"/problems/{flux['problem_id']}?include_solution=true")
    assert saved.json()["raw_latex"] == latex
    assert saved.json()["solution"] == flux

    matches = await client.get("/problems/similar", params={
        "domain": "physics", "symbols": flux["symbols_found"],
    })
    assert matches.status_code == 200
    assert matches.json() == []


async def test_similar_rejects_nonverified_results_from_provider(client, monkeypatch):
    from backend.solver import learner

    def mixed_results(domain, symbols, *, allow_numerical_only, **kwargs):
        assert allow_numerical_only is False
        return [{"verification_status": "unverified"}, {"verification_status": "numerical_only"}, {}]

    monkeypatch.setattr(learner, "find_similar", mixed_results)
    response = await client.get("/problems/similar?domain=math&symbols=x&allow_numerical_only=true")
    assert response.status_code == 200
    assert response.json() == []
