from pathlib import Path

import pytest


@pytest.fixture
def disambiguate(monkeypatch):
    monkeypatch.syspath_prepend(str(Path(__file__).resolve().parents[2]))
    from backend.solver.disambiguator import disambiguate

    return disambiguate


def test_unresolved_lambda(disambiguate):
    symbols_found = [r"\lambda", "h", "p"]
    assert disambiguate(symbols_found, {}) == {
        r"\lambda": ["wavelength", "eigenvalue", "decay_constant"]
    }


def test_resolved_lambda(disambiguate):
    symbols_found = [r"\lambda", "h", "p"]
    assert disambiguate(symbols_found, {r"\lambda": "wavelength"}) == {}


def test_partial_context_preserves_order_and_case(disambiguate):
    symbols_found = ["H", "h", "k", "H", "v", "m", "E", "e", r"\lambda"]
    context = {"v": "volume_flow_rate", r"\lambda": "eigenvalue"}
    result = disambiguate(symbols_found, context)

    assert list(result) == ["H", "k", "m", "E"]
    assert {"hamiltonian", "magnetic_field_strength"} <= set(result["H"])
    assert {"wavenumber", "spring_constant"} <= set(result["k"])
    assert {"mass", "slope"} <= set(result["m"])
    assert {"energy", "electric_field"} <= set(result["E"])


@pytest.mark.parametrize("meaning", [None, "", "  "])
def test_blank_meaning_remains_unresolved(disambiguate, meaning):
    result = disambiguate(["v"], {"v": meaning})
    assert {"velocity", "speed"} <= set(result["v"])


def test_no_ambiguous_symbols(disambiguate):
    assert disambiguate([]) == {}
    assert disambiguate(["x", "h", "e", "p"]) == {}


def test_candidate_lists_are_independent(disambiguate):
    disambiguate(r"\lambda")[r"\lambda"].clear()
    assert "wavelength" in disambiguate([r"\lambda"])[r"\lambda"]
