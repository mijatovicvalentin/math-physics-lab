from contextlib import nullcontext
from typing import Annotated, Literal

from fastapi import FastAPI, HTTPException, status
from pydantic import AfterValidator, BaseModel, ConfigDict, Field

from . import db
from .solver import disambiguator, engine, learner, parser, verifier

app = FastAPI()


def validate_raw_latex(value: str) -> str:
    if not value.strip() or "$" in value or "\x00" in value:
        raise ValueError("Provide a nonempty LaTeX body without dollar delimiters")
    return value


RawLatex = Annotated[str, AfterValidator(validate_raw_latex)]


class ProblemCreate(BaseModel):
    title: str
    domain: str
    raw_latex: RawLatex


class Problem(ProblemCreate):
    id: int


class SolveRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    latex: RawLatex
    domain: str = Field(pattern=r"\S")
    symbol_context: dict[str, str | dict[str, str | None] | None] = Field(default_factory=dict)


class Ambiguity(BaseModel):
    status: Literal["needs_disambiguation"]
    candidates: dict[str, list[str]]


class Solution(BaseModel):
    problem_id: int
    solution_id: int
    solver_engine: str | None
    status: str | None
    final_latex: str
    steps_json: list[dict]
    verification_status: str
    error_notes: list[str]


class ProblemDetails(Problem):
    solution: Solution | Ambiguity | None = None


@app.get("/health")
def health():
    return {"status": "ok"}


@app.post("/problems", response_model=Problem, status_code=status.HTTP_201_CREATED)
def create_problem(problem: ProblemCreate):
    return db.insert_problem(problem.title, problem.domain, problem.raw_latex)


def _solve(problem: dict, conn=None) -> dict:
    latex = problem["raw_latex"]
    context = problem["symbol_context"]
    try:
        task = parser.parse(latex)
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc

    symbols = parser.symbols_found(task)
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
    if report["verification_status"] == "verified":
        saved = learner.learn(record, conn=conn)
    else:
        with (db.connect() if conn is None else nullcontext(conn)) as tx:
            saved = db.save_solution(tx, record)
    return {**result, **report, **saved}


@app.post("/solve", response_model=Solution | Ambiguity)
def solve(request: SolveRequest):
    return _solve({
        "raw_latex": request.latex,
        "domain": request.domain,
        "symbol_context": request.symbol_context,
    })


@app.get("/problems/{id}", response_model=ProblemDetails, response_model_exclude_unset=True)
def get_problem(id: int, include_solution: bool = False, auto_solve: bool = False):
    """Optionally fetch the latest attempt, solving only if requested and absent."""
    with db.connect() as conn:
        problem = db.problem_for_solution(conn, id, lock=auto_solve)
        if problem is None:
            raise HTTPException(status_code=404, detail="Problem not found")
        if include_solution or auto_solve:
            solution = db.latest_solution(conn, id)
            if solution is None and auto_solve:
                solution = _solve(problem, conn)
            problem["solution"] = solution
        return problem
