import os

import psycopg
from psycopg.rows import DictRow, dict_row


def connect() -> psycopg.Connection[DictRow]:
    return psycopg.connect(
        os.environ["DATABASE_URL"], row_factory=dict_row, client_encoding="UTF8"
    )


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
