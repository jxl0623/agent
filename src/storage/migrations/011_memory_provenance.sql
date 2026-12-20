CREATE TABLE memory_sources (
    id INTEGER PRIMARY KEY,
    memory_id INTEGER NOT NULL REFERENCES memory_items(id) ON DELETE CASCADE,
    event_id INTEGER NOT NULL REFERENCES daily_events(id),
    quote TEXT NOT NULL CHECK(length(trim(quote)) > 0),
    created_at TEXT NOT NULL,
    UNIQUE(memory_id, event_id)
);
CREATE INDEX memory_sources_event ON memory_sources(event_id);
