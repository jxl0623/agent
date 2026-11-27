from contextlib import closing
from datetime import date, datetime, timedelta, timezone
import sqlite3

import pytest

from src.core.memory import DuplicateMessage, MemoryStore
from src.storage.db import LATEST_VERSION, MIGRATIONS, connect, migrate


NOW = datetime(2026, 11, 27, 16, 5, tzinfo=timezone.utc)


@pytest.fixture
def memory(tmp_path):
    with closing(connect(tmp_path / 'events.db')) as con:
        migrate(con)
        yield MemoryStore(con)


def events(memory, user='owner', day=date(2026, 11, 28)):
    from src.core.events import EventStore
    return EventStore(memory.con).for_date(user, day)


def test_event_utc_timestamp_shanghai_date_and_first_payload_wins(memory):
    first = memory.record_event('owner', 'message', 'first', NOW, 'message', 10)
    again = memory.record_event('owner', 'message', 'changed', NOW + timedelta(days=1), 'message', 10)
    assert again == first
    rows = events(memory)
    assert len(rows) == 1
    assert rows[0]['ts'] == '2026-11-27T16:05:00.000000Z'
    assert rows[0]['date'] == '2026-11-28'
    assert rows[0]['content'] == 'first'
    assert rows[0]['dedupe_key'] == 'message:10:message'
    assert rows[0]['importance'] == 0.5
    assert events(memory, day=date(2026, 11, 27)) == []


def test_event_restart_and_user_isolation(memory):
    first = memory.record_event('owner', 'memo', 'one', NOW, 'memo', 1)
    memory.record_event('other', 'memo', 'two', NOW, 'memo', 1)
    path = memory.con.execute('PRAGMA database_list').fetchone()[2]
    with closing(connect(path)) as reopened:
        assert MemoryStore(reopened).record_event('owner', 'memo', 'retry', NOW, 'memo', 1) == first
    assert [row['content'] for row in events(memory)] == ['one']
    assert [row['content'] for row in events(memory, 'other')] == ['two']
    assert events(memory, 'unknown') == []


@pytest.mark.parametrize('kind,source', [('message', 'message'), ('knowledge', 'message'),
                                       ('news', 'news'), ('memo', 'memo'), ('media', 'media')])
def test_supported_event_categories_preserve_provenance(memory, kind, source):
    event_id = memory.record_event('owner', kind, 'source material', NOW, source, 12, importance=0.8)
    row = events(memory)[0]
    assert (row['id'], row['type'], row['source_type'], row['source_id'], row['importance']) == (
        event_id, kind, source, 12, 0.8)


def test_missing_source_id_requires_explicit_dedupe_key(memory):
    with pytest.raises(ValueError, match='dedupe_key'):
        memory.record_event('owner', 'memo', 'one', NOW, 'memo', None)
    assert memory.con.execute('SELECT count(*) FROM users').fetchone()[0] == 0
    first = memory.record_event('owner', 'memo', 'one', NOW, 'memo', None, dedupe_key='manual:1')
    assert memory.record_event('owner', 'memo', 'two', NOW, 'memo', None, dedupe_key='manual:1') == first


@pytest.mark.parametrize('timestamp', [datetime(2026, 11, 28), NOW.astimezone(timezone(timedelta(hours=8)))])
def test_record_event_requires_utc_aware_timestamp(memory, timestamp):
    with pytest.raises(ValueError, match='UTC'):
        memory.record_event('owner', 'message', 'one', timestamp, 'message', 1)
    assert memory.con.execute('SELECT count(*) FROM daily_events').fetchone()[0] == 0


def test_event_insertion_failure_rolls_back_new_user(memory):
    memory.con.execute("CREATE TRIGGER reject_event BEFORE INSERT ON daily_events BEGIN SELECT RAISE(ABORT, 'reject'); END")
    with pytest.raises(sqlite3.IntegrityError, match='reject'):
        memory.record_event('owner', 'message', 'one', NOW, 'message', 1)
    assert memory.con.execute('SELECT count(*) FROM users').fetchone()[0] == 0


def test_successful_turn_records_only_real_user_input_and_deduplicates(memory):
    user_id, assistant_id = memory.add_turn('owner', '验收输入', '助手回复', NOW, channel_message_id='event-turn')
    rows = events(memory)
    assert len(rows) == 1
    assert rows[0]['content'] == '验收输入'
    assert rows[0]['source_id'] == user_id
    assert rows[0]['source_id'] != assistant_id
    with pytest.raises(DuplicateMessage):
        memory.add_turn('owner', '验收输入', '助手回复', NOW, channel_message_id='event-turn')
    assert len(events(memory)) == 1


def test_failed_turn_rolls_back_messages_events_and_metrics(memory):
    with pytest.raises(sqlite3.IntegrityError):
        memory.add_turn('owner', '验收输入', None, NOW, channel_message_id='failed-turn')
    for table in ('users', 'messages', 'daily_events', 'daily_metrics'):
        assert memory.con.execute(f'SELECT count(*) FROM {table}').fetchone()[0] == 0


def test_event_failure_rolls_back_message_and_metrics(memory):
    memory.con.execute("CREATE TRIGGER reject_event BEFORE INSERT ON daily_events BEGIN SELECT RAISE(ABORT, 'reject'); END")
    with pytest.raises(sqlite3.IntegrityError, match='reject'):
        memory.add_turn('owner', '验收输入', '回复', NOW, channel_message_id='rejected-event')
    for table in ('users', 'messages', 'daily_events', 'daily_metrics'):
        assert memory.con.execute(f'SELECT count(*) FROM {table}').fetchone()[0] == 0


def test_knowledge_note_source_can_be_traced_to_message(memory):
    message_id = memory.add_message('owner', 'user', '原始知识材料', NOW, channel_message_id='knowledge-source')
    with memory.con:
        memory.con.execute(
            'INSERT INTO knowledge_notes(user_id,raw,summary,created_at,source_type,source_id) '
            "SELECT id,?,?,?,'message',? FROM users WHERE qq='owner'",
            ('原始知识材料', '知识摘要', NOW.isoformat(), message_id),
        )
    row = memory.con.execute(
        'SELECT n.source_type,m.content FROM knowledge_notes n '
        'JOIN messages m ON m.id=n.source_id AND m.user_id=n.user_id'
    ).fetchone()
    assert tuple(row) == ('message', '原始知识材料')


@pytest.mark.parametrize('old_version', [1, 2, 3])
def test_event_migration_preserves_legacy_data_and_backup(tmp_path, old_version):
    path = tmp_path / 'legacy.db'
    with closing(connect(path)) as con:
        for version in range(1, old_version + 1):
            con.executescript(MIGRATIONS[version].read_text(encoding='utf-8'))
            con.execute('INSERT INTO schema_version VALUES (?,?)', (version, NOW.isoformat()))
            con.commit()
        con.execute("INSERT INTO users(qq,created_at) VALUES ('owner',?)", (NOW.isoformat(),))
        con.execute("INSERT INTO daily_events(user_id,date,type,content) VALUES (1,'2026-11-28','memo','legacy')")
        con.execute("INSERT INTO knowledge_notes(user_id,raw,created_at) VALUES (1,'legacy knowledge',?)", (NOW.isoformat(),))
        con.commit()
        assert migrate(con) == LATEST_VERSION
        assert migrate(con) == LATEST_VERSION
        row = con.execute('SELECT content,ts,dedupe_key FROM daily_events').fetchone()
        assert tuple(row) == ('legacy', None, None)
        assert tuple(con.execute('SELECT raw,source_type,source_id FROM knowledge_notes').fetchone()) == (
            'legacy knowledge', None, None)
        assert con.execute('PRAGMA foreign_key_check').fetchall() == []
        with con:
            con.execute("INSERT INTO daily_events(user_id,date,type,content,ts,dedupe_key) VALUES (1,'2026-11-28','memo','new',?,'same')", (NOW.isoformat(),))
        with pytest.raises(sqlite3.IntegrityError):
            with con:
                con.execute("INSERT INTO daily_events(user_id,date,type,content,ts,dedupe_key) VALUES (1,'2026-11-28','memo','duplicate',?,'same')", (NOW.isoformat(),))
    backups = list(tmp_path.glob('legacy.db.*.bak'))
    assert len(backups) == 1
    with closing(sqlite3.connect(backups[0])) as backup:
        assert backup.execute('SELECT MAX(version) FROM schema_version').fetchone()[0] == old_version
        assert backup.execute('SELECT content FROM daily_events').fetchone()[0] == 'legacy'
        assert 'ts' not in {row[1] for row in backup.execute('PRAGMA table_info(daily_events)')}


def test_concurrent_event_insert_has_one_winner(tmp_path):
    from concurrent.futures import ThreadPoolExecutor

    path = tmp_path / 'concurrent.db'
    with closing(connect(path)) as con:
        migrate(con)

    def write(index):
        with closing(connect(path)) as con:
            return MemoryStore(con).record_event('owner', 'memo', f'writer {index}', NOW, 'memo', 1)

    with ThreadPoolExecutor(max_workers=6) as pool:
        ids = list(pool.map(write, range(12)))
    assert len(set(ids)) == 1
    with closing(connect(path)) as con:
        assert con.execute('SELECT count(*) FROM daily_events').fetchone()[0] == 1


def test_event_migration_failure_is_atomic_and_backed_up(tmp_path):
    path = tmp_path / 'rollback.db'
    with closing(connect(path)) as con:
        for version in range(1, 4):
            con.executescript(MIGRATIONS[version].read_text(encoding='utf-8'))
            con.execute('INSERT INTO schema_version VALUES (?,?)', (version, NOW.isoformat()))
            con.commit()
        con.execute('CREATE INDEX daily_events_user_dedupe ON daily_events(date)')
        with pytest.raises(sqlite3.OperationalError, match='already exists'):
            migrate(con)
        assert not con.in_transaction
        assert con.execute('SELECT MAX(version) FROM schema_version').fetchone()[0] == 3
        assert 'ts' not in {row[1] for row in con.execute('PRAGMA table_info(daily_events)')}
        assert 'source_type' not in {row[1] for row in con.execute('PRAGMA table_info(knowledge_notes)')}
    assert len(list(tmp_path.glob('rollback.db.*.bak'))) == 1


@pytest.mark.parametrize('key', ['', '   '])
def test_empty_explicit_key_does_not_write(memory, key):
    with pytest.raises(ValueError, match='dedupe_key'):
        memory.record_event('owner', 'memo', 'one', NOW, 'memo', 1, dedupe_key=key)
    assert memory.con.execute('SELECT count(*) FROM users').fetchone()[0] == 0
