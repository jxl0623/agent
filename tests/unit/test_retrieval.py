from contextlib import closing
from datetime import datetime, timezone

import pytest

from src.core.conversation import ConversationService
from src.core.memory import MemoryStore
from src.core.retrieval import SearchService
from src.storage.db import connect, migrate

NOW = datetime(2026, 12, 13, 4, 5, tzinfo=timezone.utc)


@pytest.fixture
def db_path(tmp_path):
    path = tmp_path / "retrieval.db"
    with closing(connect(path)) as con:
        migrate(con)
    return path


def add_message(path, user_id, role, content, message_id=None, ts=NOW):
    with closing(connect(path)) as con:
        return MemoryStore(con).add_message(
            user_id,
            role,
            content,
            ts,
            channel_message_id=message_id,
        )


def add_knowledge(path, user_id, raw, summary=None, topic=None, source_type=None, source_id=None):
    with closing(connect(path)) as con:
        with con:
            con.execute(
                "INSERT INTO users(qq,created_at) VALUES (?,?) ON CONFLICT(qq) DO NOTHING",
                (user_id, NOW.isoformat()),
            )
            con.execute(
                "INSERT INTO knowledge_notes(user_id,topic,raw,summary,created_at,source_type,source_id) "
                "SELECT id,?,?,?,?,?,? FROM users WHERE qq=?",
                (topic, raw, summary, NOW.isoformat(), source_type, source_id, user_id),
            )


def counts(path):
    with closing(connect(path)) as con:
        names = [
            row[0]
            for row in con.execute(
                "SELECT name FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%'"
            )
        ]
        return {name: con.execute(f"SELECT count(*) FROM {name}").fetchone()[0] for name in names}


def test_memory_uses_fts_for_three_character_query_and_returns_utc_hit(db_path):
    message_id = add_message(db_path, "owner", "user", "remember durable context", "memory-1")

    hits = SearchService(db_path).search_memory("owner", "durable", 5)

    assert len(hits) == 1
    assert hits[0].source == f"message:{message_id}"
    assert hits[0].role == "user"
    assert hits[0].content == "remember durable context"
    assert hits[0].occurred_at == NOW
    assert hits[0].occurred_at.tzinfo is timezone.utc


def test_memory_uses_literal_like_for_short_query(db_path):
    message_id = add_message(db_path, "owner", "user", "a_b short token", "memory-short")
    add_message(db_path, "owner", "user", "axb short token", "memory-other")

    hits = SearchService(db_path).search_memory("owner", "a_", 5)

    assert [hit.source for hit in hits] == [f"message:{message_id}"]


def test_memory_search_respects_real_clear_boundary(db_path):
    old_id = add_message(db_path, "owner", "user", "old confidential phrase", "old-message")
    conversation = ConversationService(db_path, llm=None, max_turns=0, clock=lambda: NOW)
    conversation.clear("owner")
    new_id = add_message(db_path, "owner", "assistant", "new recent phrase", ts=NOW)
    service = SearchService(db_path)

    assert service.search_memory("owner", "confidential", 5) == []
    hits = service.search_memory("owner", "recent phrase", 5)
    assert [(hit.source, hit.role) for hit in hits] == [(f"message:{new_id}", "assistant")]
    assert old_id < new_id


def test_memory_search_excludes_system_messages(db_path):
    add_message(db_path, "owner", "system", "internal prompt only", "system-message")

    assert SearchService(db_path).search_memory("owner", "internal prompt", 5) == []


def test_memory_results_are_isolated_by_user(db_path):
    owner_id = add_message(db_path, "owner", "user", "private quartz memory", "owner-message")
    add_message(db_path, "other", "user", "private quartz memory", "other-message")

    hits = SearchService(db_path).search_memory("owner", "quartz", 10)

    assert [hit.source for hit in hits] == [f"message:{owner_id}"]


def test_memory_empty_query_empty_result_and_invalid_limit(db_path):
    service = SearchService(db_path)
    assert service.search_memory("owner", "   ", 5) == []
    assert service.search_memory("owner", "nothing", 5) == []
    with pytest.raises(ValueError):
        service.search_memory("owner", "query", -1)
    with pytest.raises(ValueError):
        service.search_memory("owner", "query", True)


def test_memory_content_is_truncated_with_marker(db_path):
    message_id = add_message(db_path, "owner", "assistant", "needle " + "x" * 600)

    hit = SearchService(db_path).search_memory("owner", "needle", 1)[0]

    assert hit.source == f"message:{message_id}"
    assert len(hit.content) == 500
    assert hit.content.endswith("…[已截断]")


def test_knowledge_fts_returns_provenance_and_utc_time(db_path):
    with closing(connect(db_path)) as con:
        with con:
            con.execute("INSERT INTO users(qq,created_at) VALUES ('owner',?)", (NOW.isoformat(),))
            user_id = con.execute("SELECT id FROM users WHERE qq='owner'").fetchone()[0]
            cursor = con.execute(
                "INSERT INTO knowledge_notes(user_id,topic,raw,summary,created_at,source_type,source_id) "
                "VALUES (?,?,?,?,?,?,?)",
                (user_id, "agents", "snapshot payload", "durable agent notes", NOW.isoformat(), "message", 42),
            )
            note_id = cursor.lastrowid

    hits = SearchService(db_path).search_knowledge("owner", "durable agent", 5)

    assert len(hits) == 1
    assert hits[0].source == f"knowledge:{note_id}"
    assert hits[0].topic == "agents"
    assert hits[0].content == "durable agent notes"
    assert hits[0].created_at == NOW
    assert hits[0].created_at.utcoffset().total_seconds() == 0
    assert (hits[0].source_type, hits[0].source_id) == ("message", 42)


def test_knowledge_short_query_uses_literal_like_and_isolates_user(db_path):
    add_knowledge(db_path, "owner", "raw", summary="contains 50%_done\u005c marker")
    add_knowledge(db_path, "owner", "raw", summary="contains 50XXdone marker")
    add_knowledge(db_path, "other", "raw", summary="contains 50%_done\u005c marker")

    hits = SearchService(db_path).search_knowledge("owner", "%_", 10)

    assert len(hits) == 1
    assert hits[0].content == "contains 50%_done\\ marker"


def test_knowledge_short_backslash_is_escaped(db_path):
    add_knowledge(db_path, "owner", "raw", summary="path a\\b file")
    add_knowledge(db_path, "owner", "raw", summary="path ab file")

    hits = SearchService(db_path).search_knowledge("owner", "a\\", 5)

    assert [hit.content for hit in hits] == ["path a\\b file"]


def test_knowledge_summary_falls_back_to_truncated_raw(db_path):
    raw = '{"snapshot":"needle ' + "x" * 700 + '"}'
    add_knowledge(db_path, "owner", raw, summary=None)

    hit = SearchService(db_path).search_knowledge("owner", "needle", 1)[0]

    assert len(hit.content) == 500
    assert hit.content.startswith('{"snapshot":"needle ')
    assert hit.content.endswith("…[已截断]")
    assert len(hit.content) < len(raw)


def test_knowledge_empty_results_and_empty_query(db_path):
    service = SearchService(db_path)
    assert service.search_knowledge("owner", "  ", 5) == []
    assert service.search_knowledge("owner", "absent", 5) == []
    with pytest.raises(ValueError):
        service.search_knowledge("owner", "query", -1)


def test_search_methods_do_not_write_any_table(db_path):
    add_message(db_path, "owner", "user", "retrieval baseline topic", "baseline-message")
    add_knowledge(db_path, "owner", "baseline topic raw", summary="baseline topic summary")
    before = counts(db_path)

    service = SearchService(db_path)
    service.search_memory("owner", "baseline", 5)
    service.search_knowledge("owner", "baseline", 5)

    assert counts(db_path) == before
