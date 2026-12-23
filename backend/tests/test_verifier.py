import json
from pathlib import Path

import pytest
import sympy as sp


FIXTURE = Path(__file__).parent / "fixtures" / "expressions.json"
EXPRESSIONS = {
    item["title"]: item["latex"]
    for item in json.loads(FIXTURE.read_text(encoding="utf-8"))
}


@pytest.fixture
def solver(monkeypatch):
    monkeypatch.syspath_prepend(str(Path(__file__).resolve().parents[2]))
    from backend.solver.engine import solve
    from backend.solver.verifier import verify

    return solve, verify


def assert_status(result, expected):
    assert result["verification_status"] == expected, result
    assert isinstance(result["error_notes"], list)
    assert bool(result["error_notes"]) == (expected == "unverified")
    assert json.loads(json.dumps(result)) == result


@pytest.mark.parametrize(
    "problem",
    [
        EXPRESSIONS["Gaussian integral"],
        EXPRESSIONS["Euler limit"],
        r"\int x^2\,dx",
        r"\int_0^1 x^2\,dx",
        r"\int_{-1}^1 x\,dx",
        r"\lim_{x\to 0}\frac{\sin x}{x}",
        r"\frac{d}{dx}\left(x^3+2x\right)",
        r"x^2-4=0",
    ],
)
def test_exact_engine_answers(solver, problem):
    solve, verify = solver
    assert_status(verify(problem, solve(problem)), "verified")


@pytest.mark.parametrize(
    ("problem", "wrong"),
    [
        (EXPRESSIONS["Gaussian integral"], r"\pi"),
        (EXPRESSIONS["Euler limit"], "1"),
        (r"\int x^2\,dx", r"\frac{x^2}{2}"),
        (r"x^2-4=0", r"\left\{2\right\}"),
    ],
)
def test_rejects_wrong_answer_even_if_steps_agree(solver, problem, wrong):
    solve, verify = solver
    output = solve(problem)
    output["final_latex"] = output["steps_json"][-1]["latex"] = wrong
    assert_status(verify(problem, output), "unverified")


def test_numerical_engine_answer_is_not_exact(solver):
    solve, verify = solver
    problem = r"\int_0^1 x^x\,dx"
    assert_status(verify(problem, solve(problem)), "numerical_only")
    assert_status(verify(problem, "0.91"), "unverified")


def test_identity_and_constant_of_integration(solver):
    _, verify = solver
    assert_status(verify(r"(x+1)^2", "x^2+2x+1"), "verified")
    assert_status(verify(r"(x+1)^2", "x^2+1"), "unverified")
    assert_status(verify(r"\int x^2\,dx", r"\frac{x^3}{3}+C"), "verified")
    x = sp.Symbol("x")
    assert_status(verify(sp.sin(x)**2 + sp.cos(x)**2, "1"), "verified")


def test_independent_derivative_point(solver):
    solve, verify = solver
    task = r"\frac{d}{dx} x^3"
    output = solve(task, at=2)
    assert_status(verify(task, output, at=2), "verified")
    assert_status(verify(task, output, at=3), "unverified")


def test_units_and_math_must_both_agree(solver):
    _, verify = solver
    task = EXPRESSIONS["de Broglie wavelength"]
    context = {
        r"\lambda": {"meaning": "wavelength", "unit": "m"},
        "h": {"unit": "J*s"},
        "p": {"unit": "kg*m/s"},
    }
    assert_status(verify(task, r"\frac{h}{p}", context), "verified")
    assert_status(verify(task, r"\frac{2h}{p}", context), "unverified")
    context["p"]["unit"] = "s"
    result = verify(task, r"\frac{h}{p}", context)
    assert_status(result, "unverified")
    assert "unit" in result["error_notes"][0].lower()


@pytest.mark.parametrize("unit", ["second", "unknown_unit", "", "m("])
def test_bad_unit_cannot_be_ignored(solver, unit):
    _, verify = solver
    context = {"units": {"v": unit, "s": "meter", "t": "second"}}
    assert_status(verify(r"v=\frac{s}{t}", "s/t", context), "unverified")


def test_units_in_sums_and_plain_meanings(solver):
    _, verify = solver
    assert_status(verify("x+y", "y+x", {"x": "m", "y": "cm"}), "verified")
    assert_status(verify("x+y", "y+x", {"x": "m", "y": "s"}), "unverified")
    assert_status(verify("x+y", "y+x", {"x": {"unit": "m"}}), "unverified")
    assert_status(verify("m v", "v m", {"m": "mass", "v": "velocity"}), "verified")


@pytest.mark.parametrize(
    ("equation", "candidate", "units"),
    [
        (r"E=\frac{F}{q}", "F/q", {"E": "V/m", "F": "N", "q": "C"}),
        (r"\phi=E A", "E A", {r"\phi": "V*m", "E": "V/m", "A": "m^2"}),
        (r"\varepsilon_0=\frac{Q_{enc}}{E A}", r"\frac{Q_{enc}}{E A}",
         {r"\varepsilon_0": "F/m", "Q_enc": "C", "E": "V/m", "A": "m^2"}),
        ("W=Q V", "Q V", {"W": "J", "Q": "C", "V": "V"}),
        ("Q=I t", "I t", {"Q": "C", "I": "A", "t": "s"}),
        (r"P=\frac{W}{t}", "W/t", {"P": "W", "W": "J", "t": "s"}),
    ],
)
def test_equation_dimensions_and_candidate_must_agree(solver, equation, candidate, units):
    _, verify = solver
    context = {symbol: {"unit": unit} for symbol, unit in units.items()}
    assert_status(verify(equation, candidate, context), "verified")
    assert_status(verify(equation, "2 " + candidate, context), "unverified")
    lhs = equation.split("=")[0]
    context[lhs]["unit"] = "s"
    conflict = verify(equation, candidate, context)
    assert_status(conflict, "unverified")
    note = conflict["error_notes"][0]
    assert "Incompatible units" in note and "second" in note


@pytest.mark.parametrize(
    ("value", "message"),
    [(None, "Missing"), ("  ", "Missing"), ("not_a_unit", "Unknown"),
     ("m()", "Invalid"), ("V/", "Invalid")],
)
def test_invalid_unit_identifies_affected_symbol(solver, value, message):
    _, verify = solver
    result = verify("W=Q V", "Q V", {"units": {"W": "J", "Q": value, "V": "V"}})
    assert_status(result, "unverified")
    note = result["error_notes"][0]
    assert message in note and "unit" in note and "Q" in note


def test_incomplete_or_conflicting_declarations(solver):
    _, verify = solver
    context = {"E": {"meaning": "electric_field", "units": "V/m"}, "d": "m"}
    incomplete = verify("V=E d", "E d", context)
    assert_status(incomplete, "unverified")
    assert "Missing unit for V" in incomplete["error_notes"][0]
    context["units"] = {"V": "V", "E": "s"}
    conflicting = verify("V=E d", "E d", context)
    assert_status(conflicting, "unverified")
    assert "Conflicting units for E" in conflicting["error_notes"][0]


def test_check_equation_even_when_solver_needs_review(solver):
    solve, verify = solver
    equation = "W=Q V"
    result = solve(equation)
    assert result["status"] == "needs_review"
    assert_status(verify(equation, result, {"W": "J", "Q": "C", "V": "V"}), "unverified")
    mismatch = verify(equation, result, {"W": "s", "Q": "C", "V": "V"})
    assert_status(mismatch, "unverified")
    assert "Incompatible units" in mismatch["error_notes"][0]


@pytest.mark.parametrize(
    ("equation", "units"),
    [
        (EXPRESSIONS["Maxwell-Gauss law"],
         {"E": "V/m", r"\rho": "C/m^3", r"\varepsilon_0": "F/m"}),
        (r"\oint \vec{E} \cdot d\vec{A} = \frac{Q_{enc}}{\varepsilon_0}",
         {"E": "V/m", "A": "m^2", "Q_{enc}": "C", r"\varepsilon_0": "F/m"}),
    ],
)
def test_flux_units_do_not_override_manual_review(solver, equation, units):
    solve, verify = solver
    result = solve(equation)
    matching = verify(equation, result, {"units": units})
    assert_status(matching, "unverified")
    assert len(matching["error_notes"]) == 1
    assert "manual review" in matching["error_notes"][0]
    mismatch = verify(equation, result, {"units": {**units, "E": "J"}})
    assert_status(mismatch, "unverified")
    assert mismatch["error_notes"][0] == matching["error_notes"][0]
    assert "Incompatible units" in mismatch["error_notes"][1]


@pytest.mark.parametrize(
    ("task", "candidate"),
    [
        (EXPRESSIONS["Schrödinger expectation value"], "1"),
        (r"\psi", r"\psi"),
        ("x", r"\bra{x}"),
        (r"\int_{", "1"),
        ("not latex", "not latex"),
        ("x", r"\frac{"),
        (r"\lim_{x\to 0}\frac{|x|}{x}", "1"),
        (r"\int_0^1 \frac{1}{x}\,dx", "0"),
    ],
)
def test_unsupported_or_divergent_is_unverified(solver, task, candidate):
    _, verify = solver
    assert_status(verify(task, candidate), "unverified")


def test_needs_review_and_unchecked_steps_are_not_accepted(solver):
    solve, verify = solver
    task = r"\int_0^1 x^2\,dx"
    output = solve(task)
    assert_status(verify(task, {**output, "status": "needs_review"}), "unverified")
    assert_status(verify(task, {**output, "solver_engine": "unparsed"}), "unverified")
    output["steps_json"].insert(1, {"latex": "0=1"})
    assert_status(verify(task, output), "unverified")
