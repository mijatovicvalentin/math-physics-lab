import json
from pathlib import Path

import pytest
import sympy as sp


FIXTURE = Path(__file__).parent / "fixtures" / "expressions.json"
EXPRESSIONS = {
    item["title"]: item["latex"]
    for item in json.loads(FIXTURE.read_text(encoding="utf-8"))
}
FLUX = r"\oint \vec{E} \cdot d\vec{A} = \frac{Q_{enc}}{\varepsilon_0}"
GAUSS = EXPRESSIONS["Maxwell-Gauss law"]
EXPECTATION = EXPRESSIONS["Schrödinger expectation value"]


@pytest.fixture(autouse=True)
def project_path(monkeypatch):
    monkeypatch.syspath_prepend(str(Path(__file__).resolve().parents[2]))


@pytest.mark.parametrize(
    ("latex", "family", "symbols", "operators"),
    [
        (GAUSS, "vector_calculus", {"E", r"\rho", r"\varepsilon_0"}, ["nabla", "dot", "vector"]),
        (FLUX, "vector_calculus", {"E", "A", "Q_{enc}", r"\varepsilon_0"},
         ["closed_integral", "vector", "dot", "differential", "vector"]),
        (r"\nabla \times \vec{B}", "vector_calculus", {"B"}, ["nabla", "cross", "vector"]),
        (EXPECTATION, "quantum", {r"\psi", "H"}, ["bra_open", "|", "operator", "|", "ket_close"]),
        (r"\hat{H}", "quantum", {"H"}, ["operator"]),
        (r"\hbar", "quantum", {r"\hbar"}, [r"\hbar"]),
    ],
)
def test_physics_metadata(latex, family, symbols, operators, monkeypatch):
    from backend.solver import parser
    from backend.solver.physics_preprocessor import preprocess_physics

    def reject_scalar_parse(*args, **kwargs):
        pytest.fail("Unsupported physics notation reached SymPy")

    monkeypatch.setattr(parser, "parse_latex", reject_scalar_parse)
    task = parser.parse(latex)
    assert task == preprocess_physics(latex)
    assert task.domain_hint == "physics"
    assert task.notation_family == family
    assert task.sympy_expr is None
    assert "manual review" in task.parse_warning
    assert parser.symbols_found(task) == sorted(symbols)
    assert [t for t in task.normalized_tokens if t in operators] == operators
    ast = parser.normalized_ast(task)
    assert ast["type"] == "PhysicsNotation"
    assert json.loads(json.dumps(ast)) == ast


def test_normalization_preserves_subscripts_and_operator_order():
    from backend.solver import parser

    assert parser.parse(r"∮ \vec{E} ⋅ \mathrm{d}\,\vec{A}=\frac{Q_{enc}}{\varepsilon_{0}}") == parser.parse(FLUX)
    assert parser.parse(r"⟨ψ|\widehat{H}|ψ⟩") == parser.parse(EXPECTATION)
    assert parser.parse(FLUX).normalized_tokens == [
        "closed_integral", "vector", "{", "E", "}", "dot", "differential",
        "vector", "{", "A", "}", "=", "fraction", "{", "Q_{enc}", "}",
        "{", r"\varepsilon_0", "}",
    ]


@pytest.mark.parametrize("latex", [r"2 \cdot 3", r"2 \times 3"])
def test_scalar_multiplication_still_parses(latex):
    from backend.solver import parser, verifier
    from backend.solver.physics_preprocessor import preprocess_physics

    assert preprocess_physics(latex) is None
    assert parser.parse(latex) == sp.Integer(6)
    assert verifier.verify(latex, "6")["verification_status"] == "verified"


@pytest.mark.parametrize("latex", [
    GAUSS, FLUX, EXPECTATION, r"\vec{E}", r"d\vec{A}", r"\oint", r"\nabla",
    r"\cdot", r"\times", r"\hat{H}", r"\hbar", r"\psi", r"\ket{\psi}", r"\hat{",
])
def test_unsupported_notation_cannot_be_verified_or_promoted(latex):
    from backend.solver import engine, learner, parser, verifier

    task = parser.parse(latex)
    result = engine.solve(task)
    assert result["status"] == "needs_review"
    for source, answer in [(latex, result), (task, latex), (latex, latex), ("1", latex)]:
        assert verifier.verify(source, answer) == {
            "verification_status": "unverified", "error_notes": [task.parse_warning],
        }
    for status in ("verified", "numerical_only"):
        with pytest.raises(ValueError, match="independent verification"):
            learner.learn({
                "raw_latex": latex, "final_latex": latex, "verification_status": status,
            }, allow_numerical_only=True)


@pytest.mark.anyio
@pytest.mark.parametrize("latex", [GAUSS, FLUX, EXPECTATION])
async def test_solve_persists_only_a_review_attempt(client, database, latex):
    from backend.solver import learner

    response = await client.post("/solve", json={"domain": "physics", "latex": latex})
    assert response.status_code == 200
    result = response.json()
    metadata = result["physics_metadata"]
    assert metadata["sympy_expr"] is None
    assert result["symbols_found"] == metadata["symbols_found"]
    assert result["status"] == "needs_review"
    assert result["verification_status"] == "unverified"
    assert result["error_notes"] == [metadata["parse_warning"]]
    saved = database.execute(
        """
        SELECT p.latex, p.normalized_ast, s.is_reusable
        FROM problems p JOIN solutions s ON p.id = s.problem_id WHERE s.id = %s
        """,
        (result["solution_id"],),
    ).fetchone()
    assert saved == (latex, {"type": "PhysicsNotation", **metadata}, False)
    assert learner.find_similar("physics", result["symbols_found"], allow_numerical_only=True) == []
    reloaded = await client.get(f"/problems/{result['problem_id']}?include_solution=true")
    assert reloaded.status_code == 200
    assert reloaded.json()["solution"] == result

