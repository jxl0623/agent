ALTER TABLE dreams ADD COLUMN source_event_ids TEXT;
CREATE UNIQUE INDEX dreams_user_date ON dreams(user_id, date);
