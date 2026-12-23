from collections.abc import Iterable, Mapping


_CANDIDATES = {
    r"\lambda": ("wavelength", "eigenvalue", "decay_constant"),
    "k": ("wavenumber", "spring_constant", "boltzmann_constant"),
    "v": ("velocity", "speed", "specific_volume"),
    "m": ("mass", "slope", "magnetic_quantum_number"),
    "E": ("energy", "electric_field", "youngs_modulus"),
    "H": ("hamiltonian", "magnetic_field_strength", "enthalpy"),
}


def disambiguate(
    symbols_found: Iterable[str],
    symbol_context: Mapping[str, str | Mapping | None] | None = None,
) -> dict[str, list[str]]:
    """Return candidates once per unresolved symbol, in first-seen order.

    Symbol names are case-sensitive. Any nonblank meaning resolves a symbol,
    including a custom meaning outside the candidate list.
    """
    context = symbol_context or {}
    if isinstance(symbols_found, str):
        symbols_found = (symbols_found,)

    unresolved = {}
    for symbol in dict.fromkeys(symbols_found):
        if symbol not in _CANDIDATES:
            continue
        meaning = context.get(symbol)
        if isinstance(meaning, Mapping):
            meaning = meaning.get("meaning")
        if not isinstance(meaning, str) or not meaning.strip():
            unresolved[symbol] = list(_CANDIDATES[symbol])
    return unresolved
