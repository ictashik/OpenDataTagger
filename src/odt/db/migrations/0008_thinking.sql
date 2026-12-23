-- The reasoning a server sent with a completion, for a call that asked for
-- thinking (DESIGN §27). Both NULL when the call did not ask, or the reply
-- carried none.
ALTER TABLE attempts ADD COLUMN thinking TEXT;           -- at most the first 16384 characters
ALTER TABLE attempts ADD COLUMN thinking_chars INTEGER;  -- characters the server sent, before the cut
