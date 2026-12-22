"""SymPy-first solver for raw LaTeX (SymPy's Lark backend) or SymPy tasks."""

import math
import re
import warnings

import numpy as np
import sympy as sp
from lark import Tree
from lark.exceptions import LarkError
from scipy import differentiate, integrate, interpolate, optimize
from sympy.core.function import AppliedUndef
from sympy.parsing.latex import LaTeXParsingError, parse_latex


_OPERATIONS = {
    sp.Integral: "Evaluate the integral",
    sp.Limit: "Evaluate the limit",
    sp.Derivative: "Differentiate",
    sp.Equality: "Solve over the real numbers",
}
_UNEVALUATED = (sp.Integral, sp.Limit, sp.Derivative, sp.ConditionSet, sp.CRootOf)
_FAILURES = (ArithmeticError, ValueError, TypeError, NotImplementedError, sp.PolynomialError)
_HIGHER_DERIVATIVE = re.compile(r"\\frac\{d\^([1-9]|\{[1-9]\d*\})\}\{d\s*([a-zA-Z])\^\1\}")


def _parse(latex: str) -> sp.Basic:
    if not latex.strip() or "$" in latex:
        raise ValueError("Expected a raw LaTeX body")
    text = re.sub(r"\\(?:left|right)\b", "", latex.strip())
    # Lark treats e as a variable and lacks a token for the constant pi.
    text = re.sub(r"\\pi\b", r"\\mathit{pi}", text)
    # Lark otherwise interprets the denominator of d^2/dx^2 as a variable x^2.
    derivative = _HIGHER_DERIVATIVE.match(text)
    if derivative:
        text = text[derivative.end():].strip()
    task = parse_latex(text, backend="lark")
    if isinstance(task, Tree) and task.data == "_ambig" and text.startswith(r"\lim"):
        # A leading limit applies to the whole expression, including its exponent.
        limits = [child for child in task.children if isinstance(child, sp.Limit)]
        if len(limits) == 1:
            task = limits[0]
    if not isinstance(task, sp.Basic):
        raise ValueError("Ambiguous input")
    task = task.xreplace({sp.Symbol("e"): sp.E, sp.Symbol("pi"): sp.pi})
    if derivative:
        order, variable = derivative.groups()
        return sp.Derivative(task, (sp.Symbol(variable), int(order.strip("{}"))))
    return task


def _symbolic(task):
    if isinstance(task, sp.Equality):
        variable, = task.free_symbols
        return sp.solveset(task, variable, domain=sp.S.Reals)
    return task.doit()


def _quadrature(task):
    (variable, lower, upper), = task.limits
    if task.free_symbols:
        raise ValueError("Numerical integration needs numeric bounds and parameters")
    with warnings.catch_warnings():
        warnings.simplefilter("error", integrate.IntegrationWarning)
        value, error = integrate.quad(
            lambda x: float(task.function.evalf(subs={variable: x})),
            float(lower), float(upper), epsabs=1e-10, epsrel=1e-10,
        )
    if not math.isfinite(error) or error > 1e-8 * max(1, abs(value)):
        raise ValueError("Quadrature did not converge")
    return sp.Float(value, 12), f"Quadrature estimated an absolute error of {error:.2g}."


def _roots(task, bracket):
    variable, = task.free_symbols
    expression = task.lhs - task.rhs
    if bracket is None:
        # Isolate all distinct real polynomial roots before refining them.
        poly = sp.Poly(expression, variable).sqf_part()
        expression = poly.as_expr()
        intervals = [bounds for bounds, _ in poly.intervals(eps=sp.Rational(1, 1000))]
    else:
        intervals = [bracket]

    def residual(x):
        return float(expression.evalf(subs={variable: x}))

    roots = []
    for lower, upper in intervals:
        root = float(lower) if lower == upper else optimize.brentq(residual, float(lower), float(upper))
        if not math.isfinite(root) or not math.isclose(residual(root), 0, abs_tol=1e-8):
            raise ValueError("Root failed the residual check")
        roots.append(sp.Float(root, 12))
    if not roots:
        raise ValueError("No isolated roots")
    note = "Checked the residual for each real root." if bracket is None else (
        "Checked the residual for one root in the supplied bracket."
    )
    return sp.FiniteSet(*roots), note


def _limit(task):
    expression, variable, point, direction = task.args
    sides = [-1, 1] if str(direction) == "+-" else [1 if str(direction) == "+" else -1]
    estimates = []
    for side in sides:
        for scale in (10**4, 10**6):
            samples = []
            for offset in (1, 2, 4):
                h = sp.Rational(offset, scale)
                x = sp.sign(point) / h if point.is_infinite else point + side * h
                samples.append(float(expression.evalf(subs={variable: x})))
            fit = interpolate.BarycentricInterpolator([1, 2, 4], samples, rng=0)
            estimates.append(float(fit(0)))
    if not np.allclose(estimates, estimates[0], rtol=1e-8, atol=1e-9):
        raise ValueError("Limit estimates disagree")
    return sp.Float(estimates[-1], 10), "Extrapolated values agreed at two scales."


def _numerical(task, at, bracket):
    if isinstance(task, sp.Integral):
        return _quadrature(task)
    if isinstance(task, sp.Equality):
        return _roots(task, bracket)
    if isinstance(task, sp.Limit):
        return _limit(task)
    if at is None or len(task.variables) != 1:
        raise ValueError("Numerical differentiation needs a point and a first derivative")
    variable, = task.variables
    function = np.vectorize(lambda x: float(task.expr.evalf(subs={variable: x})))
    result = differentiate.derivative(function, float(at))
    if not result.success:
        raise ValueError("Differentiation did not converge")
    return sp.Float(result.df, 10), "Finite differences converged at the supplied point."


def solve(
    raw_latex: str | sp.Basic,
    *,
    at: float | None = None,
    bracket: tuple[float, float] | None = None,
) -> dict:
    """Solve a calculus task or a univariate real equation.

    Optional at specifies a derivative evaluation point. For numerical equation
    solving, bracket requests one root within a sign-changing interval.
    """
    steps = []
    engine = "sympy"

    def finish(status, title, latex, note):
        steps.append({"step": len(steps) + 1, "title": title, "latex": latex, "note": note})
        return {
            "solver_engine": engine,
            "final_latex": latex,
            "steps_json": steps,
            "status": status,
        }

    def review(reason):
        return finish("needs_review", "Review required", "", "unverified — " + reason)

    try:
        task = _parse(raw_latex) if isinstance(raw_latex, str) else raw_latex
    except (LarkError, LaTeXParsingError, *_FAILURES):
        return review("The LaTeX could not be parsed unambiguously.")
    if type(task) not in _OPERATIONS or task.has(AppliedUndef, sp.nan, sp.zoo):
        return review("Unsupported operation or undefined function.")
    if isinstance(task, sp.Equality) and len(task.free_symbols) != 1:
        return review("An equation needs a single unknown.")

    displayed = task
    if at is not None:
        if not isinstance(task, sp.Derivative) or task.derivative_count != 1:
            return review("A point requires a first derivative.")
        if not isinstance(at, (int, float, sp.Number)) or not math.isfinite(at):
            return review("The evaluation point must be a finite real number.")
        displayed = sp.Subs(task, task.variables[0], at)
    steps.append({
        "step": 1, "title": _OPERATIONS[type(task)], "latex": sp.latex(displayed),
        "note": "Parsed as a SymPy expression.",
    })
    try:
        answer = _symbolic(task)
        if not answer.has(*_UNEVALUATED):
            if at is not None:
                answer = answer.subs(task.variables[0], at)
            if answer.has(sp.oo, -sp.oo, sp.zoo, sp.nan, sp.AccumBounds):
                return review("No finite, unique value was established.")
            return finish(
                "solved_symbolic", "Symbolic result", sp.latex(answer), "Evaluated by SymPy."
            )
    except _FAILURES:
        pass

    engine = "scipy"
    try:
        answer, note = _numerical(task, at, bracket)
        if not answer.has(sp.oo, -sp.oo, sp.zoo, sp.nan):
            return finish(
                "solved_numerical", "Numerical estimate", sp.latex(answer),
                f"{note} Exact value unverified.",
            )
    except (integrate.IntegrationWarning, RuntimeError, *_FAILURES):
        pass
    return review("A reliable numerical value could not be established.")
