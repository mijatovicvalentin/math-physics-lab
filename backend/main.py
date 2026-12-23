import os
from contextlib import asynccontextmanager, nullcontext
from datetime import datetime
from pathlib import Path
from typing import Annotated, Literal

import psycopg
from fastapi import FastAPI, HTTPException, Query, status
from fastapi.exceptions import RequestValidationError
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse
from pydantic import AfterValidator, BaseModel, ConfigDict, Field, computed_field, field_validator
from starlette.config import Config

from . import db
from .solver import disambiguator, engine, learner, parser, verifier
from .solver.physics_preprocessor import PhysicsNotation


@asynccontextmanager
async def lifespan(app: FastAPI):
    # A local development server may supply DATABASE_URL in the project .env.
    env_file = Path(__file__).resolve().parents[1] / ".env"
    if "DATABASE_URL" not in os.environ and env_file.is_file():
        url = Config(env_file)("DATABASE_URL", default=None)
        if url:
            os.environ["DATABASE_URL"] = url
    yield


DEFAULT_FRONTEND_ORIGINS = "http://127.0.0.1:5500,http://localhost:5500"
DATABASE_UNAVAILABLE = "Database temporarily unavailable."


def configure_cors(application: FastAPI) -> None:
    configured = os.getenv("FRONTEND_ORIGINS", DEFAULT_FRONTEND_ORIGINS)
    origins = (entry.strip().rstrip("/") for entry in configured.split(","))
    application.add_middleware(
        CORSMiddleware,
        allow_origins=[origin for origin in origins if origin and origin != "*"],
        allow_credentials=False,
        allow_methods=["GET", "POST"],
        allow_headers=["Content-Type"],
    )


app = FastAPI(lifespan=lifespan, debug=False)
configure_cors(app)


@app.exception_handler(db.DatabaseUnavailable)
async def database_unavailable(request, exc):
    return JSONResponse(status_code=503, content={"detail": DATABASE_UNAVAILABLE})


@app.exception_handler(psycopg.Error)
@app.exception_handler(Exception)
async def internal_error(request, exc):
    return JSONResponse(status_code=500, content={"detail": "Internal server error."})


@app.exception_handler(RequestValidationError)
async def validation_error(request, exc):
    # Retain field-level feedback without echoing the submitted values or exception context.
    errors = [{key: error[key] for key in ("loc", "msg", "type")} for error in exc.errors()]
    return JSONResponse(status_code=422, content={"detail": errors})


def validate_raw_latex(value: str) -> str:
    if not value.strip() or "$" in value or "\x00" in value:
        raise ValueError("Provide a nonempty LaTeX body without dollar delimiters")
    return value


RawLatex = Annotated[str, AfterValidator(validate_raw_latex)]
SymbolContext = dict[str, str | dict[str, str | None] | None]


class ProblemCreate(BaseModel):
    title: str
    domain: str
    raw_latex: RawLatex


class Problem(ProblemCreate):
    id: int


class SolveRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    latex: RawLatex
    domain: str = Field(default="math", pattern=r"\S")
    symbol_context: SymbolContext = Field(default_factory=dict)


class Ambiguity(BaseModel):
    status: Literal["needs_disambiguation"]
    candidates: dict[str, list[str]]


class Solution(BaseModel):
    problem_id: int | None
    solution_id: int | None
    symbols_found: list[str]
    physics_metadata: PhysicsNotation | None = None
    storage_warning: str | None = None
    solver_engine: str | None
    status: str | None
    final_latex: str
    steps_json: list[dict]
    verification_status: Literal["verified", "numerical_only", "unverified"]
    error_notes: list[str]

    @field_validator("verification_status", mode="before")
    @classmethod
    def normalize_legacy_status(cls, status):
        # Older database rows can carry the retired "failed" status.
        return "unverified" if status == "failed" else status

    @computed_field
    @property
    def error_note(self) -> str | None:
        return "\n".join(self.error_notes) or None

    @computed_field
    @property
    def assumption_choices(self) -> dict[str, list[str]]:
        if self.solver_engine == "unparsed":
            return {}
        return disambiguator.disambiguate(self.symbols_found)


class SimilarProblem(Solution):
    problem_id: int
    solution_id: int
    title: str
    domain: str
    raw_latex: RawLatex
    symbol_context: SymbolContext
    verification_status: Literal["verified"]
    overlap: int


class ProblemDetails(Problem):
    symbol_context: SymbolContext | None = None
    solution: Solution | Ambiguity | None = None


StepIndex = Annotated[int, Field(ge=0, description="Zero-based position in steps_json")]


class DiscussionCreate(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    solution_id: int
    linked_step_index: StepIndex
    tag: Literal["assumption_challenge", "unit_domain_note", "alternative_derivation"] | None = None
    body: str = Field(min_length=1, pattern=r"^[^\x00]+$")


class Discussion(DiscussionCreate):
    id: int
    problem_id: int
    created_at: datetime


@app.get("/health")
def health():
    return {"status": "ok"}


@app.post("/problems", response_model=Problem, status_code=status.HTTP_201_CREATED)
def create_problem(problem: ProblemCreate):
    try:
        task = parser.parse(problem.raw_latex)
    except ValueError:
        # Raw drafts are allowed even when the solver cannot parse them.
        return db.insert_problem(problem.title, problem.domain, problem.raw_latex)
    return db.insert_problem(
        problem.title, problem.domain, problem.raw_latex,
        ast=parser.normalized_ast(task), symbols=parser.symbols_found(task),
    )


def _solve(problem: dict, conn=None) -> dict:
    latex = problem["raw_latex"]
    context = problem["symbol_context"]
    try:
        task = parser.parse(latex)
    except ValueError as exc:
        raise HTTPException(status_code=422, detail="The LaTeX could not be parsed unambiguously.") from exc

    symbols = parser.symbols_found(task)
    # Choosing a scalar meaning for E or H cannot resolve vector or operator syntax.
    if not isinstance(task, PhysicsNotation):
        candidates = disambiguator.disambiguate(symbols, context)
        if candidates:
            return {"status": "needs_disambiguation", "candidates": candidates}

    result = engine.solve(task)
    report = verifier.verify(latex, result, context)
    record = {
        "title": type(task).__name__,
        **problem,
        "normalized_ast": parser.normalized_ast(task),
        "symbols_found": symbols,
        **result,
        **report,
    }
    try:
        if report["verification_status"] == "verified":
            saved = learner.learn(record, conn=conn)
        else:
            with (db.connect() if conn is None else nullcontext(conn)) as tx:
                saved = db.save_solution(tx, record)
    except db.DatabaseUnavailable:
        # A computed answer remains usable without a saved discussion thread.
        saved = {
            "problem_id": None,
            "solution_id": None,
            "storage_warning": f"Result not saved. {DATABASE_UNAVAILABLE} Discussions are unavailable.",
        }
    response = {**result, **saved, **report, "symbols_found": symbols}
    if isinstance(task, PhysicsNotation):
        response["physics_metadata"] = task
    return response


@app.post("/solve", response_model=Solution | Ambiguity, response_model_exclude_unset=True)
def solve(request: SolveRequest):
    return _solve({
        "raw_latex": request.latex,
        "domain": request.domain,
        "symbol_context": request.symbol_context,
    })


@app.get("/problems/similar", response_model=list[SimilarProblem], response_model_exclude_unset=True)
def similar_problems(
    domain: Annotated[str, Query(pattern=r"\S")],
    symbols: Annotated[list[str], Query(description="Repeat for each name in symbols_found.")],
    exclude_problem_id: int | None = None,
    limit: Annotated[int, Query(ge=1, le=50)] = 10,
):
    """Return verified library solutions ranked by shared symbols in the same domain."""
    names = [name for group in symbols for name in group.split(",")]
    matches = learner.find_similar(
        domain, names, allow_numerical_only=False, exclude_problem_id=exclude_problem_id, limit=limit,
    )
    return [match for match in matches if match.get("verification_status") == "verified"]


@app.get("/problems/{id}", response_model=ProblemDetails, response_model_exclude_unset=True)
def get_problem(
    id: int, include_solution: bool = False, auto_solve: bool = False, solution_id: int | None = None,
):
    """Optionally fetch the latest attempt, solving only if requested and absent."""
    with db.connect() as conn:
        problem = db.problem_for_solution(conn, id, lock=auto_solve)
        if problem is None:
            raise HTTPException(status_code=404, detail="Problem not found")
        if include_solution or auto_solve or solution_id is not None:
            solution = db.latest_solution(conn, id, solution_id=solution_id)
            if solution is None and solution_id is not None:
                raise HTTPException(status_code=404, detail="Solution not found for this problem")
            if solution is None and auto_solve:
                solution = _solve(problem, conn)
            elif solution and solution["solver_engine"] == "unparsed":
                solution["physics_metadata"] = problem["normalized_ast"]
            problem["solution"] = solution
        else:
            problem.pop("symbol_context")
        return problem


@app.get("/problems/{problem_id}/discussions", response_model=list[Discussion])
def get_discussions(problem_id: int, solution_id: int, linked_step_index: StepIndex):
    with db.connect() as conn:
        if not db.step_exists(conn, problem_id, solution_id, linked_step_index):
            raise HTTPException(status_code=404, detail="Solution step not found")
        return db.list_discussions(conn, problem_id, solution_id, linked_step_index)


@app.post("/problems/{problem_id}/discussions", response_model=Discussion, status_code=201)
def post_discussion(problem_id: int, discussion: DiscussionCreate):
    with db.connect() as conn:
        if not db.step_exists(conn, problem_id, discussion.solution_id, discussion.linked_step_index):
            raise HTTPException(status_code=404, detail="Solution step not found")
        return db.insert_discussion(
            conn, problem_id, discussion.solution_id, discussion.linked_step_index,
            discussion.body, discussion.tag,
        )
