CREATE TABLE embeddings (
    id INTEGER PRIMARY KEY,
    user_id INTEGER NOT NULL REFERENCES users(id),
    source_type TEXT NOT NULL CHECK (source_type IN ('message', 'knowledge', 'memory')),
    source_id INTEGER NOT NULL CHECK (source_id > 0),
    model TEXT NOT NULL,
    content_hash TEXT NOT NULL,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL,
    UNIQUE(user_id, source_type, source_id, model)
);
CREATE INDEX embeddings_user_model_source
    ON embeddings(user_id, model, source_type, source_id);

CREATE VIRTUAL TABLE embedding_vectors USING vec0(
    embedding float[512] distance_metric=cosine,
    user_id integer partition key,
    model text,
    source_type text
);

CREATE TRIGGER embeddings_delete_vector
AFTER DELETE ON embeddings BEGIN
    DELETE FROM embedding_vectors WHERE rowid = old.id;
END;
