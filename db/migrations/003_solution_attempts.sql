BEGIN;

ALTER TABLE solutions
    ADD COLUMN error_notes JSONB NOT NULL DEFAULT '[]'::jsonb
        CHECK (jsonb_typeof(error_notes) = 'array'),
    ADD COLUMN is_reusable BOOLEAN NOT NULL DEFAULT FALSE,
    ADD CONSTRAINT solutions_reuse_requires_verification
        CHECK (NOT is_reusable OR verification_status IN ('verified', 'numerical_only'));

COMMIT;
