BEGIN;

ALTER TABLE problems
    ADD COLUMN symbols_found TEXT[] NOT NULL DEFAULT '{}';

CREATE INDEX idx_problems_symbols_found ON problems USING GIN (symbols_found);

ALTER TABLE solutions
    DROP CONSTRAINT solutions_verification_status_check,
    ADD CONSTRAINT solutions_verification_status_check
        CHECK (verification_status IN ('unverified', 'verified', 'numerical_only', 'failed')),
    ADD COLUMN solver_engine TEXT,
    ADD COLUMN solver_options JSONB NOT NULL DEFAULT '{}'::jsonb
        CHECK (jsonb_typeof(solver_options) = 'object'),
    ADD COLUMN status TEXT,
    ADD COLUMN final_latex TEXT CHECK (btrim(final_latex) <> '' AND strpos(final_latex, chr(36)) = 0);

COMMIT;
