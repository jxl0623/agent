from datetime import datetime, timedelta, timezone
from itertools import count

import pytest

from src.core.memory import DuplicateMessage, MemoryStore
from src.storage.db import connect, migrate


_message_ids = count(1)


def add_user(store, user_id, content, ts, **kwargs):
    kwargs.setdefault("channel_message_id", f"test-{next(_message_ids)}")
    return store.add_message(user_id, "user", content, ts, **kwargs)


@pytest.fixture
def store(tmp_path):
    con = connect(tmp_path / "memory.db")
    migrate(con)
    yield MemoryStore(con)
    con.close()


def test_add_recent_is_ordered_limited_and_isolated(store):
    base = datetime(2026, 1, 1, tzinfo=timezone.utc)
    first = add_user(store, "111", "first", base, meta={"kind": "text"})
    add_user(store, "222", "other user", base)
    store.add_message("111", "assistant", "second", base + timedelta(seconds=1))
    add_user(store, "111", "third", base + timedelta(seconds=1))

    assert first > 0
    assert [m.content for m in store.recent("111", 2)] == ["second", "third"]
    assert store.recent("111", 3)[0].meta == {"kind": "text"}
    assert [m.content for m in store.recent("222", 10)] == ["other user"]
    assert store.recent("unknown", 10) == []
    assert store.recent("111", 0) == []


def test_messages_survive_reopen(tmp_path):
    path = tmp_path / "memory.db"
    con = connect(path)
    migrate(con)
    memory = MemoryStore(con)
    add_user(memory, "123", "持久化消息", datetime(2026, 1, 1, tzinfo=timezone.utc))
    con.close()
    reopened = connect(path)
    try:
        assert MemoryStore(reopened).recent("123", 1)[0].content == "持久化消息"
    finally:
        reopened.close()


def test_search_chinese_short_and_long_and_user_isolation(store):
    now = datetime(2026, 1, 1, tzinfo=timezone.utc)
    add_user(store, "111", "长期记忆系统很重要", now)
    add_user(store, "111", "聊天机器人", now)
    add_user(store, "222", "长期记忆系统是私有的", now)
    assert [m.content for m in store.search("111", "记忆系统", 5)] == ["长期记忆系统很重要"]
    assert [m.content for m in store.search("111", "记忆", 5)] == ["长期记忆系统很重要"]
    assert store.search("111", "不存在", 5) == []
    assert store.search("111", "", 5) == []
    assert store.search("111", "记忆", 0) == []


@pytest.mark.parametrize("query,content", [("%", "百分号%"), ("_", "下划线_"), ("\\", "反斜杠\\"), ('abc"def', '文本 abc"def 内容')])
def test_search_treats_special_characters_as_literals(store, query, content):
    now = datetime(2026, 1, 1, tzinfo=timezone.utc)
    add_user(store, "111", content, now)
    add_user(store, "111", "无特殊字符的其他内容", now)
    assert [m.content for m in store.search("111", query, 10)] == [content]


def test_timestamp_is_utc_and_validated(store):
    local = datetime(2026, 1, 1, 8, tzinfo=timezone(timedelta(hours=8)))
    add_user(store, "111", "hello", local)
    assert store.recent("111", 1)[0].ts == datetime(2026, 1, 1, tzinfo=timezone.utc)
    with pytest.raises(ValueError, match="timezone"):
        add_user(store, "111", "hello", datetime(2026, 1, 1))
    with pytest.raises(ValueError, match="limit"):
        store.recent("111", -1)
    with pytest.raises(ValueError, match="limit"):
        store.search("111", "hello", -1)


def test_add_is_atomic_when_message_is_invalid(store):
    with pytest.raises(ValueError):
        store.add_message(
            "new-user", "invalid", "hello", datetime.now(timezone.utc),
            channel_message_id="invalid-role",
        )
    assert store.con.execute("SELECT count(*) FROM users WHERE qq = ?", ("new-user",)).fetchone()[0] == 0


def test_failed_insert_rolls_back_new_user(store):
    import sqlite3

    with pytest.raises(sqlite3.IntegrityError):
        add_user(store, "new-user", None, datetime.now(timezone.utc))
    assert store.con.execute("SELECT count(*) FROM users WHERE qq = ?", ("new-user",)).fetchone()[0] == 0


def test_search_limit_and_chronological_tiebreak(store):
    now = datetime(2026, 1, 1, tzinfo=timezone.utc)
    add_user(store, "111", "记忆系统甲", now)
    add_user(store, "111", "记忆系统乙", now + timedelta(seconds=1))
    assert [m.content for m in store.search("111", "记忆系统", 1)] == ["记忆系统乙"]


def test_user_message_requires_channel_id(store):
    with pytest.raises(ValueError, match="channel_message_id"):
        store.add_message("111", "user", "hello", datetime.now(timezone.utc))


def test_duplicate_channel_id_is_rejected(store):
    now = datetime(2026, 1, 1, tzinfo=timezone.utc)
    message_id = add_user(store, "111", "hello", now, channel_message_id="dup-1")
    assert store.find_message("qq", "dup-1").id == message_id
    with pytest.raises(DuplicateMessage):
        add_user(store, "111", "again", now, channel_message_id="dup-1")
    assert store.con.execute("SELECT count(*) FROM messages").fetchone()[0] == 1


def test_add_turn_is_atomic_and_idempotent(store):
    now = datetime(2026, 1, 1, tzinfo=timezone.utc)
    user_id, assistant_id = store.add_turn(
        "111", "hello", "hi", now, channel_message_id="turn-1",
    )
    rows = store.con.execute("SELECT id, role, channel_message_id FROM messages ORDER BY id").fetchall()
    assert [tuple(row) for row in rows] == [
        (user_id, "user", "turn-1"),
        (assistant_id, "assistant", None),
    ]
    with pytest.raises(DuplicateMessage):
        store.add_turn("111", "hello", "again", now, channel_message_id="turn-1")
    assert store.con.execute("SELECT count(*) FROM messages").fetchone()[0] == 2


def test_multiple_null_channel_ids_are_allowed(store):
    now = datetime(2026, 1, 1, tzinfo=timezone.utc)
    store.add_message("111", "assistant", "a", now)
    store.add_message("111", "assistant", "b", now)
    assert store.con.execute("SELECT count(*) FROM messages").fetchone()[0] == 2
    assert store.find_message("qq", None) is None
