"""Store independently checked solutions and retrieve them by domain and symbol overlap."""

from collections.abc import Iterable, Mapping

import sympy as sp
from psycopg.types.json import Jsonb

from .. import db
from .engine import _parse
from .verifier import verify


def _allowed(allow_numerical_only):
    return ["verified", "numerical_only"] if allow_numerical_only is True else ["verified"]


def _symbols(names: Iterable[str]) -> list[str]:
    if isinstance(names, str):
        names = [names]
    return sorted({name.strip() for name in names if name.strip()})


def _ast(expr):
    if expr.is_Atom:
        return {"type": expr.func.__name__, "value": str(expr)}
    return {"type": expr.func.__name__, "args": [_ast(arg) for arg in expr.args]}


def learn(record: Mapping, *, allow_numerical_only: bool = False) -> dict:
    """Save a merged problem, engine result and verification report in one transaction.

    An API problem's id (or problem_id) links a solution to an existing problem.
    Records without an id create a new problem.
    """
    status = record.get("verification_status")
    if status not in _allowed(allow_numerical_only):
        raise ValueError("This verification status is not eligible for reuse.")

    latex = record["raw_latex"]
    context = record.get("symbol_context", {})
    report = verify(latex, record, context, at=record.get("at"))
    if report["verification_status"] != status:
        raise ValueError("Candidate failed independent verification.")

    task = _parse(latex)
    ast = record.get("normalized_ast")
    symbols = record.get("symbols_found")
    if symbols is None:
        # Bound variables matter for search. SymPy represents limit directions as symbols too.
        symbols = [sp.latex(s) for s in task.atoms(sp.Symbol) if s.name not in {"+", "-", "+-"}]
    options = {k: record[k] for k in ("at", "bracket") if record.get(k) is not None}
    problem_id = record.get("problem_id", record.get("id"))
    problem = {
        "id": problem_id,
        "domain": record["domain"],
        "latex": latex,
        "ast": Jsonb(_ast(task) if ast is None else ast),
        "context": Jsonb(context),
        "symbols": _symbols(symbols),
    }

    with db.connect() as conn:
        if problem_id is None:
            problem["title"] = record["title"]
            row = conn.execute(
                """
                INSERT INTO problems (title, domain, latex, normalized_ast, symbol_context, symbols_found)
                VALUES (%(title)s, %(domain)s, %(latex)s, %(ast)s, %(context)s, %(symbols)s)
                RETURNING id
                """,
                problem,
            ).fetchone()
            problem_id = row["id"]
        else:
            # Never change the meaning of an already stored solution.
            row = conn.execute(
                """
                UPDATE problems
                SET normalized_ast = %(ast)s, symbol_context = %(context)s, symbols_found = %(symbols)s
                WHERE id = %(id)s AND domain = %(domain)s AND latex = %(latex)s
                  AND (
                      (normalized_ast IS NULL AND symbol_context = '{}' AND symbols_found = '{}')
                      OR (normalized_ast = %(ast)s AND symbol_context = %(context)s
                          AND symbols_found = %(symbols)s::text[])
                  )
                RETURNING id
                """,
                problem,
            ).fetchone()
            if row is None:
                raise ValueError("Problem or normalized metadata does not match the stored record.")

        return conn.execute(
            """
            INSERT INTO solutions
                (problem_id, solver_engine, solver_options, status, final_latex,
                 steps_json, verification_status)
            VALUES (%s, %s, %s, %s, %s, %s, %s)
            RETURNING problem_id, id AS solution_id, verification_status
            """,
            (
                problem_id, record.get("solver_engine"), Jsonb(options), record.get("status"),
                record["final_latex"], Jsonb(record.get("steps_json", [])), status,
            ),
        ).fetchone()


def find_similar(
    domain: str, symbols: Iterable[str], *, allow_numerical_only: bool = False, limit: int = 10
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
                   s.steps_json, s.verification_status,
                   (SELECT count(*) FROM unnest(p.symbols_found) AS sym
                    WHERE sym = ANY(%(symbols)s::text[])) AS overlap
            FROM problems AS p
            JOIN solutions AS s ON s.problem_id = p.id
            WHERE p.domain = %(domain)s AND p.symbols_found && %(symbols)s::text[]
              AND s.verification_status = ANY(%(allowed)s::text[])
            ORDER BY overlap DESC, cardinality(p.symbols_found), s.id DESC
            LIMIT %(limit)s
            """,
            {
                "domain": domain, "symbols": names, "limit": limit,
                "allowed": _allowed(allow_numerical_only),
            },
        ).fetchall()
