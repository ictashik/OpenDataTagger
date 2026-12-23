-- Trust (DESIGN §19, §21): votes, gold, arenas.

-- One row per valid answer. A failure has no answer, so no row (I1); provenance is required (I3).
CREATE TABLE votes (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  cell_id INTEGER NOT NULL REFERENCES cells(id) ON DELETE CASCADE,
  role TEXT NOT NULL CHECK (role IN ('answer','escalation','voter','verdict')),
  value TEXT NOT NULL,                       -- canonical answer; a verdict is 'yes' or 'no'
  explanation TEXT,
  sure INTEGER CHECK (sure IN (0,1)),
  machine_id TEXT NOT NULL,
  machine_name TEXT NOT NULL,
  served_model TEXT NOT NULL,
  prompt_tokens INTEGER NOT NULL,
  completion_tokens INTEGER NOT NULL,
  elapsed_ms INTEGER NOT NULL,
  created_at TEXT NOT NULL
);
CREATE INDEX votes_cell ON votes(cell_id);
CREATE TRIGGER votes_need_a_leased_cell BEFORE INSERT ON votes
WHEN (SELECT status FROM cells WHERE id = NEW.cell_id) != 'leased'
BEGIN
  SELECT RAISE(ABORT, 'a vote needs a leased cell');
END;

ALTER TABLE cells ADD COLUMN escalated INTEGER NOT NULL DEFAULT 0;

-- A re-run starts over: the earlier answers and their flag are not evidence for the new one.
CREATE TRIGGER cells_rerun_starts_over AFTER UPDATE OF status ON cells
WHEN OLD.status IN ('done','skipped') AND NEW.status = 'pending'
BEGIN
  DELETE FROM votes WHERE cell_id = NEW.id;
  UPDATE cells SET flag = NULL, escalated = 0 WHERE id = NEW.id;
END;

CREATE TABLE gold (
  column_id TEXT NOT NULL REFERENCES columns(id) ON DELETE CASCADE,
  dataset_id TEXT NOT NULL,
  row_idx INTEGER NOT NULL,
  value TEXT NOT NULL,
  source TEXT NOT NULL CHECK (source IN ('human','agent')),
  updated_at TEXT NOT NULL,
  PRIMARY KEY (column_id, dataset_id, row_idx),
  FOREIGN KEY (dataset_id, row_idx) REFERENCES rows(dataset_id, idx) ON DELETE CASCADE
);
CREATE TRIGGER gold_human_label_stays BEFORE UPDATE ON gold
WHEN OLD.source = 'human' AND NEW.source = 'agent'
BEGIN
  SELECT RAISE(ABORT, 'an agent label never replaces a human label');
END;

CREATE TABLE arenas (
  id TEXT PRIMARY KEY,
  project_id TEXT NOT NULL REFERENCES projects(id) ON DELETE CASCADE,
  column_id TEXT NOT NULL REFERENCES columns(id) ON DELETE CASCADE,
  dataset_id TEXT NOT NULL REFERENCES datasets(id) ON DELETE CASCADE,
  rows TEXT NOT NULL,                        -- JSON list of row indexes
  gold TEXT NOT NULL,                        -- JSON {"<row>": {"value","source"}}; {} = comparison
  created_at TEXT NOT NULL
);
ALTER TABLE runs ADD COLUMN arena_id TEXT REFERENCES arenas(id) ON DELETE CASCADE;
ALTER TABLE runs ADD COLUMN arena_label TEXT;
