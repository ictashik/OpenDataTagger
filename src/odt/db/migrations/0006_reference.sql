-- Reference documents and retrieval (DESIGN §23).
CREATE TABLE reference_files (
  id TEXT PRIMARY KEY,
  project_id TEXT NOT NULL REFERENCES projects(id) ON DELETE CASCADE,
  filename TEXT NOT NULL,                    -- a label, never used as a path
  file TEXT NOT NULL,                        -- relative to the data directory
  sha256 TEXT NOT NULL,
  size_bytes INTEGER NOT NULL,
  embedding_model TEXT NOT NULL,
  status TEXT NOT NULL CHECK (status IN ('pending','ready','failed')),
  error TEXT,
  chunk_count INTEGER,
  added_at TEXT NOT NULL,
  removed_at TEXT
);
CREATE TABLE reference_chunks (
  file_id TEXT NOT NULL REFERENCES reference_files(id) ON DELETE CASCADE,
  ord INTEGER NOT NULL,
  source TEXT NOT NULL,
  text TEXT NOT NULL,
  embedding BLOB,                            -- float32, unit length; NULL until embedded
  PRIMARY KEY (file_id, ord)
);
ALTER TABLE cells ADD COLUMN sources TEXT;   -- JSON list of the sources the model saw
CREATE TRIGGER sources_rerun AFTER UPDATE OF status ON cells
WHEN OLD.status IN ('done','skipped') AND NEW.status = 'pending'
BEGIN
  UPDATE cells SET sources = NULL WHERE id = NEW.id;
END;
