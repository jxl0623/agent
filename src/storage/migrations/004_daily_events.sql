ALTER TABLE daily_events ADD COLUMN ts TEXT;
ALTER TABLE daily_events ADD COLUMN dedupe_key TEXT;
CREATE UNIQUE INDEX daily_events_user_dedupe ON daily_events(user_id, dedupe_key);
ALTER TABLE knowledge_notes ADD COLUMN source_type TEXT;
ALTER TABLE knowledge_notes ADD COLUMN source_id INTEGER;
