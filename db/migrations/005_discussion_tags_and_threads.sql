BEGIN;

ALTER TABLE discussions ADD COLUMN tag TEXT
    CHECK (tag IS NULL OR (
        solution_id IS NOT NULL AND linked_step_index IS NOT NULL
        AND tag IN ('assumption_challenge', 'unit_domain_note', 'alternative_derivation')
    ));

-- Existing thread links remain valid, including any historical duplicates.
CREATE INDEX idx_problems_normalized_ast ON problems USING hash (normalized_ast)
    WHERE normalized_ast IS NOT NULL;

COMMIT;
