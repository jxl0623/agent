ALTER TABLE daily_summaries ADD COLUMN source_event_ids TEXT;
ALTER TABLE diaries ADD COLUMN source_event_ids TEXT;
CREATE UNIQUE INDEX daily_summaries_user_date ON daily_summaries(user_id, date);
CREATE UNIQUE INDEX diaries_user_date ON diaries(user_id, date);
