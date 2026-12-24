import sqlite3

import pytest

from src.storage.db import LATEST_VERSION, MIGRATIONS, connect, load_sqlite_vec, migrate


TABLES = {
    "schema_version", "users", "messages", "media", "tool_calls", "memory_items",
    "knowledge_notes", "memos", "news_items", "daily_events", "daily_summaries",
    "diaries", "dreams", "agent_state", "agent_projects", "interests", "outbox",
    "job_runs", "daily_metrics", "reminders", "messages_fts", "memory_items_fts",
    "knowledge_notes_fts", "media_fts", "embeddings", "embedding_vectors",
    "memory_sources", "llm_usage",
}


def test_migration_is_repeatable_and_persistent(tmp_path):
    path = tmp_path / "agent.db"
    with connect(path) as con:
        assert migrate(con) == LATEST_VERSION
        assert migrate(con) == LATEST_VERSION
        names = {row[0] for row in con.execute("SELECT name FROM sqlite_master WHERE type='table'")}
        assert TABLES <= names
        assert [row[0] for row in con.execute("SELECT version FROM schema_version ORDER BY version")] == list(range(1, LATEST_VERSION + 1))
        columns = {row[1] for row in con.execute("PRAGMA table_info(messages)")}
        assert "channel_message_id" in columns
        assert con.execute(
            "SELECT name FROM sqlite_master WHERE type='index' AND name='messages_channel_message'"
        ).fetchone() is not None
        assert con.execute("PRAGMA journal_mode").fetchone()[0] == "wal"
        assert con.execute("PRAGMA foreign_keys").fetchone()[0] == 1
        assert con.execute("PRAGMA busy_timeout").fetchone()[0] == 5000
        con.execute("INSERT INTO users(qq, created_at) VALUES (?, ?)", ("123", "2026-01-01T00:00:00Z"))
    con.close()
    with connect(path) as reopened:
        assert reopened.execute("SELECT qq FROM users").fetchone()[0] == "123"
        assert migrate(reopened) == LATEST_VERSION
    reopened.close()


@pytest.mark.parametrize("table,columns,values,fts,query", [
    ("messages", "user_id, role, content, ts", (1, "user", "长期记忆系统", "2026-01-01T00:00:00Z"), "messages_fts", "content"),
    ("memory_items", "user_id, kind, content, created_at", (1, "fact", "长期记忆系统", "2026-01-01T00:00:00Z"), "memory_items_fts", "content"),
    ("knowledge_notes", "user_id, raw, created_at", (1, "长期记忆系统", "2026-01-01T00:00:00Z"), "knowledge_notes_fts", "raw"),
    ("media", "user_id, path, caption, created_at", (1, "test.png", "长期记忆系统", "2026-01-01T00:00:00Z"), "media_fts", "caption"),
])
def test_fts_tracks_insert_update_delete(tmp_path, table, columns, values, fts, query):
    with connect(tmp_path / "test.db") as con:
        migrate(con)
        con.execute("INSERT INTO users(qq, created_at) VALUES ('123', '2026-01-01T00:00:00Z')")
        placeholders = ",".join("?" for _ in values)
        con.execute(f"INSERT INTO {table} ({columns}) VALUES ({placeholders})", values)
        assert con.execute(f"SELECT count(*) FROM {fts} WHERE {fts} MATCH ?", ('"记忆系统"',)).fetchone()[0] == 1
        con.execute(f"UPDATE {table} SET {query} = ?", ("全新聊天内容",))
        assert con.execute(f"SELECT count(*) FROM {fts} WHERE {fts} MATCH ?", ('"记忆系统"',)).fetchone()[0] == 0
        assert con.execute(f"SELECT count(*) FROM {fts} WHERE {fts} MATCH ?", ('"聊天内容"',)).fetchone()[0] == 1
        con.execute(f"DELETE FROM {table}")
        assert con.execute(f"SELECT count(*) FROM {fts} WHERE {fts} MATCH ?", ('"聊天内容"',)).fetchone()[0] == 0


def test_constraints_and_foreign_keys(tmp_path):
    with connect(tmp_path / "test.db") as con:
        migrate(con)
        with pytest.raises(sqlite3.IntegrityError):
            con.execute("INSERT INTO messages(user_id, role, content, ts) VALUES (99, 'user', 'x', 't')")
        con.execute("INSERT INTO users(qq, created_at) VALUES ('123', 't')")
        con.execute("INSERT INTO outbox(user_id, kind, payload, due_at, status, idem_key) VALUES (1, 'news', '{}', 't', 'pending', 'same')")
        with pytest.raises(sqlite3.IntegrityError):
            con.execute("INSERT INTO outbox(user_id, kind, payload, due_at, status, idem_key) VALUES (1, 'news', '{}', 't', 'pending', 'same')")


def test_existing_unversioned_database_is_backed_up(tmp_path):
    path = tmp_path / "test.db"
    with connect(path) as con:
        con.execute("CREATE TABLE existing (value TEXT)")
        con.execute("INSERT INTO existing VALUES ('preserve')")
        con.commit()
        assert migrate(con) == LATEST_VERSION
    backups = list(tmp_path.glob("test.db.*.bak"))
    assert len(backups) == 1
    with sqlite3.connect(backups[0]) as backup:
        assert backup.execute("SELECT value FROM existing").fetchone()[0] == "preserve"
        assert backup.execute("SELECT count(*) FROM sqlite_master WHERE name='users'").fetchone()[0] == 0


def test_migration_rejects_uncommitted_work_and_unknown_version(tmp_path):
    with connect(tmp_path / "test.db") as con:
        migrate(con)
        con.execute("INSERT INTO users(qq, created_at) VALUES ('123', 't')")
        with pytest.raises(RuntimeError, match="transaction"):
            migrate(con)
        con.rollback()
        con.execute("INSERT INTO schema_version(version, applied_at) VALUES (?, 't')", (LATEST_VERSION + 1,))
        con.commit()
        with pytest.raises(RuntimeError, match="version"):
            migrate(con)


def test_failed_migration_rolls_back_and_keeps_backup(tmp_path):
    path = tmp_path / "test.db"
    with connect(path) as con:
        con.execute("CREATE TABLE messages (original TEXT)")
        con.execute("INSERT INTO messages VALUES ('preserve')")
        con.commit()

        with pytest.raises(sqlite3.OperationalError):
            migrate(con)

        assert not con.in_transaction
        assert con.execute("SELECT original FROM messages").fetchone()[0] == "preserve"
        assert con.execute("SELECT count(*) FROM sqlite_master WHERE name='users'").fetchone()[0] == 0
        assert len(list(tmp_path.glob("test.db.*.bak"))) == 1


def test_v1_database_is_backed_up_and_migrated(tmp_path):
    path = tmp_path / "test.db"
    con = connect(path)
    try:
        con.executescript(MIGRATIONS[1].read_text(encoding="utf-8"))
        con.execute("INSERT INTO schema_version(version, applied_at) VALUES (1, 't')")
        con.execute("INSERT INTO users(qq, created_at) VALUES ('123', 't')")
        con.execute("INSERT INTO messages(user_id, role, content, ts) VALUES (1, 'user', 'old', 't')")
        con.commit()
    finally:
        con.close()

    reopened = connect(path)
    try:
        assert migrate(reopened) == LATEST_VERSION
        columns = {row[1] for row in reopened.execute("PRAGMA table_info(messages)")}
        assert "channel_message_id" in columns
        assert reopened.execute("SELECT channel_message_id FROM messages WHERE content='old'").fetchone()[0] is None
        assert [row[0] for row in reopened.execute("SELECT version FROM schema_version ORDER BY version")] == list(range(1, LATEST_VERSION + 1))
    finally:
        reopened.close()

    backups = list(tmp_path.glob("test.db.*.bak"))
    assert len(backups) == 1
    backup = sqlite3.connect(backups[0])
    try:
        assert [row[0] for row in backup.execute("SELECT version FROM schema_version")] == [1]
        assert "channel_message_id" not in {row[1] for row in backup.execute("PRAGMA table_info(messages)")}
    finally:
        backup.close()


def test_channel_message_id_is_unique_per_channel(tmp_path):
    con = connect(tmp_path / "test.db")
    try:
        migrate(con)
        con.execute("INSERT INTO users(qq, created_at) VALUES ('123', 't')")
        con.execute(
            "INSERT INTO messages(user_id, role, content, ts, channel, channel_message_id) "
            "VALUES (1, 'user', 'a', 't', 'qq', 'm1')"
        )
        con.execute(
            "INSERT INTO messages(user_id, role, content, ts, channel, channel_message_id) "
            "VALUES (1, 'user', 'b', 't', 'telegram', 'm1')"
        )
        con.execute(
            "INSERT INTO messages(user_id, role, content, ts, channel, channel_message_id) "
            "VALUES (1, 'assistant', 'c', 't', 'qq', NULL)"
        )
        con.execute(
            "INSERT INTO messages(user_id, role, content, ts, channel, channel_message_id) "
            "VALUES (1, 'assistant', 'd', 't', 'qq', NULL)"
        )
        with pytest.raises(sqlite3.IntegrityError):
            con.execute(
                "INSERT INTO messages(user_id, role, content, ts, channel, channel_message_id) "
                "VALUES (1, 'user', 'e', 't', 'qq', 'm1')"
            )
        con.commit()
    finally:
        con.close()

@pytest.mark.parametrize('version', [1, 2])
def test_outbox_upgrade_preserves_rows_and_backs_up_original_schema(tmp_path, version):
    path = tmp_path / 'upgrade.db'
    con = connect(path)
    try:
        for number in range(1, version + 1):
            con.executescript(MIGRATIONS[number].read_text(encoding='utf-8'))
            con.execute('INSERT INTO schema_version VALUES (?,?)', (number, 't'))
            con.commit()
        con.execute("INSERT INTO users(qq,created_at) VALUES ('owner','t')")
        con.execute(
            'INSERT INTO outbox(user_id,kind,payload,due_at,status,idem_key) '
            "VALUES (1,'reminder','{\"text\":\"keep\"}','2026-11-25T01:00:00Z','pending','original')"
        )
        con.commit()
        before = dict(con.execute('SELECT * FROM outbox').fetchone())
        assert migrate(con) == LATEST_VERSION
        after = dict(con.execute('SELECT * FROM outbox').fetchone())
        assert after.pop('attempts') == 0
        assert after.pop('last_error') is None
        assert after.pop('sending_since') is None
        assert after == before
        assert migrate(con) == LATEST_VERSION
    finally:
        con.close()
    backups = list(tmp_path.glob('upgrade.db.*.bak'))
    assert len(backups) == 1
    with sqlite3.connect(backups[0]) as backup:
        assert backup.execute('SELECT max(version) FROM schema_version').fetchone()[0] == version
        assert 'attempts' not in {row[1] for row in backup.execute('PRAGMA table_info(outbox)')}
        assert backup.execute('SELECT idem_key FROM outbox').fetchone()[0] == 'original'


def test_v11_to_v12_preserves_outbox_rows_and_backs_up_original_schema(tmp_path):
    path = tmp_path / 'v11-to-v12.db'
    con = connect(path)
    try:
        for version in range(1, 12):
            if version == 9:
                load_sqlite_vec(con)
            con.executescript(MIGRATIONS[version].read_text(encoding='utf-8'))
            con.execute('INSERT INTO schema_version VALUES (?,?)', (version, 't'))
        con.execute("INSERT INTO users(qq,created_at) VALUES ('owner','t')")
        con.execute(
            'INSERT INTO outbox(user_id,kind,payload,due_at,status,idem_key,attempts,last_error) '
            "VALUES (1,'reminder','{\"text\":\"keep\"}','2026-11-25T01:00:00Z',"
            "'sending','original',1,NULL)"
        )
        con.commit()
        before = dict(con.execute('SELECT * FROM outbox').fetchone())
        assert migrate(con) == LATEST_VERSION == 14
        after = dict(con.execute('SELECT * FROM outbox').fetchone())
        assert after.pop('sending_since') is None
        assert after == before
        assert migrate(con) == LATEST_VERSION
    finally:
        con.close()
    backups = list(tmp_path.glob('v11-to-v12.db.*.bak'))
    assert len(backups) == 1
    with sqlite3.connect(backups[0]) as backup:
        assert backup.execute('SELECT max(version) FROM schema_version').fetchone()[0] == 11
        assert 'sending_since' not in {
            row[1] for row in backup.execute('PRAGMA table_info(outbox)')
        }
        assert backup.execute('SELECT status,attempts FROM outbox').fetchone() == ('sending', 1)


def test_outbox_status_and_attempt_constraints(tmp_path):
    with connect(tmp_path / 'constraints.db') as con:
        migrate(con)
        con.execute("INSERT INTO users(qq,created_at) VALUES ('owner','t')")
        for status in ['pending', 'sending', 'sent', 'failed', 'missed', 'skipped', 'cancelled']:
            con.execute(
                'INSERT INTO outbox(user_id,kind,payload,due_at,status,idem_key) VALUES (1,?,?,?,?,?)',
                ('share', '{}', 't', status, status),
            )
        with pytest.raises(sqlite3.IntegrityError, match='status'):
            con.execute(
                'INSERT INTO outbox(user_id,kind,payload,due_at,status,idem_key) '
                "VALUES (1,'share','{}','t','unknown','bad')"
            )
        with pytest.raises(sqlite3.IntegrityError, match='status'):
            con.execute("UPDATE outbox SET status='unknown' WHERE id=1")
        for attempts in [-1, 4]:
            with pytest.raises(sqlite3.IntegrityError):
                con.execute('UPDATE outbox SET attempts=? WHERE id=1', (attempts,))
        assert con.execute('SELECT count(*) FROM outbox').fetchone()[0] == 7


def test_outbox_migration_failure_rolls_back_alter_and_preserves_backup(tmp_path):
    path = tmp_path / 'rollback.db'
    con = connect(path)
    try:
        for number in [1, 2]:
            con.executescript(MIGRATIONS[number].read_text(encoding='utf-8'))
            con.execute('INSERT INTO schema_version VALUES (?,?)', (number, 't'))
            con.commit()
        con.executescript(
            'CREATE TRIGGER outbox_status_insert BEFORE INSERT ON outbox BEGIN SELECT 1; END;'
        )
        with pytest.raises(sqlite3.OperationalError, match='already exists'):
            migrate(con)
        assert not con.in_transaction
        assert con.execute('SELECT max(version) FROM schema_version').fetchone()[0] == 2
        assert 'attempts' not in {row[1] for row in con.execute('PRAGMA table_info(outbox)')}
        assert len(list(tmp_path.glob('rollback.db.*.bak'))) == 1
    finally:
        con.close()


def test_v10_to_v11_preserves_memory_rows_without_provenance_backfill(tmp_path):
    path = tmp_path / "v10-to-v11.db"
    con = connect(path)
    try:
        for version in range(1, 11):
            if version == 9:
                load_sqlite_vec(con)
            con.executescript(MIGRATIONS[version].read_text(encoding="utf-8"))
            con.execute(
                "INSERT INTO schema_version(version,applied_at) VALUES (?,'t')", (version,)
            )
        con.execute("INSERT INTO users(qq,created_at) VALUES ('owner','t')")
        con.execute(
            "INSERT INTO memory_items(user_id,kind,content,created_at,scope,status,updated_at) "
            "VALUES (1,'fact','旧记忆','t','user','active','t')"
        )
        con.commit()
        assert migrate(con) == LATEST_VERSION == 14
        assert con.execute("SELECT content FROM memory_items").fetchone()[0] == "旧记忆"
        assert con.execute("SELECT count(*) FROM memory_sources").fetchone()[0] == 0
    finally:
        con.close()
    backups = list(tmp_path.glob("v10-to-v11.db.*.bak"))
    assert len(backups) == 1
    with sqlite3.connect(backups[0]) as backup:
        assert backup.execute("SELECT max(version) FROM schema_version").fetchone()[0] == 10
        assert backup.execute(
            "SELECT name FROM sqlite_master WHERE name='memory_sources'"
        ).fetchone() is None


def test_v12_to_v13_preserves_rows_and_creates_usage_table(tmp_path):
    path = tmp_path / 'v12-to-v13.db'
    con = connect(path)
    try:
        for version in range(1, 13):
            if version == 9:
                load_sqlite_vec(con)
            con.executescript(MIGRATIONS[version].read_text(encoding='utf-8'))
            con.execute('INSERT INTO schema_version VALUES (?,?)', (version, 't'))
        con.execute("INSERT INTO users(qq,created_at) VALUES ('owner','t')")
        con.commit()
        assert migrate(con) == LATEST_VERSION == 14
        assert con.execute('SELECT qq FROM users').fetchone()[0] == 'owner'
        assert con.execute('SELECT count(*) FROM llm_usage').fetchone()[0] == 0
        assert con.execute(
            "SELECT name FROM sqlite_master WHERE type='index' AND name='llm_usage_date_kind'"
        ).fetchone() is not None
        assert migrate(con) == LATEST_VERSION
    finally:
        con.close()
    backups = list(tmp_path.glob('v12-to-v13.db.*.bak'))
    assert len(backups) == 1
    with sqlite3.connect(backups[0]) as backup:
        assert backup.execute('SELECT max(version) FROM schema_version').fetchone()[0] == 12
        assert backup.execute(
            "SELECT name FROM sqlite_master WHERE name='llm_usage'"
        ).fetchone() is None
