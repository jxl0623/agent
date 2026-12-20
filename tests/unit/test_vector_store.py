from contextlib import closing
from datetime import datetime, timedelta, timezone
import math
import sqlite3

import pytest

from src.core.vector_store import EMBEDDING_DIM, VectorStore
from src.storage import db as db_module
from src.storage.db import LATEST_VERSION, MIGRATIONS, connect, load_sqlite_vec, migrate


NOW = datetime(2026, 12, 19, 3, 0, tzinfo=timezone.utc)
MODEL = "BAAI/bge-small-zh-v1.5"


def vector(first=0.0, second=0.0):
    return [first, second] + [0.0] * (EMBEDDING_DIM - 2)


def make_v8(path):
    with closing(connect(path)) as con:
        for version in range(1, 9):
            con.executescript(MIGRATIONS[version].read_text(encoding="utf-8"))
            con.execute(
                "INSERT INTO schema_version(version,applied_at) VALUES (?,?)",
                (version, NOW.isoformat()),
            )
            con.commit()
    return path


def migrated(path):
    with closing(connect(path)) as con:
        migrate(con)
    return path


def test_migration_009_from_nonempty_v8_backs_up_preserves_and_is_repeatable(tmp_path):
    path = make_v8(tmp_path / "v8.db")
    with closing(connect(path)) as con:
        with con:
            con.execute("INSERT INTO users(qq,created_at) VALUES ('owner',?)", (NOW.isoformat(),))
            con.execute("INSERT INTO messages(user_id,role,content,ts) VALUES (1,'user','keep',?)", (NOW.isoformat(),))
        assert migrate(con) == LATEST_VERSION == 12
        assert migrate(con) == LATEST_VERSION
        assert [row[0] for row in con.execute("SELECT version FROM schema_version ORDER BY version")] == list(range(1, LATEST_VERSION + 1))
        assert con.execute("SELECT content FROM messages").fetchone()[0] == "keep"
        names = {row[0] for row in con.execute("SELECT name FROM sqlite_master WHERE type='table'")}
        assert {"embeddings", "embedding_vectors"} <= names
        assert con.execute("SELECT vec_version()").fetchone()[0] == "v0.1.9"
    backups = list(tmp_path.glob("v8.db.*.bak"))
    assert len(backups) == 1
    with closing(sqlite3.connect(backups[0])) as backup:
        assert backup.execute("SELECT max(version) FROM schema_version").fetchone()[0] == 8
        assert backup.execute("SELECT content FROM messages").fetchone()[0] == "keep"
        assert backup.execute("SELECT count(*) FROM sqlite_master WHERE name='embeddings'").fetchone()[0] == 0


def test_migration_009_failure_rolls_back_virtual_and_metadata_tables(tmp_path, monkeypatch):
    path = make_v8(tmp_path / "rollback.db")
    bad = tmp_path / "009_bad.sql"
    bad.write_text(
        "CREATE TABLE embeddings(id INTEGER PRIMARY KEY);\n"
        "CREATE VIRTUAL TABLE embedding_vectors USING vec0(embedding float[512]);\n"
        "CREATE INDEX broken ON missing_table(value);",
        encoding="utf-8",
    )
    monkeypatch.setitem(db_module.MIGRATIONS, 9, bad)
    with closing(connect(path)) as con:
        with pytest.raises(sqlite3.OperationalError):
            migrate(con)
        assert not con.in_transaction
        assert con.execute("SELECT max(version) FROM schema_version").fetchone()[0] == 8
        names = {row[0] for row in con.execute("SELECT name FROM sqlite_master")}
        assert "embeddings" not in names
        assert "embedding_vectors" not in names
    assert len(list(tmp_path.glob("rollback.db.*.bak"))) == 1


def test_load_sqlite_vec_success_and_safe_failure(monkeypatch):
    con = sqlite3.connect(":memory:")
    try:
        load_sqlite_vec(con)
        assert con.execute("SELECT vec_version()").fetchone()[0] == "v0.1.9"
        other = sqlite3.connect(":memory:")
        try:
            monkeypatch.setattr("sqlite_vec.load", lambda _con: (_ for _ in ()).throw(OSError("secret path")))
            with pytest.raises(RuntimeError, match="^sqlite_vec_unavailable$"):
                load_sqlite_vec(other)
        finally:
            other.close()
    finally:
        con.close()


def test_upsert_get_count_update_delete_and_reopen(tmp_path):
    path = migrated(tmp_path / "store.db")
    store = VectorStore(path)
    first_id = store.upsert("owner", "message", 1, vector(1), model=MODEL, content_hash="hash-a", now=NOW)
    same_id = store.upsert(
        "owner", "message", 1, vector(0, 1), model=MODEL,
        content_hash="hash-b", now=NOW + timedelta(minutes=1),
    )
    assert same_id == first_id
    assert store.count() == store.count(user_id="owner", model=MODEL, source_type="message") == 1
    stored = store.get("owner", "message", 1, model=MODEL)
    assert stored.id == first_id
    assert stored.content_hash == "hash-b"
    assert stored.updated_at == NOW + timedelta(minutes=1)
    assert VectorStore(path).search("owner", vector(0, 1), 1, model=MODEL)[0].source_id == 1
    assert store.delete("owner", "message", 1, model="other") == 0
    assert store.delete("owner", "message", 1, model=MODEL) == 1
    assert store.delete("owner", "message", 1, model=MODEL) == 0
    assert store.get("owner", "message", 1, model=MODEL) is None
    with closing(connect(path)) as con:
        load_sqlite_vec(con)
        assert con.execute("SELECT count(*) FROM embedding_vectors").fetchone()[0] == 0


def test_search_filters_user_model_source_type_limit_and_deterministic_ties(tmp_path):
    path = migrated(tmp_path / "search.db")
    store = VectorStore(path)
    store.upsert("owner", "message", 2, vector(1), model=MODEL, content_hash="m2", now=NOW)
    store.upsert("owner", "memory", 1, vector(1), model=MODEL, content_hash="r1", now=NOW)
    store.upsert("owner", "knowledge", 3, vector(1), model=MODEL, content_hash="k3", now=NOW)
    store.upsert("owner", "message", 4, vector(0, 1), model="other-model", content_hash="other", now=NOW)
    store.upsert("other-user", "message", 99, vector(1), model=MODEL, content_hash="private", now=NOW)

    hits = store.search("owner", vector(1), 2, model=MODEL)
    assert [(hit.source_type, hit.source_id) for hit in hits] == [("knowledge", 3), ("memory", 1)]
    assert all(hit.model == MODEL and hit.distance == pytest.approx(0.0) for hit in hits)
    assert [hit.source_id for hit in store.search(
        "owner", vector(1), 10, model=MODEL, source_types=["message"],
    )] == [2]
    assert store.search("owner", vector(1), 10, model="missing") == []
    assert store.search("owner", vector(1), 10, model=MODEL, source_types=[]) == []
    assert store.search("unknown", vector(1), 10, model=MODEL) == []
    assert all(hit.source_id != 99 for hit in store.search("owner", vector(1), 10, model=MODEL))


@pytest.mark.parametrize("method,args,kwargs", [
    ("upsert", ("", "message", 1, vector(1)), {"model": MODEL, "content_hash": "h", "now": NOW}),
    ("upsert", ("u", "bad", 1, vector(1)), {"model": MODEL, "content_hash": "h", "now": NOW}),
    ("upsert", ("u", "message", True, vector(1)), {"model": MODEL, "content_hash": "h", "now": NOW}),
    ("upsert", ("u", "message", 0, vector(1)), {"model": MODEL, "content_hash": "h", "now": NOW}),
    ("upsert", ("u", "message", 1, [0.0]), {"model": MODEL, "content_hash": "h", "now": NOW}),
    ("upsert", ("u", "message", 1, vector(math.nan)), {"model": MODEL, "content_hash": "h", "now": NOW}),
    ("upsert", ("u", "message", 1, vector(math.inf)), {"model": MODEL, "content_hash": "h", "now": NOW}),
    ("upsert", ("u", "message", 1, vector(1)), {"model": "", "content_hash": "h", "now": NOW}),
    ("upsert", ("u", "message", 1, vector(1)), {"model": MODEL, "content_hash": "", "now": NOW}),
    ("upsert", ("u", "message", 1, vector(1)), {"model": MODEL, "content_hash": "h", "now": NOW.replace(tzinfo=None)}),
    ("search", ("u", vector(1), True), {"model": MODEL}),
    ("search", ("u", vector(1), 0), {"model": MODEL}),
    ("search", ("u", vector(1), 1), {"model": MODEL, "source_types": "message"}),
    ("search", ("u", vector(1), 1), {"model": MODEL, "source_types": ["bad"]}),
])
def test_parameter_validation(tmp_path, method, args, kwargs):
    store = VectorStore(migrated(tmp_path / "invalid.db"))
    with pytest.raises(ValueError):
        getattr(store, method)(*args, **kwargs)
