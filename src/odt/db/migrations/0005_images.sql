-- Images (DESIGN §22) and graph positions (§24).

-- hosts.kind gains 'sd'. SQLite cannot alter a CHECK, and dropping hosts cascades to machines,
-- so both are copied aside and put back inside the migration's transaction.
CREATE TABLE hosts_keep AS SELECT * FROM hosts;
CREATE TABLE machines_keep AS SELECT * FROM machines;
DROP TABLE hosts;
CREATE TABLE hosts (
  id TEXT PRIMARY KEY,
  name TEXT NOT NULL UNIQUE,
  kind TEXT NOT NULL CHECK (kind IN ('ollama','router','sd')),
  base_url TEXT NOT NULL,
  settings TEXT NOT NULL DEFAULT '{}',
  enabled INTEGER NOT NULL DEFAULT 1,
  created_at TEXT NOT NULL
);
INSERT INTO hosts SELECT id, name, kind, base_url, settings, enabled, created_at FROM hosts_keep;
INSERT INTO machines SELECT * FROM machines_keep;
DROP TABLE hosts_keep;
DROP TABLE machines_keep;

CREATE TABLE images (
  id TEXT PRIMARY KEY,
  cell_id INTEGER NOT NULL REFERENCES cells(id) ON DELETE CASCADE,
  file TEXT NOT NULL UNIQUE,                 -- relative to the data directory; ODT names it
  seed INTEGER NOT NULL,
  params TEXT NOT NULL,                      -- JSON, the request as sent
  machine_id TEXT NOT NULL,
  machine_name TEXT NOT NULL,
  served_model TEXT NOT NULL,
  elapsed_ms INTEGER NOT NULL,
  current INTEGER NOT NULL DEFAULT 1,        -- 0 once the cell was re-run
  verdict TEXT CHECK (verdict IN ('accepted','rejected')),
  verdict_reason TEXT,
  created_at TEXT NOT NULL
);
CREATE INDEX images_cell ON images(cell_id);
CREATE TRIGGER images_rerun AFTER UPDATE OF status ON cells
WHEN OLD.status IN ('done','skipped') AND NEW.status = 'pending'
BEGIN
  UPDATE images SET current = 0 WHERE cell_id = NEW.id;
END;
ALTER TABLE cells ADD COLUMN seed INTEGER;   -- wanted seed for the next generation
ALTER TABLE runs ADD COLUMN seeds_from TEXT; -- run whose seeds to reuse
CREATE TABLE node_positions (
  column_id TEXT PRIMARY KEY REFERENCES columns(id) ON DELETE CASCADE,
  x REAL NOT NULL,
  y REAL NOT NULL
);
