-- D26: the worker reports its confidence in its own result (0 to 100) on
-- complete, and a verdict recorded without a score takes that confidence.
ALTER TABLE runs ADD COLUMN confidence double precision
    CHECK (confidence >= 0 AND confidence <= 100);
ALTER TABLE verdicts ALTER COLUMN score DROP NOT NULL;
