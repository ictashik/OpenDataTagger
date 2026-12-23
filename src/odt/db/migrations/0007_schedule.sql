-- Night shift (DESIGN §24).
ALTER TABLE machines ADD COLUMN hours TEXT;      -- JSON list of windows; NULL = any time
ALTER TABLE runs ADD COLUMN start_after TEXT;    -- ISO-8601 with offset
