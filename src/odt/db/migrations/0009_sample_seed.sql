-- issue #92: which rows a sample takes. NULL for full runs and first-N
-- samples; the seed a random sample was drawn with otherwise (§5 Sampling).
ALTER TABLE runs ADD COLUMN sample_seed INTEGER;
