PRAGMA journal_mode=WAL;
PRAGMA foreign_keys=ON;

CREATE TABLE counters (name TEXT PRIMARY KEY, value INTEGER NOT NULL);   -- 'cell_seq'
CREATE TABLE projects (
  id TEXT PRIMARY KEY,                       -- uuid4 hex
  name TEXT NOT NULL,
  mode TEXT NOT NULL DEFAULT 'text' CHECK (mode IN ('text','image')),
  context_columns TEXT,                      -- JSON list; NULL = every input column
  allowed_machines TEXT,                     -- JSON list of machine ids; NULL = every trusted machine
  created_at TEXT NOT NULL,
  updated_at TEXT NOT NULL
);
CREATE TABLE datasets (
  id TEXT PRIMARY KEY,
  project_id TEXT NOT NULL REFERENCES projects(id) ON DELETE CASCADE,
  filename TEXT NOT NULL,
  columns TEXT NOT NULL,                     -- JSON list of input column names, file order
  row_count INTEGER NOT NULL,
  sha256 TEXT NOT NULL,
  created_at TEXT NOT NULL
);
CREATE TABLE rows (
  dataset_id TEXT NOT NULL REFERENCES datasets(id) ON DELETE CASCADE,
  idx INTEGER NOT NULL,
  data TEXT NOT NULL,                        -- JSON object, all values strings
  PRIMARY KEY (dataset_id, idx)
);
CREATE TABLE columns (
  id TEXT PRIMARY KEY,
  project_id TEXT NOT NULL REFERENCES projects(id) ON DELETE CASCADE,
  name TEXT NOT NULL,
  position INTEGER NOT NULL,
  archived INTEGER NOT NULL DEFAULT 0
);
CREATE UNIQUE INDEX columns_name ON columns(project_id, name) WHERE archived = 0;
CREATE TABLE column_versions (
  id TEXT PRIMARY KEY,
  column_id TEXT NOT NULL REFERENCES columns(id) ON DELETE CASCADE,
  version INTEGER NOT NULL,
  spec TEXT NOT NULL,                        -- JSON ColumnSpec (§8)
  created_at TEXT NOT NULL,
  UNIQUE (column_id, version)
);
CREATE TABLE hosts (
  id TEXT PRIMARY KEY,
  name TEXT NOT NULL UNIQUE,
  kind TEXT NOT NULL CHECK (kind IN ('ollama','router')),
  base_url TEXT NOT NULL,
  settings TEXT NOT NULL DEFAULT '{}',       -- JSON: max_concurrency
  enabled INTEGER NOT NULL DEFAULT 1,
  created_at TEXT NOT NULL
);
CREATE TABLE machines (
  id TEXT PRIMARY KEY,
  host_id TEXT NOT NULL REFERENCES hosts(id) ON DELETE CASCADE,
  name TEXT NOT NULL,
  trusted INTEGER NOT NULL DEFAULT 0,
  drained INTEGER NOT NULL DEFAULT 0,
  healthy INTEGER NOT NULL DEFAULT 0,
  slots INTEGER NOT NULL DEFAULT 1,
  models TEXT NOT NULL DEFAULT '[]',
  context_length INTEGER,
  version TEXT,
  seen_at TEXT,
  UNIQUE (host_id, name)
);
CREATE TABLE runs (
  id TEXT PRIMARY KEY,
  project_id TEXT NOT NULL REFERENCES projects(id) ON DELETE CASCADE,
  dataset_id TEXT NOT NULL REFERENCES datasets(id),
  number INTEGER NOT NULL,
  status TEXT NOT NULL CHECK (status IN
    ('draft','running','paused','waiting','finished','finished_with_errors','stopped')),
  wait_reason TEXT,
  snapshot TEXT NOT NULL,                    -- JSON RunSnapshot (§8). Written once (I2)
  priority INTEGER NOT NULL DEFAULT 0,
  sample_rows INTEGER,
  created_at TEXT NOT NULL,
  started_at TEXT,
  finished_at TEXT,
  UNIQUE (project_id, number)
);
CREATE TABLE cells (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  run_id TEXT NOT NULL REFERENCES runs(id) ON DELETE CASCADE,
  row_idx INTEGER NOT NULL,
  column_id TEXT NOT NULL,
  column_version_id TEXT NOT NULL,
  status TEXT NOT NULL CHECK (status IN
    ('pending','leased','done','skipped','failed','cancelled')),
  value TEXT,
  explanation TEXT,
  tries INTEGER NOT NULL DEFAULT 0,
  machine_id TEXT,
  machine_name TEXT,                         -- kept even if the host is later removed
  served_model TEXT,
  prompt_tokens INTEGER,
  completion_tokens INTEGER,
  elapsed_ms INTEGER,
  error TEXT,
  lease_expires_at REAL,
  flag TEXT,                                 -- why a person should look (set from M3)
  seq INTEGER NOT NULL DEFAULT 0,            -- global change counter, drives live updates
  updated_at TEXT NOT NULL,
  UNIQUE (run_id, row_idx, column_id),
  CHECK (value IS NULL OR status IN ('done','skipped')),
  CHECK (status != 'done' OR (value IS NOT NULL AND machine_id IS NOT NULL
         AND machine_name IS NOT NULL AND served_model IS NOT NULL AND elapsed_ms IS NOT NULL
         AND prompt_tokens IS NOT NULL AND completion_tokens IS NOT NULL))
);
CREATE INDEX cells_run_status ON cells(run_id, status);
CREATE INDEX cells_run_seq ON cells(run_id, seq);
CREATE TABLE attempts (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  cell_id INTEGER NOT NULL REFERENCES cells(id) ON DELETE CASCADE,
  host_id TEXT NOT NULL,
  served_by TEXT,
  model TEXT NOT NULL,
  started_at TEXT NOT NULL,
  elapsed_ms INTEGER,
  outcome TEXT NOT NULL CHECK (outcome IN
    ('ok','invalid','timeout','unreachable','no_capacity','no_eligible_machine','bad_request','server_error')),
  error TEXT,
  prompt_tokens INTEGER,
  completion_tokens INTEGER
);
CREATE TABLE reviews (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  cell_id INTEGER NOT NULL REFERENCES cells(id) ON DELETE CASCADE,
  action TEXT NOT NULL CHECK (action IN ('accept','edit','reject')),
  value TEXT,
  created_at TEXT NOT NULL
);
