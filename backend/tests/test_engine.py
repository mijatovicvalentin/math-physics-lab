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
def engine(monkeypatch):
    monkeypatch.syspath_prepend(str(Path(__file__).resolve().parents[2]))
    from backend.solver import engine

    return engine


def assert_result(result, status, solver):
    assert result["status"] == status
    assert result["solver_engine"] == solver
    assert result["steps_json"][-1]["latex"] == result["final_latex"]
    for number, step in enumerate(result["steps_json"], start=1):
        assert set(step) == {"step", "title", "latex", "note"}
        assert step["step"] == number
        assert "$" not in step["latex"]
        assert step["title"] and step["note"]
    assert json.loads(json.dumps(result)) == result


@pytest.mark.parametrize(
    ("title", "expected"),
    [("Gaussian integral", sp.sqrt(sp.pi)), ("Euler limit", sp.E)],
)
def test_golden_expressions(engine, title, expected):
    result = engine.solve(EXPRESSIONS[title])
    assert_result(result, "solved_symbolic", "sympy")
    assert result["final_latex"] == sp.latex(expected)


x = sp.Symbol("x")


@pytest.mark.parametrize(
    ("latex", "expected"),
    [
        (r"\int_0^1 x^2\,dx", sp.Rational(1, 3)),
        (r"\int x^2\,dx", x**3 / 3),
        (r"\int_0^{\pi} \sin(x)\,dx", sp.Integer(2)),
        (r"\lim_{x\to 0} \frac{\sin x}{x}", sp.Integer(1)),
        (r"\frac{d}{dx}\left(x^3+2x\right)", 3 * x**2 + 2),
        (r"\frac{d^2}{dx^2} x^3", 6 * x),
        (r"\frac{d^{2}}{d x^{2}} \sin(x)", -sp.sin(x)),
        (r"2x+3=7", sp.FiniteSet(2)),
        (r"x^2-4=0", sp.FiniteSet(-2, 2)),
    ],
)
def test_symbolic_operations(engine, latex, expected):
    result = engine.solve(latex)
    assert_result(result, "solved_symbolic", "sympy")
    assert result["final_latex"] == sp.latex(expected)


def test_unevaluated_integral_uses_quadrature(engine):
    result = engine.solve(r"\int_0^1 x^x\,dx")
    assert_result(result, "solved_numerical", "scipy")
    # Independent quadrature using SymPy's arbitrary-precision evaluation.
    expected = sp.Integral(x**x, (x, 0, 1)).evalf(20)
    assert float(result["final_latex"]) == pytest.approx(float(expected), abs=1e-10)


def test_implicit_polynomial_root_uses_scipy(engine):
    result = engine.solve(r"x^5-x-1=0")
    assert_result(result, "solved_numerical", "scipy")
    root = float(result["final_latex"].removeprefix(r"\left\{").removesuffix(r"\right\}"))
    assert abs(root**5 - root - 1) < 1e-9


def test_bracketed_equation(engine):
    result = engine.solve(r"\cos x=x", bracket=(0, 1))
    assert_result(result, "solved_numerical", "scipy")
    root = float(result["final_latex"].removeprefix(r"\left\{").removesuffix(r"\right\}"))
    assert abs(sp.cos(root) - root) < 1e-9


def test_point_derivative_prefers_sympy(engine):
    result = engine.solve(r"\frac{d}{dx} x^3", at=2)
    assert_result(result, "solved_symbolic", "sympy")
    assert result["final_latex"] == "12"


def test_point_derivative_and_limit_fallback(engine, monkeypatch):
    monkeypatch.setattr(engine, "_symbolic", lambda task: task)
    derivative = engine.solve(sp.Derivative(x**3, x), at=2)
    limit = engine.solve(sp.Limit(sp.sin(x) / x, x, 0, dir="+-"))
    assert_result(derivative, "solved_numerical", "scipy")
    assert_result(limit, "solved_numerical", "scipy")
    assert float(derivative["final_latex"]) == pytest.approx(12)
    assert float(limit["final_latex"]) == pytest.approx(1)


def test_unreliable_quadrature_is_not_a_solution(engine, monkeypatch):
    monkeypatch.setattr(engine, "_symbolic", lambda task: task)
    monkeypatch.setattr(engine.integrate, "quad", lambda *args, **kwargs: (1.0, 0.5))
    result = engine.solve(sp.Integral(x, (x, 0, 1)))
    assert_result(result, "needs_review", "scipy")
    assert result["final_latex"] == ""


def test_numerical_limit_requires_agreement_from_both_sides(engine, monkeypatch):
    monkeypatch.setattr(engine, "_symbolic", lambda task: task)
    result = engine.solve(sp.Limit(sp.Abs(x) / x, x, 0, dir="+-"))
    assert_result(result, "needs_review", "scipy")


@pytest.mark.parametrize(
    "latex",
    [
        r"\int_0^1 \frac{1}{x}\,dx",
        r"\lim_{x\to 0} \frac{1}{x}",
        r"\lim_{x\to\infty}\sin(x)",
        r"x+y=3",
        r"\int_{",
        "",
    ],
)
def test_inconclusive_results_need_review(engine, latex):
    result = engine.solve(latex)
    assert_result(result, "needs_review", "sympy")
    assert result["final_latex"] == ""
    assert "unverified" in result["steps_json"][-1]["note"]
