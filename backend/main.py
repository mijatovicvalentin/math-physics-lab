from fastapi import FastAPI, HTTPException, status
from pydantic import BaseModel, field_validator

from . import db

app = FastAPI()


class ProblemCreate(BaseModel):
    title: str
    domain: str
    raw_latex: str

    @field_validator("raw_latex")
    @classmethod
    def validate_raw_latex(cls, value: str) -> str:
        if not value.strip() or "$" in value or "\x00" in value:
            raise ValueError("Provide a nonempty LaTeX body without dollar delimiters")
        return value


class Problem(ProblemCreate):
    id: int


@app.get("/health")
def health():
    return {"status": "ok"}


@app.post("/problems", response_model=Problem, status_code=status.HTTP_201_CREATED)
def create_problem(problem: ProblemCreate):
    return db.insert_problem(problem.title, problem.domain, problem.raw_latex)


@app.get("/problems/{id}", response_model=Problem)
def get_problem(id: int):
    problem = db.fetch_problem(id)
    if problem is None:
        raise HTTPException(status_code=404, detail="Problem not found")
    return problem
