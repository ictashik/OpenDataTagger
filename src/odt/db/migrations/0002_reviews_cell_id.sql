-- reviews(cell_id): the §6 readiness queries (NOT EXISTS / EXISTS over the
-- dependency cells of a row) and the CellView review join look up a cell's
-- latest review by cell_id. Without this index every lookup scans the reviews
-- table, which makes the scheduler's hot path quadratic in the number of
-- reviews. Migration runner: new migrations are new files; nothing else changes.
CREATE INDEX IF NOT EXISTS reviews_cell_id ON reviews (cell_id);
