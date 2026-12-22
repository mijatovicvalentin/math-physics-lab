# AGENTS.md

## Stack & Commands
- Backend: Python 3.12+, FastAPI, SymPy, Pint, SciPy, psycopg, pytest (`pytest backend/tests`)
- Frontend: MathLive (`0.111.4+`) `<math-field>` web component + custom virtual keyboard
- DB: PostgreSQL with SQL migrations in `db/migrations/`

## Critical Math/Syntax Rules
- NEVER wrap stored formulas in `$` or `$$` delimiters. Store raw LaTeX bodies only (e.g. `\int_{-\infty}^{\infty} e^{-x^2}\,dx`).
- Always transmit equations inside JSON fields (`{ "latex": "..." }`), never interpolated into HTML/template strings.
- Never let an LLM alone declare a math/physics solution correct. Every step must pass deterministic SymPy/unit checks or be flagged `unverified`.
- Do not modify existing test fixtures in `backend/tests/fixtures/` when implementing features.

## Workflow
- Run `pytest` after every backend change and report exact pass/fail counts.
- Keep changes minimal and scoped to the current task.
