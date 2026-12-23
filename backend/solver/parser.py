"""Parse raw LaTeX into a SymPy task and derive its searchable metadata."""

import re
from dataclasses import asdict

import sympy as sp
from lark import Tree
from lark.exceptions import LarkError
from sympy.parsing.latex import LaTeXParsingError, parse_latex

from .physics_preprocessor import PhysicsNotation, preprocess_physics


_HIGHER_DERIVATIVE = re.compile(r"\\frac\{d\^([1-9]|\{[1-9]\d*\})\}\{d\s*([a-zA-Z])\^\1\}")
_LATEX_TOKEN = re.compile(r"\\[A-Za-z]+|\\.|\d+|[^\s]")
_SPACING = {r"\,", r"\!", r"\;", r"\:", r"\ ", r"\quad", r"\qquad", r"\left", r"\right"}


def canonical_latex(latex: str) -> tuple[str, ...]:
    """Ignore presentation spacing without joining control words or separate numbers."""
    return tuple(token for token in _LATEX_TOKEN.findall(latex) if token not in _SPACING)


def _parse_latex(latex: str) -> sp.Basic:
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


def parse(latex: str) -> sp.Basic | PhysicsNotation:
    """Keep unsupported physics notation separate from executable SymPy tasks."""
    try:
        notation = preprocess_physics(latex)
        return notation if notation is not None else _parse_latex(latex)
    except (LarkError, LaTeXParsingError, ArithmeticError, TypeError, ValueError,
            NotImplementedError, sp.PolynomialError) as exc:
        raise ValueError("The LaTeX could not be parsed unambiguously.") from exc


def symbols_found(task: sp.Basic | PhysicsNotation) -> list[str]:
    """Include bound variables and exclude SymPy's limit direction markers."""
    if isinstance(task, PhysicsNotation):
        return task.symbols_found.copy()
    return sorted({sp.latex(s) for s in task.atoms(sp.Symbol) if s.name not in {"+", "-", "+-"}})


def normalized_ast(expr: sp.Basic | PhysicsNotation) -> dict:
    if isinstance(expr, PhysicsNotation):
        return {"type": "PhysicsNotation", **asdict(expr)}
    if expr.is_Atom:
        return {"type": expr.func.__name__, "value": str(expr)}
    return {"type": expr.func.__name__, "args": [normalized_ast(arg) for arg in expr.args]}
