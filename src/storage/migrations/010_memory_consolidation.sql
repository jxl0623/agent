ALTER TABLE memory_items ADD COLUMN scope TEXT NOT NULL DEFAULT 'user'
    CHECK(length(trim(scope)) > 0);
ALTER TABLE memory_items ADD COLUMN topic TEXT;
ALTER TABLE memory_items ADD COLUMN status TEXT NOT NULL DEFAULT 'active'
    CHECK(status IN ('active','superseded','faded'));
ALTER TABLE memory_items ADD COLUMN superseded_by INTEGER;
ALTER TABLE memory_items ADD COLUMN condensed_at TEXT;
ALTER TABLE memory_items ADD COLUMN faded_at TEXT;
ALTER TABLE memory_items ADD COLUMN updated_at TEXT;

UPDATE memory_items SET updated_at = created_at WHERE updated_at IS NULL;

CREATE INDEX memory_items_user_scope_status
    ON memory_items(user_id, scope, status);
CREATE UNIQUE INDEX memory_items_active_topic
    ON memory_items(user_id, scope, kind, topic)
    WHERE status='active' AND topic IS NOT NULL;
