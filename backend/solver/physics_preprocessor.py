"""Recognize physics notation without assigning scalar meanings to vectors or states."""

import re
from dataclasses import dataclass
from typing import Literal

from sympy.core.alphabets import greeks


@dataclass(slots=True)
class PhysicsNotation:
    notation_family: Literal["vector_calculus", "quantum"]
    symbols_found: list[str]
    normalized_tokens: list[str]
    parse_warning: str
    domain_hint: Literal["physics"] = "physics"
    sympy_expr: None = None


_ALIASES = {
    "∮": r"\oint", "∇": r"\nabla", "·": r"\cdot", "⋅": r"\cdot", "×": r"\times",
    "⟨": r"\langle", "⟩": r"\rangle", "ψ": r"\psi", "ℏ": r"\hbar",
    r"\widehat": r"\hat", r"\mathbf": r"\vec", r"\boldsymbol": r"\vec",
    r"\vert": "|", r"\mid": "|", r"\lvert": "|", r"\rvert": "|",
}
_VECTOR = {r"\vec", r"\oint", r"\nabla"}
_QUANTUM = {
    r"\langle", r"\rangle", r"\bra", r"\ket", r"\braket", r"\hat",
    r"\psi", r"\hbar", r"\dagger",
}
_OPERATORS = {
    r"\vec": "vector", r"\oint": "closed_integral", r"\nabla": "nabla",
    r"\cdot": "dot", r"\times": "cross", r"\frac": "fraction",
    r"\langle": "bra_open", r"\rangle": "ket_close", r"\hat": "operator",
    r"\bra": "bra", r"\ket": "ket", r"\braket": "braket", r"\dagger": "adjoint",
}
_SKIP = {r"\left", r"\right", r"\,", r"\!", r"\;", r"\:", r"\quad", r"\ "}
_SYMBOLS = {"\\" + name for name in greeks} | {
    r"\varepsilon", r"\varphi", r"\vartheta", r"\varrho", r"\hbar",
}
_TOKEN = re.compile(
    r"\\[a-zA-Z]+|\\.|_(?:\{[a-zA-Z0-9]+\}|[a-zA-Z0-9])|\d+(?:\.\d+)?|[^\s]"
)


def preprocess_physics(latex: str) -> PhysicsNotation | None:
    """Return review metadata, or None to continue with the ordinary scalar parser."""
    if not isinstance(latex, str) or not latex.strip() or "$" in latex or "\x00" in latex:
        raise ValueError("Expected a raw LaTeX body")

    text = re.sub(r"\\mathrm\s*\{\s*d\s*\}", "d", latex)
    text = re.sub(r"\\_\s*|_\s+", "_", text)
    tokens = [_ALIASES.get(t, t) for t in _TOKEN.findall(text) if t not in _SKIP]
    if "|" in tokens and ("<" in tokens or ">" in tokens):
        tokens = [r"\langle" if t == "<" else r"\rangle" if t == ">" else t for t in tokens]
    if any(t.lower() in _QUANTUM for t in tokens):
        family = "quantum"
        warning = (
            "Quantum state, bra-ket and operator notation requires manual review. "
            "No deterministic SymPy conversion is available for this notation."
        )
    elif _VECTOR.intersection(tokens) or tokens in ([r"\cdot"], [r"\times"]):
        family = "vector_calculus"
        warning = (
            "Vector calculus notation requires manual review. A deterministic SymPy "
            "conversion needs field components and coordinate or integration data."
        )
    else:
        # A dot or times sign alone between scalar operands is ordinary multiplication.
        return None

    normalized = []
    symbols = []
    for i, token in enumerate(tokens):
        if token == "d" and tokens[i + 1:i + 2] == [r"\vec"]:
            normalized.append("differential")
        elif token in _OPERATORS:
            normalized.append(_OPERATORS[token])
        elif token.startswith("_") and symbols and normalized[-1] == symbols[-1]:
            subscript = token[1:].strip("{}")
            suffix = subscript if len(subscript) == 1 else "{" + subscript + "}"
            symbols[-1] += "_" + suffix
            normalized[-1] = symbols[-1]
        else:
            normalized.append(token)
            if (len(token) == 1 and token.isalpha()) or token.lower() in _SYMBOLS:
                symbols.append(token)
    return PhysicsNotation(family, sorted(set(symbols)), normalized, warning)
