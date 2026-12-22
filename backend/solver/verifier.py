"""Verify a candidate against the original problem, without calling the solver."""

import math
import re
from collections.abc import Mapping
from tokenize import TokenError

import pint
import sympy as sp
from lark.exceptions import LarkError
from sympy.core.evalf import PrecisionExhausted
from sympy.core.function import AppliedUndef
from sympy.parsing.latex import LaTeXParsingError

from .engine import _parse


_UNITS = pint.UnitRegistry()
_UNIT_NAMES = frozenset(dir(_UNITS))
_QUANTUM = re.compile(
    r"\\(?:langle|rangle|bra|ket|braket|hat|widehat|psi|hbar|dagger)\b|[⟨⟩ψ]|<[^>]*\||\|[^<]*>",
    re.IGNORECASE,
)
_POINTS = (sp.Rational(2, 7), sp.Rational(5, 4), sp.Rational(19, 7), sp.Rational(-7, 5))


def _read(source):
    text = sp.latex(source) if isinstance(source, sp.Basic) else source
    if not isinstance(text, str) or not text.strip() or "$" in text:
        raise ValueError("Missing or invalid raw LaTeX.")
    if _QUANTUM.search(text):
        raise ValueError("Quantum and bra-ket expressions require manual review.")
    # Lark can otherwise turn prose into a product of single-letter variables.
    if isinstance(source, str) and re.search(r"(?<![\\A-Za-z])[A-Za-z]{3,}", text):
        raise ValueError("Unrecognized text in the LaTeX expression.")
    if isinstance(source, sp.Basic):
        expr = source
    elif text == r"\emptyset":
        expr = sp.S.EmptySet
    elif text.startswith(r"\left\{") and text.endswith(r"\right\}"):
        items = text.removeprefix(r"\left\{").removesuffix(r"\right\}")
        expr = sp.FiniteSet(*(_parse(item) for item in items.split(",")))
    else:
        expr = _parse(text)
    if expr.has(AppliedUndef, sp.nan, sp.zoo) or expr.is_commutative is False:
        raise ValueError("Undefined or unsupported expression.")
    return expr


def _unit_map(context):
    if not isinstance(context, Mapping) or not isinstance(context.get("units", {}), Mapping):
        raise ValueError("Expected symbol and unit mappings.")
    units = dict(context.get("units", {}))
    for symbol, entry in context.items():
        if symbol == "units" or symbol in units:
            continue
        if isinstance(entry, Mapping):
            if "unit" in entry or "units" in entry:
                units[symbol] = entry.get("unit", entry.get("units"))
        elif isinstance(entry, str) and entry.strip():
            # Plain names such as "mass" are also used as disambiguation labels.
            if entry in _UNIT_NAMES or len(entry) <= 3 or re.search(r"[/^*]", entry):
                units[symbol] = entry
    if any(not isinstance(unit, str) or not unit.strip() for unit in units.values()):
        raise ValueError("An explicit unit must be a nonempty Pint unit string.")
    return {name: _UNITS.Unit(unit) for name, unit in units.items()}


def _compatible(first, second):
    if not first.is_compatible_with(second):
        raise ValueError(f"Incompatible units {first} and {second}.")


def _unit(expr, units):
    if isinstance(expr, sp.Symbol):
        unit = units.get(sp.latex(expr), units.get(expr.name))
        if unit is None:
            raise ValueError(f"Missing unit for {expr.name}.")
        return unit
    if expr.is_number and expr.is_Atom:
        return _UNITS.dimensionless
    if isinstance(expr, sp.Integral):
        limit, = expr.limits
        variable_unit = _unit(limit[0], units)
        for bound in limit[1:]:
            if bound.free_symbols:
                _compatible(variable_unit, _unit(bound, units))
        return _unit(expr.function, units) * variable_unit
    if isinstance(expr, sp.Limit):
        if expr.args[2].free_symbols:
            _compatible(_unit(expr.args[1], units), _unit(expr.args[2], units))
        return _unit(expr.args[0], units)
    if isinstance(expr, sp.Derivative):
        result = _unit(expr.expr, units)
        for variable, order in expr.variable_count:
            result /= _unit(variable, units) ** int(order)
        return result
    if isinstance(expr, sp.Mul):
        return math.prod((_unit(arg, units) for arg in expr.args), start=_UNITS.dimensionless)
    if isinstance(expr, sp.Add):
        first, *rest = [_unit(arg, units) for arg in expr.args]
        for other in rest:
            _compatible(first, other)
        return first
    if isinstance(expr, sp.Pow):
        _compatible(_unit(expr.exp, units), _UNITS.dimensionless)
        base = _unit(expr.base, units)
        return base if base.dimensionless else base ** float(expr.exp)
    if expr.func in (sp.sin, sp.cos, sp.tan, sp.log, sp.exp):
        _compatible(_unit(expr.args[0], units), _UNITS.dimensionless)
        return _UNITS.dimensionless
    raise ValueError("Cannot infer units for this operation.")


def _compare(actual, candidate):
    a, b = float(actual), float(candidate)
    if not math.isfinite(a) or not math.isfinite(b):
        raise ValueError("A sample was not finite.")
    if not math.isclose(a, b, rel_tol=1e-8, abs_tol=1e-10):
        raise ValueError("Candidate disagrees with independent numerical evaluation.")


def _samples(symbols):
    if not symbols:
        yield {}
        return
    for i in range(len(_POINTS)):
        yield {s: _POINTS[(i + j) % len(_POINTS)] for j, s in enumerate(sorted(symbols, key=str))}


def _check_limit(task, candidate):
    function, variable, point, direction = task.args
    sides = (-1, 1) if str(direction) == "+-" else (1 if str(direction) == "+" else -1,)
    for values in _samples(task.free_symbols):
        target = candidate.evalf(30, subs=values)
        for side in sides:
            for scale in (10**12, 10**18, 10**24):
                position = sp.sign(point) * scale if point.is_infinite else (
                    point.subs(values) + sp.Rational(side, scale)
                )
                _compare(function.evalf(35, subs={**values, variable: position}), target)
    return sp.limit(function - candidate, variable, point, dir=str(direction))


def _quadrature(task):
    """Split finite intervals to avoid losing precision when two halves cancel."""
    (variable, lower, upper), = task.limits
    if lower.is_finite and upper.is_finite:
        middle = (lower + upper) / 2
        return sum(
            sp.Integral(task.function, (variable, a, b)).evalf(25, strict=True)
            for a, b in ((lower, middle), (middle, upper))
        )
    return task.evalf(25, strict=True)


def _check_expression(task, candidate, at):
    if not isinstance(candidate, sp.Expr) or candidate.has(sp.Integral, sp.Limit, sp.Derivative):
        raise ValueError("Expected an evaluated scalar answer.")
    if isinstance(task, sp.Limit):
        return _check_limit(task, candidate)
    if isinstance(task, sp.Integral):
        limit, = task.limits
        if len(limit) == 1:
            # Differentiate the proposed primitive so an integration constant cancels.
            task, candidate = task.function, sp.diff(candidate, limit[0])
        elif len(limit) == 3:
            for values in _samples(task.free_symbols):
                # Strict arbitrary-precision quadrature also checks SciPy results.
                value = _quadrature(task.subs(values))
                _compare(value, candidate.evalf(30, subs=values))
            if candidate.has(sp.Float):
                return None
            return sp.integrate(task.function, limit) - candidate
        else:
            raise ValueError("Unsupported integration bounds.")
    elif isinstance(task, sp.Derivative):
        derivative = sp.diff(task.expr, *task.variable_count)
        task = derivative if at is None else derivative.subs(task.variables[0], at)
    if not isinstance(task, sp.Expr):
        raise ValueError("Unsupported identity.")
    for values in _samples(task.free_symbols | candidate.free_symbols):
        _compare(task.evalf(30, subs=values), candidate.evalf(30, subs=values))
    return task - candidate


def _check_roots(equation, roots):
    variable, = equation.free_symbols
    residual = equation.lhs - equation.rhs
    exact = not roots.has(sp.Float)
    for root in roots:
        if root.is_real is not True:
            raise ValueError("Expected real roots.")
        _compare(residual.evalf(30, subs={variable: root}), 0)
        if exact and sp.simplify(residual.subs(variable, root)) != 0:
            raise ValueError("A candidate root does not satisfy the equation.")
    if residual.is_polynomial(variable):
        if sp.Poly(residual, variable).count_roots(-sp.oo, sp.oo) != len(roots):
            raise ValueError("Candidate set does not include every distinct real root.")
        return exact
    if not roots:
        raise ValueError("Cannot establish that there are no roots.")
    return False


def _check(task, answer, units, at):
    if isinstance(task, sp.Equality):
        if units:
            _compatible(_unit(task.lhs, units), _unit(task.rhs, units))
        if isinstance(answer, sp.Equality) and task.lhs == answer.lhs:
            answer = answer.rhs
        if isinstance(answer, sp.FiniteSet) or answer == sp.S.EmptySet:
            return _check_roots(task, answer)
        if not isinstance(task.lhs, sp.Symbol) or task.lhs in task.rhs.free_symbols:
            return _check_roots(task, sp.FiniteSet(answer))
        task = task.rhs
    if units:
        _compatible(_unit(task, units), _unit(answer, units))
    residual = _check_expression(task, answer, at)
    if residual is None or task.has(sp.Float) or answer.has(sp.Float):
        return False
    if sp.simplify(residual) != 0:
        raise ValueError("The exact symbolic residual is not zero.")
    return True


def verify(raw_latex, result, symbol_context=None, *, at=None) -> dict:
    """Check engine output or a candidate LaTeX body against the original input.

    Units may be supplied as {"x": {"unit": "m"}}, {"units": {"x": "m"}}
    or a direct unit abbreviation such as {"x": "m"}.
    Pass the same numerical point as solve() for derivatives evaluated at a point.
    """
    try:
        task = _read(raw_latex)
        if at is not None and (
            not isinstance(at, (int, float, sp.Number))
            or not math.isfinite(at)
            or not isinstance(task, sp.Derivative)
        ):
            raise ValueError("Invalid derivative evaluation point.")
        output = result if isinstance(result, Mapping) else {"final_latex": result}
        status = output.get("status", "solved_symbolic")
        engine = output.get("solver_engine", "sympy")
        if engine not in ("sympy", "scipy") or status not in ("solved_symbolic", "solved_numerical"):
            raise ValueError("The engine did not produce a solution.")
        final = output.get("final_latex")
        answer = _read(final)
        if "steps_json" in output:
            displayed = task if at is None else sp.Subs(task, task.variables[0], at)
            steps = output["steps_json"]
            expected = [sp.latex(displayed), final]
            if not isinstance(steps, list) or [s["latex"] for s in steps] != expected:
                raise ValueError("The steps do not match the problem and candidate.")
        exact = _check(task, answer, _unit_map(symbol_context or {}), at)
        verified = exact and status == "solved_symbolic" and engine == "sympy"
        return {"verification_status": "verified" if verified else "numerical_only", "error_notes": []}
    except (LarkError, LaTeXParsingError, PrecisionExhausted):
        reason = "Parsing or numerical precision was insufficient for verification."
    except (pint.errors.PintError, TokenError, SyntaxError) as exc:
        reason = f"Invalid unit expression: {exc}"
    except (ArithmeticError, ValueError, TypeError, KeyError, NotImplementedError, sp.PolynomialError) as exc:
        reason = str(exc) or "The expression could not be verified."
    return {"verification_status": "unverified", "error_notes": [reason]}
