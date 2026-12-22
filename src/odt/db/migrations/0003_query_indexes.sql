-- attempts(cell_id): deleting a project cascades cells -> attempts, and SQLite
-- searches attempts by cell_id for every deleted cell. Without the index that is
-- quadratic (8,000 rows x 3 columns: 11 s holding the write lock). The cell
-- inspector reads attempts by cell_id too.
CREATE INDEX IF NOT EXISTS attempts_cell_id ON attempts (cell_id);
-- ready and blocked (DESIGN §6): the pending or failed cells of one column, in
-- row order, so the scheduler's tick stops after the cells it asked for.
CREATE INDEX IF NOT EXISTS cells_run_status_column_row
  ON cells (run_id, status, column_id, row_idx);
-- RunSummary rate (§11): cells finished since a moment ago.
CREATE INDEX IF NOT EXISTS cells_run_status_updated ON cells (run_id, status, updated_at);
-- needs_review and the "flagged" row filter (§11).
CREATE INDEX IF NOT EXISTS cells_flagged ON cells (run_id, row_idx) WHERE flag IS NOT NULL;
