# Math & Physics Lab

Enter raw LaTeX in the MathLive editor, choose meanings for ambiguous symbols, and inspect the solver's steps, verification notes and step discussions. The backend supports integrals, limits, derivatives, scalar symbols and single-variable real equations. It records unsupported physics notation for review.

## Run locally

### Docker Compose

1. Copy `.env.example` to `.env.docker` and set a private `POSTGRES_PASSWORD`. Keep any local Python `.env` separate. Shell environment variables take precedence, so unset a host-only `DATABASE_URL` before using Compose.
2. With ports 5500 and 8000 free, run `docker compose --env-file .env.docker up --build`.
3. Open [the editor](http://127.0.0.1:5500) and check [API health](http://127.0.0.1:8000/health). The health endpoint checks the API process only. The editor loads MathLive from esm.sh and requires network access.

The database uses a named volume and stays on the Compose network. On an empty volume, PostgreSQL runs the mounted migrations in filename order. An existing volume needs explicit upgrades as described in the [database guide](db/migrations/README.md).

### Windows and PostgreSQL

Use Python 3.14 and PostgreSQL 19 to match the local test setup. From the project root in PowerShell, create a virtual environment and install the pinned runtime and test dependencies.

```powershell
py -3.14 -m venv backend/.venv
& backend/.venv/Scripts/python.exe -m pip install -r backend/requirements-test.txt
```

Create a dedicated database and [apply the migrations](db/migrations/README.md). Set `DATABASE_URL` in the process environment or the ignored root `.env`. A local URL can look like `postgresql://mathlab@127.0.0.1:5432/mathlab` with authentication configured separately. Start these commands in separate terminals.

```powershell
& backend/.venv/Scripts/python.exe -m uvicorn backend.main:app --host 127.0.0.1 --port 8000
& backend/.venv/Scripts/python.exe -m http.server 5500 --bind 127.0.0.1 --directory frontend
```

## Request and storage flow

The static frontend sends equations in JSON. Store only the LaTeX body, with no surrounding math delimiters. For example, send this body to `POST /solve`.

```json
{"domain":"math","latex":"\\int_{-\\infty}^{\\infty} e^{-x^2}\\,dx","symbol_context":{}}
```

1. [FastAPI](backend/main.py) validates the request. The [parser](backend/solver/parser.py) produces a SymPy task or physics metadata, including a normalized tree and extracted symbols.
2. The [disambiguator](backend/solver/disambiguator.py) returns `needs_disambiguation` and `candidates` before solving or writing unresolved scalar problems. Resubmit with a meaning such as `{"\\lambda":{"meaning":"wavelength","unit":"m"}}` in `symbol_context`.
3. The [engine](backend/solver/engine.py) tries SymPy and, where supported, SciPy. Its `status` describes how it computed an answer. The independent [verifier](backend/solver/verifier.py) decides `verification_status`.
4. PostgreSQL stores the input in `problems.latex` and attempts in `solutions`, including `steps_json`, verification status and notes. The [learner](backend/solver/learner.py) checks eligible answers again before setting `is_reusable`. If storage is unavailable, the response can have null IDs and a `storage_warning`. Those results have no saved discussion.

| Route | Behavior |
| --- | --- |
| `POST /problems` | Store a title, domain and raw LaTeX without solving. |
| `GET /problems/{id}` | Fetch the original. Add `include_solution=true` or a specific `solution_id` to restore steps. Use `auto_solve=true` to solve when missing. |
| `GET /problems/similar` | Match a domain and repeated `symbols` parameters. Returns only reusable, verified solutions. |
| `GET` or `POST /problems/{id}/discussions` | Use `solution_id` and zero-based `linked_step_index` as GET parameters or JSON fields. Include `body` when posting. |

## How to read verification

| Badge | Evidence | Reuse |
| --- | --- | --- |
| `verified` | A symbolic SymPy candidate passed the supported independent checks, including exact residual or root checks, numeric comparisons, displayed step consistency and applicable unit checks. | Eligible after the learner rechecks it. |
| `numerical_only` | Independent numerical comparisons agreed but the verifier lacks an exact proof. Samples can miss failures elsewhere, and a root search can be incomplete. | Excluded by default. Internal callers may opt in explicitly. The public similar-problems endpoint always excludes it. |
| `unverified` | The solver or verifier lacked support, found a discrepancy, or could not establish unit consistency. Read `error_notes` for the reason. | Never eligible. The attempt can still be saved for discussion. |

Verification applies to the parsed problem under its declared assumptions. Pint compares dimensions when units are supplied. Without declarations there is no dimensional guarantee. A symbol meaning alone supplies no numerical value or physical law. Vector calculus and bra-ket expressions remain under manual review. Malformed input can return HTTP 422 before there is an attempt to verify.

## API limits and deployment

Set these variables in the server process or through Compose. Local startup reads only `DATABASE_URL` from the root `.env`.

| Variable | Default | Effect |
| --- | --- | --- |
| `MAX_REQUEST_BYTES` | 65536 | Reject larger bodies with 413 before decoding JSON, including streamed bodies. |
| `SOLVE_RATE_LIMIT_PER_MINUTE` | 60 | Rolling 60-second budget per client address for solve submissions and auto-solve requests. A 429 includes `Retry-After` in seconds. |
| `FRONTEND_ORIGINS` | `http://127.0.0.1:5500,http://localhost:5500` | Comma-separated browser origins. Wildcards are ignored. |

Both limits must be positive integers. Budgets live in memory per worker and reset on restart. A shared IP shares a budget. Configure trusted proxy addresses explicitly. Public deployments need authentication, shared throttling across workers and CPU and time limits for expensive symbolic tasks. CORS controls browser access only. Anyone with direct API access can currently post a discussion.

## Tests and CI

With the virtual environment active, run `python scripts/check_latex.py` and `pytest backend/tests`. Without an exported `DATABASE_URL`, the tests start a temporary PostgreSQL cluster using installed server tools. With one set, tests create and drop isolated schemas there. Use a disposable test database with schema creation privileges.

[GitHub Actions](.github/workflows/ci.yml) runs both checks on pushes and pull requests. The delimiter scan rejects dollar characters in JSON fixtures and SQL migrations, including JSON Unicode escapes. Runtime SQL tests enforce literal statements with separate bound values and exercise quoted input against PostgreSQL. Follow [psycopg parameter binding](https://www.psycopg.org/psycopg3/docs/basic/params.html) when adding queries.
