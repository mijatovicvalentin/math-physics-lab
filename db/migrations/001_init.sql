BEGIN;

CREATE TABLE problems (
    id BIGINT GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    title TEXT NOT NULL,
    domain TEXT NOT NULL,
    latex TEXT NOT NULL CHECK (btrim(latex) <> '' AND strpos(latex, chr(36)) = 0),
    normalized_ast JSONB,
    symbol_context JSONB NOT NULL DEFAULT '{}'::jsonb
        CHECK (jsonb_typeof(symbol_context) = 'object'),
    created_at TIMESTAMPTZ NOT NULL DEFAULT now()
);

CREATE INDEX idx_problems_domain ON problems (domain);

CREATE TABLE solutions (
    id BIGINT GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    problem_id BIGINT NOT NULL REFERENCES problems (id) ON DELETE CASCADE,
    steps_json JSONB NOT NULL DEFAULT '[]'::jsonb
        CHECK (jsonb_typeof(steps_json) = 'array'),
    verification_status TEXT NOT NULL DEFAULT 'unverified'
        CHECK (verification_status IN ('unverified', 'verified', 'failed')),
    created_at TIMESTAMPTZ NOT NULL DEFAULT now()
);

CREATE INDEX idx_solutions_problem_id ON solutions (problem_id);

CREATE TABLE symbol_definitions (
    problem_id BIGINT NOT NULL REFERENCES problems (id) ON DELETE CASCADE,
    symbol TEXT NOT NULL,
    definition TEXT NOT NULL,
    unit TEXT,
    PRIMARY KEY (problem_id, symbol)
);

CREATE TABLE discussions (
    id BIGINT GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    problem_id BIGINT NOT NULL REFERENCES problems (id) ON DELETE CASCADE,
    body TEXT NOT NULL,
    created_at TIMESTAMPTZ NOT NULL DEFAULT now()
);

CREATE INDEX idx_discussions_problem_id ON discussions (problem_id);

-- Keep LaTeX backslashes literal in the five golden expressions.
SET LOCAL standard_conforming_strings = on;
INSERT INTO problems (title, domain, latex) VALUES
    ('Gaussian integral', 'math', '\int_{-\infty}^{\infty} e^{-x^2}\,dx'),
    ('Euler limit', 'math', '\lim_{n\to\infty} \left(1+\frac{1}{n}\right)^n'),
    ('de Broglie wavelength', 'physics', '\lambda = \frac{h}{p}'),
    ('Schrödinger expectation value', 'physics', '\langle \psi | \hat{H} | \psi \rangle'),
    ('Maxwell-Gauss law', 'physics', '\nabla \cdot \mathbf{E} = \frac{\rho}{\varepsilon_0}');

COMMIT;
