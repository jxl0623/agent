CREATE TABLE schema_version (version INTEGER PRIMARY KEY, applied_at TEXT NOT NULL);
CREATE TABLE users (
    id INTEGER PRIMARY KEY, qq TEXT NOT NULL UNIQUE, nickname TEXT,
    timezone TEXT DEFAULT 'Asia/Shanghai', created_at TEXT NOT NULL
);
CREATE TABLE messages (
    id INTEGER PRIMARY KEY, user_id INTEGER NOT NULL REFERENCES users(id),
    role TEXT NOT NULL CHECK (role IN ('user', 'assistant', 'system')),
    content TEXT NOT NULL, channel TEXT DEFAULT 'qq', ts TEXT NOT NULL, meta TEXT DEFAULT '{}'
);
CREATE INDEX messages_user_ts ON messages(user_id, ts);
CREATE TABLE media (
    id INTEGER PRIMARY KEY, user_id INTEGER NOT NULL REFERENCES users(id),
    message_id INTEGER REFERENCES messages(id), kind TEXT NOT NULL DEFAULT 'image',
    path TEXT NOT NULL, mime TEXT, width INTEGER, height INTEGER, caption TEXT,
    ocr_text TEXT, hash TEXT UNIQUE, created_at TEXT NOT NULL, expires_at TEXT
);
CREATE INDEX media_expires ON media(expires_at);
CREATE TABLE tool_calls (
    id INTEGER PRIMARY KEY, user_id INTEGER NOT NULL REFERENCES users(id),
    message_id INTEGER REFERENCES messages(id), tool TEXT NOT NULL, args TEXT,
    result TEXT, status TEXT NOT NULL, error TEXT, ts TEXT NOT NULL
);
CREATE TABLE memory_items (
    id INTEGER PRIMARY KEY, user_id INTEGER NOT NULL REFERENCES users(id),
    kind TEXT NOT NULL, content TEXT NOT NULL, importance REAL NOT NULL DEFAULT 0.5,
    source_type TEXT, source_id INTEGER, created_at TEXT NOT NULL, last_accessed TEXT
);
CREATE INDEX memory_items_user_created ON memory_items(user_id, created_at);
CREATE TABLE knowledge_notes (
    id INTEGER PRIMARY KEY, user_id INTEGER NOT NULL REFERENCES users(id),
    topic TEXT, raw TEXT, summary TEXT, tags TEXT, created_at TEXT NOT NULL
);
CREATE TABLE memos (
    id INTEGER PRIMARY KEY, user_id INTEGER NOT NULL REFERENCES users(id),
    content TEXT NOT NULL, due_at TEXT, status TEXT NOT NULL DEFAULT 'pending', created_at TEXT NOT NULL
);
CREATE TABLE news_items (
    id INTEGER PRIMARY KEY, source TEXT, source_key TEXT, kind TEXT, url TEXT,
    canonical_url TEXT UNIQUE, title_key TEXT, title TEXT, summary TEXT, published_at TEXT,
    fetched_at TEXT, raw_id TEXT, score REAL, pushed_at TEXT
);
CREATE INDEX news_items_published ON news_items(published_at);
CREATE TABLE daily_events (
    id INTEGER PRIMARY KEY, user_id INTEGER NOT NULL REFERENCES users(id),
    date TEXT NOT NULL, type TEXT NOT NULL, content TEXT NOT NULL,
    importance REAL NOT NULL DEFAULT 0.5, source_type TEXT, source_id INTEGER
);
CREATE INDEX daily_events_user_date ON daily_events(user_id, date);
CREATE TABLE daily_summaries (
    id INTEGER PRIMARY KEY, user_id INTEGER NOT NULL REFERENCES users(id),
    date TEXT NOT NULL, summary TEXT, mood TEXT, highlights TEXT
);
CREATE TABLE diaries (
    id INTEGER PRIMARY KEY, user_id INTEGER NOT NULL REFERENCES users(id),
    date TEXT NOT NULL, content TEXT NOT NULL, mood TEXT
);
CREATE TABLE dreams (
    id INTEGER PRIMARY KEY, user_id INTEGER NOT NULL REFERENCES users(id),
    date TEXT NOT NULL, content TEXT NOT NULL, symbols TEXT
);
CREATE TABLE agent_state (
    user_id INTEGER NOT NULL REFERENCES users(id), key TEXT NOT NULL,
    value TEXT, updated_at TEXT NOT NULL, PRIMARY KEY(user_id, key)
);
CREATE TABLE agent_projects (
    id INTEGER PRIMARY KEY, user_id INTEGER NOT NULL REFERENCES users(id),
    title TEXT NOT NULL, status TEXT, progress TEXT, updated_at TEXT NOT NULL
);
CREATE TABLE interests (
    id INTEGER PRIMARY KEY, user_id INTEGER NOT NULL REFERENCES users(id),
    topic TEXT NOT NULL, curiosity REAL, proficiency REAL, last_explored TEXT
);
CREATE TABLE outbox (
    id INTEGER PRIMARY KEY, user_id INTEGER NOT NULL REFERENCES users(id),
    kind TEXT NOT NULL, payload TEXT NOT NULL, due_at TEXT NOT NULL, status TEXT NOT NULL,
    sent_at TEXT, idem_key TEXT NOT NULL, UNIQUE(user_id, kind, idem_key)
);
CREATE INDEX outbox_status_due ON outbox(status, due_at);
CREATE TABLE job_runs (
    id INTEGER PRIMARY KEY, job TEXT NOT NULL, run_date TEXT NOT NULL, status TEXT NOT NULL,
    started_at TEXT, finished_at TEXT, error TEXT, UNIQUE(job, run_date)
);
CREATE TABLE daily_metrics (
    date TEXT NOT NULL, user_id INTEGER NOT NULL REFERENCES users(id),
    user_messages INTEGER NOT NULL DEFAULT 0, bot_messages INTEGER NOT NULL DEFAULT 0,
    proactive_sent INTEGER NOT NULL DEFAULT 0, proactive_replied INTEGER NOT NULL DEFAULT 0,
    commands INTEGER NOT NULL DEFAULT 0, diary_views INTEGER NOT NULL DEFAULT 0, notes INTEGER NOT NULL DEFAULT 0,
    UNIQUE(date, user_id)
);

CREATE VIRTUAL TABLE messages_fts USING fts5(content, content='messages', content_rowid='id', tokenize='trigram');
CREATE VIRTUAL TABLE memory_items_fts USING fts5(content, content='memory_items', content_rowid='id', tokenize='trigram');
CREATE VIRTUAL TABLE knowledge_notes_fts USING fts5(raw, summary, content='knowledge_notes', content_rowid='id', tokenize='trigram');
CREATE VIRTUAL TABLE media_fts USING fts5(caption, ocr_text, content='media', content_rowid='id', tokenize='trigram');

CREATE TRIGGER messages_ai AFTER INSERT ON messages BEGIN
    INSERT INTO messages_fts(rowid, content) VALUES(new.id, new.content);
END;
CREATE TRIGGER messages_ad AFTER DELETE ON messages BEGIN
    INSERT INTO messages_fts(messages_fts, rowid, content) VALUES('delete', old.id, old.content);
END;
CREATE TRIGGER messages_au AFTER UPDATE ON messages BEGIN
    INSERT INTO messages_fts(messages_fts, rowid, content) VALUES('delete', old.id, old.content);
    INSERT INTO messages_fts(rowid, content) VALUES(new.id, new.content);
END;
CREATE TRIGGER memory_items_ai AFTER INSERT ON memory_items BEGIN
    INSERT INTO memory_items_fts(rowid, content) VALUES(new.id, new.content);
END;
CREATE TRIGGER memory_items_ad AFTER DELETE ON memory_items BEGIN
    INSERT INTO memory_items_fts(memory_items_fts, rowid, content) VALUES('delete', old.id, old.content);
END;
CREATE TRIGGER memory_items_au AFTER UPDATE ON memory_items BEGIN
    INSERT INTO memory_items_fts(memory_items_fts, rowid, content) VALUES('delete', old.id, old.content);
    INSERT INTO memory_items_fts(rowid, content) VALUES(new.id, new.content);
END;
CREATE TRIGGER knowledge_notes_ai AFTER INSERT ON knowledge_notes BEGIN
    INSERT INTO knowledge_notes_fts(rowid, raw, summary) VALUES(new.id, new.raw, new.summary);
END;
CREATE TRIGGER knowledge_notes_ad AFTER DELETE ON knowledge_notes BEGIN
    INSERT INTO knowledge_notes_fts(knowledge_notes_fts, rowid, raw, summary) VALUES('delete', old.id, old.raw, old.summary);
END;
CREATE TRIGGER knowledge_notes_au AFTER UPDATE ON knowledge_notes BEGIN
    INSERT INTO knowledge_notes_fts(knowledge_notes_fts, rowid, raw, summary) VALUES('delete', old.id, old.raw, old.summary);
    INSERT INTO knowledge_notes_fts(rowid, raw, summary) VALUES(new.id, new.raw, new.summary);
END;
CREATE TRIGGER media_ai AFTER INSERT ON media BEGIN
    INSERT INTO media_fts(rowid, caption, ocr_text) VALUES(new.id, new.caption, new.ocr_text);
END;
CREATE TRIGGER media_ad AFTER DELETE ON media BEGIN
    INSERT INTO media_fts(media_fts, rowid, caption, ocr_text) VALUES('delete', old.id, old.caption, old.ocr_text);
END;
CREATE TRIGGER media_au AFTER UPDATE ON media BEGIN
    INSERT INTO media_fts(media_fts, rowid, caption, ocr_text) VALUES('delete', old.id, old.caption, old.ocr_text);
    INSERT INTO media_fts(rowid, caption, ocr_text) VALUES(new.id, new.caption, new.ocr_text);
END;
