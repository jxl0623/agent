from datetime import datetime, timedelta, timezone

import pytest

from src.core.memos import MemoStore
from src.storage.db import connect, migrate


NOW = datetime(2026, 12, 5, 2, 0, tzinfo=timezone.utc)


def make_db(path):
    with connect(path) as con:
        migrate(con)
    return path


def count(path, table):
    with connect(path) as con:
        return con.execute(f"SELECT count(*) FROM {table}").fetchone()[0]


def test_add_writes_only_memo_and_leaves_legacy_fields_default(tmp_path):
    path = make_db(tmp_path / "memos.db")

    memo_id = MemoStore(path).add("owner", "  call the dentist  ", NOW)

    with connect(path) as con:
        memo = con.execute(
            "SELECT u.qq, m.content, m.due_at, m.status, m.created_at "
            "FROM memos m JOIN users u ON u.id=m.user_id WHERE m.id=?",
            (memo_id,),
        ).fetchone()
        assert tuple(memo) == (
            "owner", "call the dentist", None, "pending",
            "2026-12-05T02:00:00.000000Z",
        )
        for table in ("reminders", "tool_calls", "daily_events", "messages", "outbox"):
            assert con.execute(f"SELECT count(*) FROM {table}").fetchone()[0] == 0


def test_add_allows_duplicate_content_and_isolates_users(tmp_path):
    path = make_db(tmp_path / "users.db")
    store = MemoStore(path)

    first = store.add("owner", "same memo", NOW)
    second = store.add("owner", "same memo", NOW + timedelta(minutes=1))
    third = store.add("other", "same memo", NOW)

    assert len({first, second, third}) == 3
    assert count(path, "memos") == 3
    assert count(path, "users") == 2


@pytest.mark.parametrize("content", ["", "   ", "x" * 501])
def test_invalid_content_is_rejected_without_writes(tmp_path, content):
    path = make_db(tmp_path / "invalid.db")

    with pytest.raises(ValueError):
        MemoStore(path).add("owner", content, NOW)

    assert count(path, "memos") == 0
    assert count(path, "users") == 0


def test_add_stores_aware_timestamp_in_utc(tmp_path):
    path = make_db(tmp_path / "utc.db")
    local = datetime(2026, 12, 5, 10, 0, tzinfo=timezone(timedelta(hours=8)))

    memo_id = MemoStore(path).add("owner", "memo", local)

    with connect(path) as con:
        assert con.execute("SELECT created_at FROM memos WHERE id=?", (memo_id,)).fetchone()[0] == (
            "2026-12-05T02:00:00.000000Z"
        )
