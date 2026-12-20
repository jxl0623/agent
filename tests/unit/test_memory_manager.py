from contextlib import closing
from datetime import datetime, timedelta, timezone
import math
import sqlite3

import pytest

from src.core.memory_manager import MemoryManager, MemoryMutation
from src.core.vector_store import VectorStore
from src.storage.db import LATEST_VERSION, MIGRATIONS, connect, load_sqlite_vec, migrate


NOW = datetime(2026, 12, 19, 16, 0, tzinfo=timezone.utc)
VECTOR = [1.0] + [0.0] * 511


@pytest.fixture
def database(tmp_path):
    path = tmp_path / "memory.db"
    with closing(connect(path)) as con:
        assert migrate(con) == LATEST_VERSION
    return path


def add(manager, content="喜欢手冲咖啡", **kwargs):
    current = kwargs.pop("now", NOW)
    return manager.add("owner", "preference", content, now=current, **kwargs)


def rows(con):
    return [dict(row) for row in con.execute("SELECT * FROM memory_items ORDER BY id")]


def test_add_defaults_and_explicit_fields(database):
    with closing(connect(database)) as con, con:
        manager = MemoryManager(con)
        first = add(manager)
        second = manager.add(
            "owner", "fact", "项目使用蓝色标签", scope="project:x", topic="标签",
            importance=0.8, source_type="daily_event", source_id=7, now=NOW,
        )
        assert isinstance(first, MemoryMutation) and first.action == "created"
        assert first.memory.scope == "user" and first.memory.status == "active"
        assert first.memory.created_at == first.memory.updated_at == NOW
        assert second.memory.scope == "project:x" and second.memory.topic == "标签"
        assert second.memory.importance == 0.8
        assert (second.memory.source_type, second.memory.source_id) == ("daily_event", 7)


def test_same_topic_normalized_content_is_unchanged(database):
    with closing(connect(database)) as con, con:
        manager = MemoryManager(con)
        first = add(manager, " 喜欢   手冲咖啡 ", topic="饮品")
        same = add(manager, "喜欢 手冲咖啡", topic="饮品", importance=0.9, now=NOW + timedelta(hours=1))
        assert same.action == "unchanged" and same.memory.id == first.memory.id
        assert same.memory.updated_at == NOW and same.memory.importance == 0.5
        assert len(rows(con)) == 1


def test_topic_conflict_supersedes_old_and_invalidates_embedding(database):
    with closing(connect(database)) as con, con:
        manager = MemoryManager(con)
        old = add(manager, "常喝热茶", topic="饮品")
    VectorStore(database).upsert(
        "owner", "memory", old.memory.id, VECTOR, model="fake", content_hash="old", now=NOW,
    )
    later = NOW + timedelta(hours=1)
    with closing(connect(database)) as con, con:
        manager = MemoryManager(con)
        new = add(manager, "现在常喝温水", topic="饮品", now=later)
        old_row = manager.get("owner", old.memory.id)
        assert new.action == "superseded" and new.superseded_id == old.memory.id
        assert old_row.status == "superseded" and old_row.superseded_by == new.memory.id
        assert old_row.updated_at == later and new.memory.status == "active"
        assert [item.id for item in manager.list("owner")] == [new.memory.id]
        assert con.execute("SELECT count(*) FROM embeddings").fetchone()[0] == 0
        assert con.execute("SELECT count(*) FROM embedding_vectors").fetchone()[0] == 0


def test_conflict_keys_and_topic_none_deduplication(database):
    with closing(connect(database)) as con, con:
        manager = MemoryManager(con)
        base = add(manager, "固定内容", topic="主题")
        assert manager.add("owner", "fact", "固定内容", topic="主题", now=NOW).action == "created"
        assert manager.add("owner", "preference", "固定内容", scope="project:x", topic="主题", now=NOW).action == "created"
        assert manager.add("owner", "preference", "固定内容", topic="另一主题", now=NOW).action == "created"
        none_a = add(manager, "无主题 内容")
        none_same = add(manager, "无主题   内容")
        none_b = add(manager, "另一条无主题内容")
        assert none_same.action == "unchanged" and none_same.memory.id == none_a.memory.id
        assert none_b.action == "created" and none_b.memory.id != none_a.memory.id
        assert manager.get("owner", base.memory.id).status == "active"


def test_update_content_updates_fts_and_deletes_embedding(database):
    with closing(connect(database)) as con, con:
        memory = add(MemoryManager(con), "旧的散步安排", topic="安排").memory
    VectorStore(database).upsert(
        "owner", "memory", memory.id, VECTOR, model="fake", content_hash="old", now=NOW,
    )
    later = NOW + timedelta(hours=1)
    with closing(connect(database)) as con, con:
        mutation = MemoryManager(con).update(
            "owner", memory.id, content="新的骑行安排", importance=0.7, now=later,
        )
        assert mutation.action == "updated" and mutation.memory.content == "新的骑行安排"
        assert mutation.memory.importance == 0.7 and mutation.memory.updated_at == later
        assert con.execute(
            "SELECT count(*) FROM memory_items_fts WHERE memory_items_fts MATCH ?", ('"新的骑行安排"',),
        ).fetchone()[0] == 1
        assert con.execute(
            "SELECT count(*) FROM memory_items_fts WHERE memory_items_fts MATCH ?", ('"旧的散步安排"',),
        ).fetchone()[0] == 0
        assert con.execute("SELECT count(*) FROM embeddings").fetchone()[0] == 0
        assert con.execute("SELECT count(*) FROM embedding_vectors").fetchone()[0] == 0


def test_update_importance_keeps_embedding_and_unchanged_keeps_timestamp(database):
    with closing(connect(database)) as con, con:
        memory = add(MemoryManager(con), topic="饮品").memory
    VectorStore(database).upsert(
        "owner", "memory", memory.id, VECTOR, model="fake", content_hash="same", now=NOW,
    )
    with closing(connect(database)) as con, con:
        manager = MemoryManager(con)
        unchanged = manager.update("owner", memory.id, content="喜欢手冲咖啡", importance=0.5, now=NOW + timedelta(hours=1))
        changed = manager.update("owner", memory.id, importance=0.9, now=NOW + timedelta(hours=2))
        assert unchanged.action == "unchanged" and unchanged.memory.updated_at == NOW
        assert changed.action == "updated" and changed.memory.importance == 0.9
        assert con.execute("SELECT count(*) FROM embeddings").fetchone()[0] == 1
        assert con.execute("SELECT count(*) FROM embedding_vectors").fetchone()[0] == 1


def test_update_visibility_and_status_rules(database):
    with closing(connect(database)) as con, con:
        manager = MemoryManager(con)
        active = add(manager, topic="饮品").memory
        superseded = add(manager, "改喝温水", topic="饮品", now=NOW + timedelta(hours=1))
        project = add(manager, "项目范围", scope="project:x").memory
        other = manager.add("other", "fact", "其他用户", now=NOW).memory
        con.execute("UPDATE memory_items SET status='faded' WHERE id=?", (project.id,))
        for user, memory_id, scope in [
            ("owner", active.id, "user"), ("owner", project.id, "project:x"),
            ("owner", other.id, "user"), ("other", superseded.memory.id, "user"),
        ]:
            with pytest.raises(LookupError):
                manager.update(user, memory_id, scope=scope, importance=0.7, now=NOW)
        assert manager.get("other", other.id) is not None


def test_delete_cascades_embeddings_but_preserves_source_tables(database):
    with closing(connect(database)) as con, con:
        manager = MemoryManager(con)
        memory = add(manager).memory
        uid = con.execute("SELECT id FROM users WHERE qq='owner'").fetchone()[0]
        con.execute("INSERT INTO messages(user_id,role,content,ts) VALUES (?,?,?,?)", (uid, "user", "保留消息", NOW.isoformat()))
        con.execute("INSERT INTO knowledge_notes(user_id,raw,created_at) VALUES (?,?,?)", (uid, "保留笔记", NOW.isoformat()))
        con.execute("INSERT INTO daily_events(user_id,date,type,content,ts) VALUES (?,?,?,?,?)", (uid, "2026-12-19", "memo", "保留事件", NOW.isoformat()))
    VectorStore(database).upsert("owner", "memory", memory.id, VECTOR, model="fake", content_hash="x", now=NOW)
    with closing(connect(database)) as con, con:
        manager = MemoryManager(con)
        assert manager.delete("owner", memory.id, now=NOW)
        assert not manager.delete("owner", memory.id, now=NOW)
        assert con.execute("SELECT count(*) FROM embeddings").fetchone()[0] == 0
        assert con.execute("SELECT count(*) FROM embedding_vectors").fetchone()[0] == 0
        for table in ("messages", "knowledge_notes", "daily_events"):
            assert con.execute(f"SELECT count(*) FROM {table}").fetchone()[0] == 1


def test_delete_cross_user_and_scope_is_invisible(database):
    with closing(connect(database)) as con, con:
        manager = MemoryManager(con)
        memory = add(manager, scope="project:x").memory
        assert not manager.delete("owner", memory.id, scope="user", now=NOW)
        assert not manager.delete("other", memory.id, scope="project:x", now=NOW)
        assert manager.get("owner", memory.id, scope="project:x") is not None


def test_get_list_filters_and_order(database):
    with closing(connect(database)) as con, con:
        manager = MemoryManager(con)
        first = manager.add("owner", "fact", "一", now=NOW).memory
        second = manager.add("owner", "task", "二", now=NOW + timedelta(hours=1)).memory
        third = manager.add("owner", "fact", "三", scope="project:x", now=NOW + timedelta(hours=2)).memory
        con.execute("UPDATE memory_items SET status='faded' WHERE id=?", (first.id,))
        assert [item.id for item in manager.list("owner")] == [second.id]
        assert [item.id for item in manager.list("owner", status=None)] == [second.id, first.id]
        assert [item.id for item in manager.list("owner", status=None, kind="fact")] == [first.id]
        assert [item.id for item in manager.list("owner", scope="project:x")] == [third.id]
        assert manager.get("other", second.id) is None


@pytest.mark.parametrize("call", [
    lambda m: m.add("", "fact", "x", now=NOW),
    lambda m: m.add("owner", "", "x", now=NOW),
    lambda m: m.add("owner", "fact", " ", now=NOW),
    lambda m: m.add("owner", "fact", "x", scope=" ", now=NOW),
    lambda m: m.add("owner", "fact", "x", topic=" ", now=NOW),
    lambda m: m.add("owner", "x" * 41, "x", now=NOW),
    lambda m: m.add("owner", "fact", "x", scope="x" * 65, now=NOW),
    lambda m: m.add("owner", "fact", "x", topic="x" * 65, now=NOW),
    lambda m: m.add("owner", "fact", "x", importance=True, now=NOW),
    lambda m: m.add("owner", "fact", "x", importance=math.nan, now=NOW),
    lambda m: m.add("owner", "fact", "x", importance=1.1, now=NOW),
    lambda m: m.add("owner", "fact", "x", source_type=" ", now=NOW),
    lambda m: m.add("owner", "fact", "x", source_id=True, now=NOW),
    lambda m: m.add("owner", "fact", "x", now=NOW.replace(tzinfo=None)),
    lambda m: m.list("owner", status="unknown"),
    lambda m: m.list("owner", limit=True),
    lambda m: m.list("owner", kind=" "),
])
def test_input_validation(database, call):
    with closing(connect(database)) as con:
        with pytest.raises(ValueError):
            call(MemoryManager(con))


def test_partial_unique_index_rejects_second_active_topic(database):
    with closing(connect(database)) as con, con:
        memory = add(MemoryManager(con), topic="饮品").memory
        uid = con.execute("SELECT user_id FROM memory_items WHERE id=?", (memory.id,)).fetchone()[0]
        with pytest.raises(sqlite3.IntegrityError):
            con.execute(
                "INSERT INTO memory_items(user_id,kind,content,importance,created_at,scope,topic,status,updated_at) "
                "VALUES (?,?,?,?,?,?,?,?,?)",
                (uid, "preference", "冲突", 0.5, NOW.isoformat(), "user", "饮品", "active", NOW.isoformat()),
            )


def _v9_database(path, *, conflicting_index=False):
    con = connect(path)
    for version in range(1, 10):
        if version == 9:
            load_sqlite_vec(con)
        con.executescript(MIGRATIONS[version].read_text(encoding="utf-8"))
        con.execute("INSERT INTO schema_version(version,applied_at) VALUES (?,?)", (version, "t"))
    con.execute("INSERT INTO users(qq,created_at) VALUES ('owner',?)", (NOW.isoformat(),))
    con.execute(
        "INSERT INTO memory_items(user_id,kind,content,importance,created_at) VALUES (1,'fact','旧记忆',0.6,?)",
        (NOW.isoformat(),),
    )
    if conflicting_index:
        con.execute("CREATE INDEX memory_items_user_scope_status ON memory_items(user_id)")
    con.commit()
    return con


def test_migration_v9_to_v10_preserves_rows_and_backs_up(tmp_path):
    path = tmp_path / "upgrade.db"
    con = _v9_database(path)
    try:
        assert migrate(con) == LATEST_VERSION == 11
        row = con.execute("SELECT * FROM memory_items").fetchone()
        assert row["content"] == "旧记忆" and row["scope"] == "user" and row["status"] == "active"
        assert row["updated_at"] == row["created_at"]
        assert migrate(con) == LATEST_VERSION
    finally:
        con.close()
    backups = list(tmp_path.glob("upgrade.db.*.bak"))
    assert len(backups) == 1
    with sqlite3.connect(backups[0]) as backup:
        assert backup.execute("SELECT max(version) FROM schema_version").fetchone()[0] == 9
        assert "scope" not in {row[1] for row in backup.execute("PRAGMA table_info(memory_items)")}


def test_migration_v10_failure_rolls_back(tmp_path):
    path = tmp_path / "rollback.db"
    con = _v9_database(path, conflicting_index=True)
    try:
        with pytest.raises(sqlite3.OperationalError, match="already exists"):
            migrate(con)
        assert con.execute("SELECT max(version) FROM schema_version").fetchone()[0] == 9
        assert "scope" not in {row[1] for row in con.execute("PRAGMA table_info(memory_items)")}
        assert con.execute("SELECT content FROM memory_items").fetchone()[0] == "旧记忆"
        assert len(list(tmp_path.glob("rollback.db.*.bak"))) == 1
    finally:
        con.close()
