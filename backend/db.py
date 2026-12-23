import os
from collections.abc import Mapping

import psycopg
from psycopg.rows import DictRow, dict_row
from psycopg.types.json import Jsonb


class DatabaseUnavailable(RuntimeError):
    """The application cannot open a PostgreSQL connection."""


def connect() -> psycopg.Connection[DictRow]:
    url = os.getenv("DATABASE_URL")
    if not url:
        raise DatabaseUnavailable("DATABASE_URL is not configured.")
    try:
        return psycopg.connect(url, row_factory=dict_row, client_encoding="UTF8")
    except (psycopg.OperationalError, psycopg.ProgrammingError) as exc:
        raise DatabaseUnavailable("Could not connect to PostgreSQL.") from exc


def insert_problem(title: str, domain: str, raw_latex: str) -> DictRow:
    with connect() as conn:
        cursor = conn.execute(
            """
            INSERT INTO problems (title, domain, latex)
            VALUES (%s, %s, %s)
            RETURNING id, title, domain, latex AS raw_latex
            """,
            (title, domain, raw_latex),
        )
        return next(cursor)


def fetch_problem(problem_id: int) -> DictRow | None:
    with connect() as conn:
        return conn.execute(
            """
            SELECT id, title, domain, latex AS raw_latex
            FROM problems WHERE id = %s
            """,
            (problem_id,),
        ).fetchone()


def problem_for_solution(conn, problem_id: int, *, lock: bool = False) -> DictRow | None:
    # Serialize concurrent auto-solve requests before checking for an existing row.
    if lock:
        return conn.execute(
            """SELECT id, title, domain, latex AS raw_latex, symbol_context, normalized_ast
               FROM problems WHERE id = %s FOR UPDATE""",
            (problem_id,),
        ).fetchone()
    return conn.execute(
        """SELECT id, title, domain, latex AS raw_latex, symbol_context, normalized_ast
           FROM problems WHERE id = %s""",
        (problem_id,),
    ).fetchone()


def latest_solution(conn, problem_id: int, *, solution_id: int | None = None) -> DictRow | None:
    """Restore a selected attempt, defaulting to the most recent one."""
    return conn.execute(
        """
        SELECT s.id AS solution_id, s.problem_id, p.symbols_found, solver_engine, status,
               COALESCE(final_latex, '') AS final_latex, steps_json,
               verification_status, error_notes
        FROM solutions AS s JOIN problems AS p ON p.id = s.problem_id
        WHERE s.problem_id = %(problem_id)s
          AND (%(solution_id)s::bigint IS NULL OR s.id = %(solution_id)s)
        ORDER BY s.id DESC LIMIT 1
        """,
        {"problem_id": problem_id, "solution_id": solution_id},
    ).fetchone()


def step_exists(conn, problem_id: int, solution_id: int, index: int) -> bool:
    return conn.execute(
        """
        SELECT 1 FROM solutions WHERE problem_id = %s AND id = %s
          AND %s BETWEEN 0 AND jsonb_array_length(steps_json) - 1
        FOR SHARE
        """,
        (problem_id, solution_id, index),
    ).fetchone() is not None


def list_discussions(conn, problem_id: int, solution_id: int, index: int) -> list[DictRow]:
    return conn.execute(
        """
        SELECT id, problem_id, solution_id, linked_step_index, body, created_at
        FROM discussions
        WHERE problem_id = %s AND solution_id = %s AND linked_step_index = %s
        ORDER BY created_at, id
        """,
        (problem_id, solution_id, index),
    ).fetchall()


def insert_discussion(conn, problem_id: int, solution_id: int, index: int, body: str) -> DictRow:
    return conn.execute(
        """
        INSERT INTO discussions (problem_id, solution_id, linked_step_index, body)
        VALUES (%s, %s, %s, %s)
        RETURNING id, problem_id, solution_id, linked_step_index, body, created_at
        """,
        (problem_id, solution_id, index, body),
    ).fetchone()


def save_solution(conn, record: Mapping) -> DictRow:
    """Store an attempt in the caller's transaction. It starts outside the library."""
    options = {k: record[k] for k in ("at", "bracket") if record.get(k) is not None}
    problem_id = record.get("problem_id", record.get("id"))
    problem = {
        "id": problem_id,
        "domain": record["domain"],
        "latex": record["raw_latex"],
        "ast": Jsonb(record["normalized_ast"]),
        "context": Jsonb(record.get("symbol_context", {})),
        "symbols": record["symbols_found"],
    }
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
                  (normalized_ast IS NULL AND symbols_found = '{}'
                      AND (symbol_context = '{}' OR symbol_context = %(context)s))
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
             steps_json, verification_status, error_notes)
        VALUES (%s, %s, %s, %s, %s, %s, %s, %s)
        RETURNING problem_id, id AS solution_id, verification_status
        """,
        (
            problem_id, record.get("solver_engine"), Jsonb(options), record.get("status"),
            record["final_latex"] or None, Jsonb(record.get("steps_json", [])),
            record["verification_status"], Jsonb(record.get("error_notes", [])),
        ),
    ).fetchone()
