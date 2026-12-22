from pathlib import Path

import psycopg
import pytest


@pytest.fixture
def library(database, monkeypatch):
    monkeypatch.syspath_prepend(str(Path(__file__).resolve().parents[2]))
    from backend.solver import learner

    return learner


def _record(domain, latex, *, at=None, **metadata):
    from backend.solver.engine import solve
    from backend.solver.verifier import verify

    result = solve(latex, at=at)
    report = verify(latex, result, metadata.get("symbol_context"), at=at)
    return {
        "title": "Library test", "domain": domain, "raw_latex": latex, "at": at,
        **metadata, **result, **report,
    }


def _counts(database):
    return database.execute(
        "SELECT (SELECT count(*) FROM problems), (SELECT count(*) FROM solutions)"
    ).fetchone()


@pytest.mark.parametrize("status", ["unverified", "failed", "unknown", None])
def test_rejection_precedes_all_writes(library, database, status):
    before = _counts(database)
    with pytest.raises(ValueError, match="not eligible"):
        library.learn({"verification_status": status}, allow_numerical_only=True)
    assert _counts(database) == before


def test_trusts_verifier_not_a_forged_label(library, database):
    record = _record("forgery", r"\int_0^1 x^2\,dx")
    record["final_latex"] = record["steps_json"][-1]["latex"] = "42"
    before = _counts(database)
    with pytest.raises(ValueError, match="verification"):
        library.learn(record)
    assert _counts(database) == before


def test_verified_roundtrip_with_metadata(library, database):
    ast = {"type": "Integral", "variable": "x", "power": 2}
    record = _record(
        "calculus", r"  \int x^2\,dx  ", normalized_ast=ast,
        symbol_context={"x": "position"}, symbols_found=["x", " x ", "x"],
    )
    saved = library.learn(record)
    assert saved["verification_status"] == "verified"
    assert library.db.fetch_problem(saved["problem_id"])["raw_latex"] == record["raw_latex"]
    match, = library.find_similar("calculus", ["x", "x"])
    assert match["solution_id"] == saved["solution_id"]
    assert match["symbols_found"] == ["x"]
    assert match["overlap"] == 1
    for key in ("normalized_ast", "symbol_context", "raw_latex", "solver_engine",
                "status", "final_latex", "steps_json", "verification_status"):
        assert match[key] == record[key]


def test_numeric_requires_explicit_opt_in_on_write_and_read(library, database):
    record = _record("quadrature", r"\int_0^1 x^x\,dx")
    assert record["verification_status"] == "numerical_only"
    before = _counts(database)
    with pytest.raises(ValueError, match="not eligible"):
        library.learn(record)
    with pytest.raises(ValueError, match="verification"):
        library.learn({**record, "verification_status": "verified"}, allow_numerical_only=True)
    assert _counts(database) == before

    library.learn(record, allow_numerical_only=True)
    assert library.find_similar("quadrature", ["x"]) == []
    match, = library.find_similar("quadrature", ["x"], allow_numerical_only=True)
    assert match["verification_status"] == "numerical_only"
    assert match["normalized_ast"]["type"] == "Integral"
    assert match["symbols_found"] == ["x"]


def test_point_derivative_can_be_verified_after_retrieval(library):
    from backend.solver.verifier import verify

    library.learn(_record("point", r"\frac{d}{dx} x^3", at=2))
    match, = library.find_similar("point", ["x"])
    assert match["at"] == 2
    report = verify(match["raw_latex"], match, match["symbol_context"], at=match["at"])
    assert report["verification_status"] == "verified"


def test_similarity_is_ranked_and_excludes_ineligible_rows(library, database):
    both = library.learn(_record("ranking", r"\frac{d}{dx}(x^2+y)"))
    single = library.learn(_record("ranking", r"\int x^2\,dx"))
    library.learn(_record("other", r"\frac{d}{dx}(x^2+y)"))
    database.execute(
        "INSERT INTO solutions (problem_id, verification_status) VALUES (%s, 'unverified')",
        (both["problem_id"],),
    )
    rows = library.find_similar("ranking", ["y", "x", "x"], allow_numerical_only=True)
    assert [row["solution_id"] for row in rows] == [both["solution_id"], single["solution_id"]]
    assert [row["overlap"] for row in rows] == [2, 1]
    assert library.find_similar("ranking", ["X"]) == []
    assert library.find_similar("ranking", []) == []


def test_existing_api_problem_is_reused_and_cannot_be_relabelled(library, database):
    latex = r"\lim_{n\to\infty}(1+\frac{1}{n})^n"
    problem = library.db.insert_problem("Limit", "sequences", latex)
    record = {**_record("sequences", latex), **problem}
    before = _counts(database)
    saved = library.learn(record)
    assert saved["problem_id"] == problem["id"]
    assert _counts(database) == (before[0], before[1] + 1)
    match, = library.find_similar("sequences", "n")
    assert match["symbols_found"] == ["n"]
    with pytest.raises(ValueError, match="does not match"):
        library.learn({**record, "domain": "other"})
    with pytest.raises(ValueError, match="does not match"):
        library.learn({**record, "symbol_context": {"n": "index"}})
    assert _counts(database) == (before[0], before[1] + 1)


def test_solution_insert_failure_rolls_back_problem(library, database):
    record = _record("rollback", r"\int_0^1 x\,dx")
    before = _counts(database)
    database.execute(
        "ALTER TABLE solutions ADD CONSTRAINT test_reject_insert CHECK (false) NOT VALID"
    )
    try:
        with pytest.raises(psycopg.errors.CheckViolation, match="test_reject_insert"):
            library.learn(record)
    finally:
        database.execute("ALTER TABLE solutions DROP CONSTRAINT test_reject_insert")
    assert _counts(database) == before
