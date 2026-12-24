from contextlib import closing
from datetime import datetime, timedelta, timezone
import sqlite3

import pytest

from src.core.memory_manager import MemoryManager, MemorySource
from src.core.provenance import MemoryProvenanceResolver
from src.core.metrics import utc_text
from src.storage.db import LATEST_VERSION, MIGRATIONS, connect, load_sqlite_vec, migrate


NOW = datetime(2026, 12, 20, 12, 0, tzinfo=timezone.utc)


@pytest.fixture
def database(tmp_path):
    path = tmp_path / "provenance.db"
    with closing(connect(path)) as con:
        assert migrate(con) == LATEST_VERSION == 14
    return path


def user(con, qq="owner"):
    con.execute(
        "INSERT INTO users(qq,created_at) VALUES (?,?) ON CONFLICT(qq) DO NOTHING",
        (qq, NOW.isoformat()),
    )
    return int(con.execute("SELECT id FROM users WHERE qq=?", (qq,)).fetchone()[0])


def root(con, kind, *, qq="owner", source_type=None, source_id=None):
    uid = user(con, qq)
    if kind == "message":
        cursor = con.execute(
            "INSERT INTO messages(user_id,role,content,ts) VALUES (?,'user','虚构消息',?)",
            (uid, NOW.isoformat()),
        )
    elif kind == "media":
        cursor = con.execute(
            "INSERT INTO media(user_id,path,created_at) VALUES (?,'fake.png',?)",
            (uid, NOW.isoformat()),
        )
    elif kind == "news":
        cursor = con.execute("INSERT INTO news_items(title) VALUES ('虚构新闻')")
    elif kind == "knowledge":
        cursor = con.execute(
            "INSERT INTO knowledge_notes(user_id,raw,created_at,source_type,source_id) "
            "VALUES (?,'虚构笔记',?,?,?)",
            (uid, NOW.isoformat(), source_type, source_id),
        )
    elif kind == "tool_call":
        cursor = con.execute(
            "INSERT INTO tool_calls(user_id,tool,status,ts) VALUES (?,'fake','success',?)",
            (uid, NOW.isoformat()),
        )
    elif kind == "memo":
        cursor = con.execute(
            "INSERT INTO memos(user_id,content,created_at) VALUES (?,'虚构备忘',?)",
            (uid, NOW.isoformat()),
        )
    elif kind == "reminder":
        cursor = con.execute(
            "INSERT INTO reminders(user_id,content,due_at,idem_key,created_at,updated_at) "
            "VALUES (?,'虚构提醒',?,'fake',?,?)",
            (uid, NOW.isoformat(), NOW.isoformat(), NOW.isoformat()),
        )
    else:
        raise AssertionError(kind)
    return int(cursor.lastrowid)


def event(con, content="记录中包含逐字引文", *, qq="owner", source_type="message", source_id=None):
    uid = user(con, qq)
    cursor = con.execute(
        "INSERT INTO daily_events(user_id,date,type,content,source_type,source_id,ts,dedupe_key) "
        "VALUES (?,?,?,?,?,?,?,?)",
        (
            uid, "2026-12-20", "memory", content, source_type, source_id,
            NOW.isoformat(), f"{qq}:{content}:{source_type}:{source_id}",
        ),
    )
    return int(cursor.lastrowid)


def linked_memory(con, event_ids, *, topic="主题", content="一条虚构记忆"):
    sources = [MemorySource(item, "逐字引文") for item in event_ids]
    return MemoryManager(con).add(
        "owner", "fact", content, topic=topic, sources=sources, now=NOW,
    ).memory


def legacy_memory(con, source_type=None, source_id=None, *, qq="owner", scope="user", status="active"):
    uid = user(con, qq)
    cursor = con.execute(
        "INSERT INTO memory_items(user_id,kind,content,importance,source_type,source_id,created_at," 
        "scope,status,updated_at) VALUES (?,'fact','旧记忆',0.5,?,?,?,?,?,?)",
        (uid, source_type, source_id, NOW.isoformat(), scope, status, NOW.isoformat()),
    )
    return int(cursor.lastrowid)


def make_v10(path):
    con = connect(path)
    for version in range(1, 11):
        if version == 9:
            load_sqlite_vec(con)
        con.executescript(MIGRATIONS[version].read_text(encoding="utf-8"))
        con.execute(
            "INSERT INTO schema_version(version,applied_at) VALUES (?,?)",
            (version, NOW.isoformat()),
        )
    con.commit()
    return con


def test_migration_v1_to_v12_is_repeatable_and_creates_table(tmp_path):
    path = tmp_path / "new.db"
    with closing(connect(path)) as con:
        assert migrate(con) == LATEST_VERSION == 14
        assert migrate(con) == LATEST_VERSION == 14
        assert con.execute(
            "SELECT name FROM sqlite_master WHERE type='table' AND name='memory_sources'"
        ).fetchone() is not None
        assert con.execute(
            "SELECT name FROM sqlite_master WHERE type='index' AND name='memory_sources_event'"
        ).fetchone() is not None


def test_migration_v10_to_v11_preserves_old_memory_without_backfill(tmp_path):
    path = tmp_path / "upgrade.db"
    con = make_v10(path)
    try:
        uid = user(con)
        con.execute(
            "INSERT INTO memory_items(user_id,kind,content,created_at,scope,status,updated_at) "
            "VALUES (?,'fact','旧数据',?,'user','active',?)",
            (uid, NOW.isoformat(), NOW.isoformat()),
        )
        con.commit()
        assert migrate(con) == LATEST_VERSION == 14
        assert con.execute("SELECT content FROM memory_items").fetchone()[0] == "旧数据"
        assert con.execute("SELECT count(*) FROM memory_sources").fetchone()[0] == 0
    finally:
        con.close()
    backups = list(tmp_path.glob("upgrade.db.*.bak"))
    assert len(backups) == 1
    with sqlite3.connect(backups[0]) as backup:
        assert backup.execute("SELECT max(version) FROM schema_version").fetchone()[0] == 10
        assert backup.execute(
            "SELECT name FROM sqlite_master WHERE name='memory_sources'"
        ).fetchone() is None


@pytest.mark.parametrize("bad", [
    [object()],
    [MemorySource(True, "逐字引文")],
    [MemorySource(0, "逐字引文")],
    [MemorySource(1, " ")],
])
def test_memory_source_shape_validation_precedes_writes(database, bad):
    with closing(connect(database)) as con:
        before = list(con.iterdump())
        with pytest.raises(ValueError):
            MemoryManager(con).add("new-user", "fact", "内容", sources=bad, now=NOW)
        assert list(con.iterdump()) == before


def test_memory_source_event_quote_and_duplicate_validation(database):
    with closing(connect(database)) as con, con:
        first = event(con)
        other = event(con, qq="other")
        manager = MemoryManager(con)
        invalid = [
            [MemorySource(first, "逐字引文"), MemorySource(first, "另一段")],
            [MemorySource(9999, "逐字引文")],
            [MemorySource(other, "逐字引文")],
            [MemorySource(first, "不在事件中的引文")],
        ]
        for sources in invalid:
            with pytest.raises(ValueError):
                manager.add("owner", "fact", "内容", sources=sources, now=NOW)
        assert con.execute("SELECT count(*) FROM memory_items").fetchone()[0] == 0


@pytest.mark.parametrize("source_type,source_id", [
    ("daily_event", None), (None, 1), ("daily_event", 999), ("message", 1),
])
def test_sources_require_exact_canonical_legacy_link(database, source_type, source_id):
    with closing(connect(database)) as con, con:
        event_id = event(con)
        with pytest.raises(ValueError):
            MemoryManager(con).add(
                "owner", "fact", "内容", source_type=source_type, source_id=source_id,
                sources=[MemorySource(event_id, "逐字引文")], now=NOW,
            )
        assert con.execute("SELECT count(*) FROM memory_items").fetchone()[0] == 0


def test_created_superseded_and_unchanged_sources(database):
    with closing(connect(database)) as con, con:
        first_event = event(con, "第一条含逐字引文")
        second_event = event(con, "第二条含逐字引文")
        manager = MemoryManager(con)
        first = manager.add(
            "owner", "fact", "旧内容", topic="主题",
            sources=[MemorySource(first_event, "逐字引文")], now=NOW,
        )
        unchanged = manager.add(
            "owner", "fact", "旧内容", topic="主题",
            sources=[MemorySource(second_event, "逐字引文")], now=NOW + timedelta(minutes=1),
        )
        duplicate = manager.add(
            "owner", "fact", "旧内容", topic="主题",
            sources=[MemorySource(second_event, "第二条")], now=NOW + timedelta(minutes=2),
        )
        newer = manager.add(
            "owner", "fact", "新内容", topic="主题",
            sources=[MemorySource(second_event, "逐字引文")], now=NOW + timedelta(minutes=3),
        )
        assert unchanged.action == duplicate.action == "unchanged"
        assert newer.action == "superseded" and newer.superseded_id == first.memory.id
        old_sources = con.execute(
            "SELECT event_id,quote,created_at FROM memory_sources WHERE memory_id=? ORDER BY id",
            (first.memory.id,),
        ).fetchall()
        new_sources = con.execute(
            "SELECT event_id,quote,created_at FROM memory_sources WHERE memory_id=?", (newer.memory.id,),
        ).fetchall()
        assert [(row[0], row[1]) for row in old_sources] == [
            (first_event, "逐字引文"), (second_event, "逐字引文"),
        ]
        assert [(row[0], row[1]) for row in new_sources] == [(second_event, "逐字引文")]
        assert old_sources[0][2] == utc_text(NOW)
        assert new_sources[0][2] == utc_text(NOW + timedelta(minutes=3))
        assert (newer.memory.source_type, newer.memory.source_id) == ("daily_event", second_event)


def test_update_preserves_sources_and_delete_removes_them(database):
    with closing(connect(database)) as con, con:
        event_id = event(con)
        manager = MemoryManager(con)
        memory = linked_memory(con, [event_id])
        before = [dict(row) for row in con.execute("SELECT * FROM memory_sources")]
        manager.update("owner", memory.id, content="更新后的内容", now=NOW + timedelta(hours=1))
        assert [dict(row) for row in con.execute("SELECT * FROM memory_sources")] == before
        assert manager.delete("owner", memory.id, now=NOW + timedelta(hours=2))
        assert con.execute("SELECT count(*) FROM memory_sources").fetchone()[0] == 0


def test_source_insert_failure_rolls_back_supersede_and_new_memory(database):
    with closing(connect(database)) as con:
        with con:
            first_event = event(con, "第一条含逐字引文")
            blocked_event = event(con, "第二条含阻断引文")
            old = MemoryManager(con).add(
                "owner", "fact", "旧内容", topic="主题",
                sources=[MemorySource(first_event, "逐字引文")], now=NOW,
            ).memory
            con.execute(
                "CREATE TRIGGER block_memory_source BEFORE INSERT ON memory_sources "
                "WHEN NEW.quote='阻断引文' BEGIN SELECT RAISE(ABORT,'blocked'); END"
            )
        with pytest.raises(sqlite3.IntegrityError, match="blocked"):
            with con:
                MemoryManager(con).add(
                    "owner", "fact", "新内容", topic="主题",
                    sources=[MemorySource(blocked_event, "阻断引文")],
                    now=NOW + timedelta(hours=1),
                )
        assert con.execute("SELECT count(*) FROM memory_items").fetchone()[0] == 1
        row = con.execute("SELECT id,status,superseded_by FROM memory_items").fetchone()
        assert (row[0], row[1], row[2]) == (old.id, "active", None)
        assert con.execute("SELECT count(*) FROM memory_sources").fetchone()[0] == 1


@pytest.mark.parametrize("kind", ["message", "media", "news", "tool_call", "memo", "reminder"])
def test_resolver_follows_daily_event_to_supported_roots(database, kind):
    with closing(connect(database)) as con, con:
        root_id = root(con, kind)
        event_id = event(con, source_type=kind, source_id=root_id)
        memory = linked_memory(con, [event_id])
    result = MemoryProvenanceResolver(database).resolve("owner", memory.id)
    assert result.status == "resolved"
    source = result.sources[0]
    assert source.origin == "memory_source" and source.quote == "逐字引文"
    assert (source.root_type, source.root_id) == (kind, root_id)
    assert [(node.kind, node.found) for node in source.hops] == [("daily_event", True), (kind, True)]


def test_resolver_follows_knowledge_to_news_and_allows_terminal_knowledge(database):
    with closing(connect(database)) as con, con:
        news_id = root(con, "news")
        note_id = root(con, "knowledge", source_type="news", source_id=news_id)
        event_id = event(con, source_type="knowledge", source_id=note_id)
        nested = linked_memory(con, [event_id], topic="嵌套")
        terminal_note = root(con, "knowledge")
        terminal_event = event(con, "另一条含逐字引文", source_type="knowledge", source_id=terminal_note)
        terminal = linked_memory(con, [terminal_event], topic="终点")
    resolver = MemoryProvenanceResolver(database)
    nested_result = resolver.resolve("owner", nested.id).sources[0]
    terminal_result = resolver.resolve("owner", terminal.id).sources[0]
    assert [(node.kind, node.found) for node in nested_result.hops] == [
        ("daily_event", True), ("knowledge", True), ("news", True),
    ]
    assert (nested_result.root_type, nested_result.root_id) == ("news", news_id)
    assert (terminal_result.root_type, terminal_result.root_id) == ("knowledge", terminal_note)


def test_resolver_legacy_direct_and_daily_event_fallback(database):
    with closing(connect(database)) as con, con:
        message_id = root(con, "message")
        direct = legacy_memory(con, "message", message_id)
        event_id = event(con, source_type="message", source_id=message_id)
        via_event = legacy_memory(con, "daily_event", event_id)
    resolver = MemoryProvenanceResolver(database)
    direct_result = resolver.resolve("owner", direct)
    event_result = resolver.resolve("owner", via_event)
    assert direct_result.sources[0].origin == "legacy_link"
    assert [(node.kind, node.found) for node in direct_result.sources[0].hops] == [("message", True)]
    assert [(node.kind, node.found) for node in event_result.sources[0].hops] == [
        ("daily_event", True), ("message", True),
    ]


def test_resolver_statuses_and_cross_user_isolation(database):
    with closing(connect(database)) as con, con:
        message_id = root(con, "message")
        good_event = event(con, "第一条含逐字引文", source_type="message", source_id=message_id)
        missing_root_event = event(con, "第二条含逐字引文", source_type="media", source_id=9999)
        invalid_event = event(con, "第三条含逐字引文", source_type="unknown", source_id=1)
        partial = linked_memory(con, [good_event, missing_root_event], topic="部分")
        broken = linked_memory(con, [invalid_event], topic="损坏")
        unlinked = legacy_memory(con)
        missing_event = legacy_memory(con, "daily_event", 9999)
        invalid_legacy = legacy_memory(con, "unknown", 1)
        other_event = event(con, "他人记录含逐字引文", qq="other", source_type="message", source_id=message_id)
        cross = legacy_memory(con)
        con.execute(
            "INSERT INTO memory_sources(memory_id,event_id,quote,created_at) VALUES (?,?,?,?)",
            (cross, other_event, "逐字引文", NOW.isoformat()),
        )
        other_message = root(con, "message", qq="other")
        cross_root_event = event(
            con, "归属隔离含逐字引文", source_type="message", source_id=other_message,
        )
        cross_root = linked_memory(con, [cross_root_event], topic="跨用户来源")
        other_memory = legacy_memory(con, qq="other")
    resolver = MemoryProvenanceResolver(database)
    assert resolver.resolve("owner", partial.id).status == "partial"
    assert resolver.resolve("owner", broken.id).status == "broken"
    assert resolver.resolve("owner", unlinked).status == "unlinked"
    assert resolver.resolve("owner", missing_event).sources[0].status == "missing_event"
    assert resolver.resolve("owner", invalid_legacy).sources[0].status == "invalid_source"
    cross_result = resolver.resolve("owner", cross)
    assert cross_result.status == "broken" and cross_result.sources[0].status == "missing_event"
    assert not cross_result.sources[0].hops[0].found
    cross_root_result = resolver.resolve("owner", cross_root.id)
    assert cross_root_result.status == "broken"
    assert cross_root_result.sources[0].status == "missing_source"
    assert not cross_root_result.sources[0].hops[-1].found
    assert resolver.resolve("owner", other_memory).status == "not_found"
    assert resolver.resolve("other", partial.id).status == "not_found"


def test_resolver_missing_and_invalid_knowledge_source(database):
    with closing(connect(database)) as con, con:
        missing_note = root(con, "knowledge", source_type="message", source_id=9999)
        missing_event = event(con, "第一条含逐字引文", source_type="knowledge", source_id=missing_note)
        missing = linked_memory(con, [missing_event], topic="缺失")
        invalid_note = root(con, "knowledge", source_type="tool_call", source_id=1)
        invalid_event = event(con, "第二条含逐字引文", source_type="knowledge", source_id=invalid_note)
        invalid = linked_memory(con, [invalid_event], topic="非法")
    resolver = MemoryProvenanceResolver(database)
    missing_source = resolver.resolve("owner", missing.id).sources[0]
    invalid_source = resolver.resolve("owner", invalid.id).sources[0]
    assert missing_source.status == "missing_source" and not missing_source.hops[-1].found
    assert invalid_source.status == "invalid_source"


def test_resolver_argument_validation(database):
    resolver = MemoryProvenanceResolver(database)
    for user_id, memory_id, scope in [("", 1, "user"), ("owner", True, "user"), ("owner", 0, "user"), ("owner", 1, "")]:
        with pytest.raises(ValueError):
            resolver.resolve(user_id, memory_id, scope=scope)
    with pytest.raises(ValueError):
        resolver.audit("owner", status="unknown")


def test_audit_filters_sorts_isolates_and_is_read_only(database):
    with closing(connect(database)) as con, con:
        message_id = root(con, "message")
        resolved_event = event(con, source_type="message", source_id=message_id)
        resolved = linked_memory(con, [resolved_event], topic="已解析")
        broken_event = event(con, "另一条含逐字引文", source_type="message", source_id=9999)
        broken = linked_memory(con, [broken_event], topic="损坏")
        unlinked = legacy_memory(con)
        con.execute("UPDATE memory_items SET status='superseded' WHERE id=?", (broken.id,))
        legacy_memory(con, qq="other")
    with closing(connect(database)) as raw:
        before = list(raw.iterdump())
    resolver = MemoryProvenanceResolver(database)
    all_rows = resolver.audit("owner")
    active = resolver.audit("owner", status="active")
    other = resolver.audit("other")
    with closing(connect(database)) as raw:
        after = list(raw.iterdump())
    assert all_rows.total == 3
    assert all_rows.resolved_ids == (resolved.id,)
    assert all_rows.broken_ids == (broken.id,)
    assert all_rows.unlinked_ids == (unlinked,)
    assert active.total == 2 and active.broken_ids == ()
    assert other.total == 1 and other.unlinked_ids
    assert before == after
