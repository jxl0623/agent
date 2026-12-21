CREATE TABLE llm_usage (
    id INTEGER PRIMARY KEY,
    ts TEXT NOT NULL,
    date TEXT NOT NULL,
    kind TEXT NOT NULL CHECK(kind IN ('chat','tool_chat','json','vision')),
    task TEXT,
    model TEXT NOT NULL,
    prompt_tokens INTEGER CHECK(prompt_tokens IS NULL OR prompt_tokens >= 0),
    completion_tokens INTEGER CHECK(completion_tokens IS NULL OR completion_tokens >= 0),
    total_tokens INTEGER CHECK(total_tokens IS NULL OR total_tokens >= 0),
    latency_ms REAL CHECK(latency_ms IS NULL OR latency_ms >= 0),
    CHECK(length(trim(date)) > 0),
    CHECK(length(trim(model)) > 0)
);
CREATE INDEX llm_usage_date_kind ON llm_usage(date, kind);
