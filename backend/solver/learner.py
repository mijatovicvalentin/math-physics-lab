"""Store independently checked solutions and retrieve them by domain and symbol overlap."""

from collections.abc import Iterable, Mapping
from contextlib import nullcontext

from .. import db
from . import parser
from .verifier import verify


def _allowed(allow_numerical_only):
    return ["verified", "numerical_only"] if allow_numerical_only is True else ["verified"]


def _symbols(names: Iterable[str]) -> list[str]:
    if isinstance(names, str):
        names = [names]
    return sorted({name.strip() for name in names if name.strip()})


def learn(record: Mapping, *, allow_numerical_only: bool = False, conn=None) -> dict:
    """Save a merged problem, engine result and verification report in one transaction.

    An API problem's id (or problem_id) links a solution to an existing problem.
    Records without an id use the canonical thread for the same domain and assumptions.
    """
    status = record.get("verification_status")
    if status not in _allowed(allow_numerical_only):
        raise ValueError("This verification status is not eligible for reuse.")

    latex = record["raw_latex"]
    context = record.get("symbol_context", {})
    report = verify(latex, record, context, at=record.get("at"))
    if report["verification_status"] != status:
        raise ValueError("Candidate failed independent verification.")

    data = dict(record)
    if data.get("normalized_ast") is None or data.get("symbols_found") is None:
        task = parser.parse(latex)
        if data.get("normalized_ast") is None:
            data["normalized_ast"] = parser.normalized_ast(task)
        if data.get("symbols_found") is None:
            data["symbols_found"] = parser.symbols_found(task)
    data["symbols_found"] = _symbols(data["symbols_found"])

    with (db.connect() if conn is None else nullcontext(conn)) as tx:
        saved = db.save_solution(tx, data)
        tx.execute(
            "UPDATE solutions SET is_reusable = TRUE WHERE id = %s",
            (saved["solution_id"],),
        )
        return saved


def find_similar(
    domain: str, symbols: Iterable[str], *, allow_numerical_only: bool = False, limit: int = 10,
    exclude_problem_id: int | None = None,
) -> list[dict]:
    """Rank same-domain solutions by shared symbols, preferring fewer extra symbols."""
    names = _symbols(symbols)
    if not names:
        return []
    with db.connect() as conn:
        return conn.execute(
            """
            SELECT p.id AS problem_id, p.title, p.domain, p.latex AS raw_latex,
                   p.normalized_ast, p.symbol_context, p.symbols_found,
                   s.id AS solution_id, s.solver_engine, s.status, s.final_latex,
                   s.solver_options -> 'at' AS "at", s.solver_options -> 'bracket' AS bracket,
                   s.steps_json, s.verification_status, s.error_notes,
                   (SELECT count(*) FROM unnest(p.symbols_found) AS sym
                    WHERE sym = ANY(%(symbols)s::text[])) AS overlap
            FROM problems AS p
            JOIN solutions AS s ON s.problem_id = p.id
            WHERE p.domain = %(domain)s AND p.symbols_found && %(symbols)s::text[]
              AND p.id IS DISTINCT FROM %(exclude_problem_id)s
              AND s.is_reusable AND s.verification_status = ANY(%(allowed)s::text[])
            ORDER BY overlap DESC, cardinality(p.symbols_found), s.id DESC
            LIMIT %(limit)s
            """,
            {
                "domain": domain, "symbols": names, "limit": limit,
                "exclude_problem_id": exclude_problem_id,
                "allowed": _allowed(allow_numerical_only),
            },
        ).fetchall()
