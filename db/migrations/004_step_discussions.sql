BEGIN;

ALTER TABLE solutions ADD UNIQUE (problem_id, id);

-- Existing problem-wide discussions keep both links null.
ALTER TABLE discussions
    ADD COLUMN solution_id BIGINT,
    ADD COLUMN linked_step_index INTEGER CHECK (linked_step_index >= 0),
    ADD CHECK ((solution_id IS NULL) = (linked_step_index IS NULL)),
    ADD FOREIGN KEY (problem_id, solution_id)
        REFERENCES solutions (problem_id, id) ON DELETE CASCADE;

CREATE INDEX idx_discussions_step
    ON discussions (solution_id, linked_step_index, created_at, id);

COMMIT;
