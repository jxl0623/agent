import asyncio
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from datetime import datetime, timedelta, timezone
import json
import sqlite3

import pytest

from src.core.outbox import OutboxService, reminder_key
from src.core.reminders import ReminderService, ReminderStore
from src.storage.db import LATEST_VERSION, MIGRATIONS, connect, migrate


NOW = datetime(2026, 12, 5, 2, 0, tzinfo=timezone.utc)


def migrated_db(path):
    with connect(path) as con:
        migrate(con)
    return path


def make_v7_db(path):
    with closing(connect(path)) as con:
        for version in range(1, 8):
            con.executescript(MIGRATIONS[version].read_text(encoding="utf-8"))
            con.execute(
                "INSERT INTO schema_version(version, applied_at) VALUES (?, ?)",
                (version, NOW.isoformat()),
            )
            con.commit()
    return path


def table_count(path, table):
    with connect(path) as con:
        return con.execute(f"SELECT count(*) FROM {table}").fetchone()[0]


def test_v7_to_v8_preserves_data_creates_schema_and_backup(tmp_path):
    path = tmp_path / "v7.db"
    make_v7_db(path)
    with connect(path) as con:
        con.execute("INSERT INTO users(qq, created_at) VALUES ('owner', ?)", (NOW.isoformat(),))
        con.execute("INSERT INTO memos(user_id, content, created_at) VALUES (1, 'keep memo', ?)", (NOW.isoformat(),))
        con.commit()

        assert migrate(con) == LATEST_VERSION == 12
        assert migrate(con) == LATEST_VERSION
        assert [row[0] for row in con.execute("SELECT version FROM schema_version ORDER BY version")] == list(range(1, LATEST_VERSION + 1))
        assert con.execute("SELECT content FROM memos").fetchone()[0] == "keep memo"
        columns = {row[1] for row in con.execute("PRAGMA table_info(reminders)")}
        assert columns == {
            "id", "user_id", "content", "due_at", "status", "idem_key",
            "created_at", "updated_at", "sent_at",
        }
        indexes = {
            row[1]: row[2]
            for row in con.execute("PRAGMA index_list(reminders)")
        }
        assert indexes["reminders_user_status_due"] == 0
        assert any(indexes[name] for name in indexes if name.startswith("sqlite_autoindex_reminders"))
        assert tuple(con.execute("SELECT status, sent_at FROM reminders").fetchone() or ()) == ()

    backups = list(tmp_path.glob("v7.db.*.bak"))
    assert len(backups) == 1
    with closing(sqlite3.connect(backups[0])) as backup:
        assert backup.execute("SELECT MAX(version) FROM schema_version").fetchone()[0] == 7
        assert backup.execute("SELECT content FROM memos").fetchone()[0] == "keep memo"
        assert backup.execute("SELECT count(*) FROM sqlite_master WHERE name='reminders'").fetchone()[0] == 0


def test_migration_008_rolls_back_table_when_index_creation_fails(tmp_path):
    path = tmp_path / "rollback.db"
    make_v7_db(path)
    with connect(path) as con:
        con.execute("CREATE INDEX reminders_user_status_due ON users(id)")
        con.commit()
        with pytest.raises(sqlite3.OperationalError):
            migrate(con)
        assert not con.in_transaction
        assert con.execute("SELECT MAX(version) FROM schema_version").fetchone()[0] == 7
        assert con.execute("SELECT count(*) FROM sqlite_master WHERE type='table' AND name='reminders'").fetchone()[0] == 0

    backups = list(tmp_path.glob("rollback.db.*.bak"))
    assert len(backups) == 1
    with closing(sqlite3.connect(backups[0])) as backup:
        assert backup.execute("SELECT MAX(version) FROM schema_version").fetchone()[0] == 7
        assert backup.execute("SELECT count(*) FROM sqlite_master WHERE name='reminders'").fetchone()[0] == 0


def test_reminder_schema_enforces_foreign_key_status_unique_key_and_index(tmp_path):
    path = migrated_db(tmp_path / "schema.db")
    with connect(path) as con:
        con.execute("INSERT INTO users(qq, created_at) VALUES ('owner', 'now')")
        columns = {row[1]: row for row in con.execute("PRAGMA table_info(reminders)")}
        assert columns["status"][4] == "'pending'"
        assert columns["sent_at"][3] == 0
        assert con.execute(
            "SELECT name FROM sqlite_master WHERE type='index' AND name='reminders_user_status_due'"
        ).fetchone() is not None
        con.execute(
            "INSERT INTO reminders(user_id,content,due_at,idem_key,created_at,updated_at) "
            "VALUES (1,'memo','2026-12-06T00:00:00Z','key','now','now')"
        )
        assert con.execute("SELECT status, sent_at FROM reminders").fetchone()[:] == ("pending", None)
        with pytest.raises(sqlite3.IntegrityError):
            con.execute(
                "INSERT INTO reminders(user_id,content,due_at,idem_key,created_at,updated_at) "
                "VALUES (1,'duplicate','2026-12-06T00:00:00Z','key','now','now')"
            )
        with pytest.raises(sqlite3.IntegrityError):
            con.execute(
                "INSERT INTO reminders(user_id,content,due_at,status,idem_key,created_at,updated_at) "
                "VALUES (1,'bad','2026-12-06T00:00:00Z','unknown','other','now','now')"
            )
        with pytest.raises(sqlite3.IntegrityError):
            con.execute(
                "INSERT INTO reminders(user_id,content,due_at,idem_key,created_at,updated_at) "
                "VALUES (99,'bad','2026-12-06T00:00:00Z','fk','now','now')"
            )


def test_create_normalizes_content_and_stores_utc(tmp_path):
    path = migrated_db(tmp_path / "create.db")
    store = ReminderStore(path)
    due_at = datetime(2026, 12, 5, 12, 30, tzinfo=timezone(timedelta(hours=8)))

    reminder_id, created = store.create("owner", "  take a break  ", due_at, NOW)

    row = store.get("owner", reminder_id)
    assert created is True
    assert row["content"] == "take a break"
    assert row["due_at"] == "2026-12-05T04:30:00.000000Z"
    assert row["created_at"] == "2026-12-05T02:00:00.000000Z"
    assert row["updated_at"] == row["created_at"]
    assert row["status"] == "pending"
    assert row["sent_at"] is None


def test_same_user_same_content_and_instant_is_idempotent(tmp_path):
    path = migrated_db(tmp_path / "idem.db")
    store = ReminderStore(path)
    due_utc = NOW + timedelta(hours=2)
    due_shanghai = due_utc.astimezone(timezone(timedelta(hours=8)))

    first = store.create("owner", "  meeting  ", due_utc, NOW)
    second = store.create("owner", "meeting", due_shanghai, NOW + timedelta(minutes=1))

    assert first == (second[0], True)
    assert second[1] is False
    assert table_count(path, "reminders") == 1


def test_different_content_due_time_and_users_are_isolated(tmp_path):
    path = migrated_db(tmp_path / "isolated.db")
    store = ReminderStore(path)
    due = NOW + timedelta(hours=1)

    created = [
        store.create("owner", "one", due, NOW),
        store.create("owner", "two", due, NOW),
        store.create("owner", "one", due + timedelta(minutes=1), NOW),
        store.create("other", "one", due, NOW),
    ]

    assert all(result[1] for result in created)
    assert len({result[0] for result in created}) == 4
    assert table_count(path, "reminders") == 4
    assert store.get("other", created[0][0]) is None


@pytest.mark.parametrize(
    ("content", "due_at"),
    [
        ("", NOW + timedelta(hours=1)),
        ("   ", NOW + timedelta(hours=1)),
        ("x" * 501, NOW + timedelta(hours=1)),
        ("valid", datetime(2026, 12, 6)),
        ("valid", NOW),
        ("valid", NOW - timedelta(seconds=1)),
    ],
)
def test_invalid_content_or_due_time_does_not_write(tmp_path, content, due_at):
    path = migrated_db(tmp_path / "invalid.db")
    with pytest.raises(ValueError):
        ReminderStore(path).create("owner", content, due_at, NOW)
    assert table_count(path, "reminders") == 0
    assert table_count(path, "users") == 0


def test_create_does_not_write_messages_tool_calls_or_daily_events(tmp_path):
    path = migrated_db(tmp_path / "tables.db")
    ReminderStore(path).create("owner", "content", NOW + timedelta(hours=1), NOW)
    for table in ("messages", "tool_calls", "daily_events", "outbox"):
        assert table_count(path, table) == 0


def test_concurrent_identical_reminders_create_one_row(tmp_path):
    path = migrated_db(tmp_path / "concurrent.db")
    due = NOW + timedelta(hours=1)

    def create(_):
        return ReminderStore(path).create("owner", "same", due, NOW)

    with ThreadPoolExecutor(max_workers=8) as pool:
        results = list(pool.map(create, range(16)))

    assert sum(created for _, created in results) == 1
    assert len({reminder_id for reminder_id, _ in results}) == 1
    assert table_count(path, "reminders") == 1


async def no_send(user_id, text):
    raise AssertionError("unexpected send")


def build_reminder_service(path):
    store = ReminderStore(path)
    outbox = OutboxService(path, no_send, clock=lambda: NOW)
    return ReminderService(store, outbox)


def outbox_rows(path):
    with connect(path) as con:
        return [dict(row) for row in con.execute("SELECT * FROM outbox ORDER BY id")]


def test_service_create_enqueues_once_with_normalized_key_and_payload(tmp_path):
    path = migrated_db(tmp_path / "service-create.db")
    service = build_reminder_service(path)
    due = NOW + timedelta(hours=1)

    reminder_id, created = service.create("owner", "  meeting  ", due, NOW)
    duplicate_id, duplicate_created = service.create("owner", "meeting", due, NOW)

    records = outbox_rows(path)
    assert (duplicate_id, duplicate_created) == (reminder_id, False)
    assert created is True
    assert table_count(path, "reminders") == 1
    assert len(records) == 1
    assert records[0]["kind"] == "reminder"
    assert json.loads(records[0]["payload"]) == {"text": "提醒：meeting", "reminder_id": reminder_id}
    assert records[0]["idem_key"] == reminder_key(str(reminder_id), due)
    assert records[0]["due_at"] == "2026-12-05T03:00:00.000000Z"


def test_service_create_isolates_content_due_time_and_users(tmp_path):
    path = migrated_db(tmp_path / "service-isolated.db")
    service = build_reminder_service(path)
    due = NOW + timedelta(hours=1)

    reminders = [
        service.create("owner", "one", due, NOW)[0],
        service.create("owner", "two", due, NOW)[0],
        service.create("owner", "one", due + timedelta(minutes=1), NOW)[0],
        service.create("other", "one", due, NOW)[0],
    ]

    assert len(set(reminders)) == 4
    assert table_count(path, "reminders") == 4
    assert table_count(path, "outbox") == 4


@pytest.mark.parametrize("terminal", ["cancelled", "done"])
def test_recreating_cancelled_or_done_reminder_does_not_enqueue(tmp_path, terminal):
    path = migrated_db(tmp_path / f"service-{terminal}.db")
    service = build_reminder_service(path)
    due = NOW + timedelta(hours=1)
    reminder_id, _ = service.create("owner", "task", due, NOW)

    if terminal == "cancelled":
        assert service.cancel("owner", reminder_id, NOW + timedelta(minutes=1))
    else:
        assert service.complete("owner", reminder_id, NOW + timedelta(minutes=1))
    result = service.create("owner", "task", due, NOW + timedelta(minutes=2))

    assert result == (reminder_id, False)
    assert table_count(path, "outbox") == 1
    assert outbox_rows(path)[0]["status"] == "cancelled"
    assert service.store.get("owner", reminder_id)["status"] == terminal


def test_cancel_pending_cancels_outbox_and_updates_timestamp(tmp_path):
    path = migrated_db(tmp_path / "service-cancel.db")
    service = build_reminder_service(path)
    reminder_id, _ = service.create("owner", "task", NOW + timedelta(hours=1), NOW)
    changed_at = NOW + timedelta(minutes=3)

    assert service.cancel("owner", reminder_id, changed_at)

    reminder = service.store.get("owner", reminder_id)
    assert reminder["status"] == "cancelled"
    assert reminder["updated_at"] == "2026-12-05T02:03:00.000000Z"
    assert outbox_rows(path)[0]["status"] == "cancelled"
    assert asyncio.run(service.outbox.flush(now=NOW + timedelta(hours=1))) == 0
    assert not service.cancel("owner", reminder_id, changed_at + timedelta(minutes=1))
    assert not service.cancel("other", reminder_id, changed_at)
    assert not service.cancel("owner", reminder_id + 999, changed_at)


def test_complete_pending_cancels_outbox_and_updates_timestamp(tmp_path):
    path = migrated_db(tmp_path / "service-complete-pending.db")
    service = build_reminder_service(path)
    reminder_id, _ = service.create("owner", "task", NOW + timedelta(hours=1), NOW)
    changed_at = NOW + timedelta(minutes=4)

    assert service.complete("owner", reminder_id, changed_at)

    reminder = service.store.get("owner", reminder_id)
    assert reminder["status"] == "done"
    assert reminder["updated_at"] == "2026-12-05T02:04:00.000000Z"
    assert outbox_rows(path)[0]["status"] == "cancelled"
    assert asyncio.run(service.outbox.flush(now=NOW + timedelta(hours=1))) == 0
    assert not service.complete("owner", reminder_id, changed_at + timedelta(minutes=1))


def test_complete_sent_reminder(tmp_path):
    async def run():
        sent = []

        async def send(user_id, text):
            sent.append((user_id, text))

        path = migrated_db(tmp_path / "service-complete-sent.db")
        store = ReminderStore(path)
        outbox = OutboxService(path, send, clock=lambda: NOW)
        service = ReminderService(store, outbox)
        due = NOW + timedelta(hours=1)
        reminder_id, _ = service.create("owner", "task", due, NOW)
        assert await outbox.flush(now=due) == 1
        assert store.get("owner", reminder_id)["status"] == "sent"
        assert service.complete("owner", reminder_id, due + timedelta(minutes=1))
        row = store.get("owner", reminder_id)
        assert row["status"] == "done"
        assert row["updated_at"] == "2026-12-05T03:01:00.000000Z"
        assert outbox_rows(path)[0]["status"] == "sent"
        assert sent == [("owner", "提醒：task")]

    import asyncio

    asyncio.run(run())


@pytest.mark.parametrize("operation", ["cancel", "complete"])
def test_sending_outbox_blocks_pending_reminder_transition(tmp_path, operation):
    path = migrated_db(tmp_path / f"service-sending-{operation}.db")
    service = build_reminder_service(path)
    reminder_id, _ = service.create("owner", "task", NOW + timedelta(hours=1), NOW)
    with connect(path) as con:
        con.execute("UPDATE outbox SET status='sending' WHERE kind='reminder'")

    assert not getattr(service, operation)("owner", reminder_id, NOW + timedelta(minutes=1))
    assert service.store.get("owner", reminder_id)["status"] == "pending"
    assert outbox_rows(path)[0]["status"] == "sending"


def test_pending_reminder_can_cancel_failed_outbox(tmp_path):
    path = migrated_db(tmp_path / "service-failed.db")
    service = build_reminder_service(path)
    reminder_id, _ = service.create("owner", "task", NOW + timedelta(hours=1), NOW)
    with connect(path) as con:
        con.execute("UPDATE outbox SET status='failed' WHERE kind='reminder'")

    assert service.cancel("owner", reminder_id, NOW + timedelta(minutes=1))
    assert service.store.get("owner", reminder_id)["status"] == "cancelled"
    assert outbox_rows(path)[0]["status"] == "cancelled"


def test_enqueue_failure_keeps_reminder_and_duplicate_create_retries(tmp_path):
    path = migrated_db(tmp_path / "service-retry.db")
    service = build_reminder_service(path)
    original_enqueue = service.outbox.enqueue

    def fail_enqueue(*args, **kwargs):
        raise RuntimeError("queue unavailable")

    service.outbox.enqueue = fail_enqueue
    due = NOW + timedelta(hours=1)
    with pytest.raises(RuntimeError, match="queue unavailable"):
        service.create("owner", "task", due, NOW)
    assert table_count(path, "reminders") == 1
    assert table_count(path, "outbox") == 0

    service.outbox.enqueue = original_enqueue
    reminder_id, created = service.create("owner", "task", due, NOW)
    assert created is False
    assert service.store.get("owner", reminder_id)["status"] == "pending"
    assert table_count(path, "outbox") == 1
