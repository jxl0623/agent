import asyncio
import shutil
import sqlite3
from contextlib import closing
from datetime import date, datetime, timezone
from pathlib import Path

import pytest
from test_bot_handlers import bot_module

from src.core.backup import create_daily_backup
from src.core.metrics import SHANGHAI
from src.core.scheduler import SchedulerService
from src.jobs.backup import DailyBackupJob
from src.storage.db import LATEST_VERSION, connect, migrate


DAY = date(2026, 12, 20)
NOW = datetime(2026, 12, 20, 16, 5, tzinfo=timezone.utc)


def source_db(tmp_path, name='source.db'):
    path = tmp_path / name
    with closing(connect(path)) as con, con:
        migrate(con)
        con.execute("INSERT INTO users(qq,created_at) VALUES ('owner','t')")
        con.execute("INSERT INTO messages(user_id,role,content,ts) VALUES (1,'user','offline text','t')")
    return path


def readonly_check(path):
    uri = path.resolve().as_uri() + '?mode=ro'
    with closing(sqlite3.connect(uri, uri=True)) as con:
        return (
            con.execute('PRAGMA integrity_check').fetchone()[0],
            con.execute('PRAGMA foreign_key_check').fetchall(),
            con.execute('SELECT MAX(version) FROM schema_version').fetchone()[0],
        )


def test_daily_backup_name_contents_source_unchanged_and_same_day_skip(tmp_path):
    source = source_db(tmp_path)
    before = source.read_bytes()
    directory = tmp_path / 'snapshots'
    result = create_daily_backup(source, day=DAY, backup_dir=directory)
    assert result == {
        'date': '2026-12-20', 'status': 'created',
        'file': 'agent-2026-12-20.db', 'removed': 0,
    }
    backup = directory / result['file']
    assert readonly_check(backup) == ('ok', [], LATEST_VERSION)
    with closing(sqlite3.connect(backup)) as con, con:
        assert con.execute('SELECT content FROM messages').fetchone()[0] == 'offline text'
    assert source.read_bytes() == before
    backup_before = backup.read_bytes()
    repeated = create_daily_backup(source, day=DAY, backup_dir=directory)
    assert repeated['status'] == 'skipped'
    assert backup.read_bytes() == backup_before


def test_invalid_existing_backup_is_rebuilt_and_dry_run_has_no_filesystem_effect(tmp_path):
    source = source_db(tmp_path)
    directory = tmp_path / 'backups'
    directory.mkdir()
    target = directory / 'agent-2026-12-20.db'
    target.write_bytes(b'broken')
    result = create_daily_backup(source, day=DAY, backup_dir=directory)
    assert result['status'] == 'created'
    assert readonly_check(target) == ('ok', [], LATEST_VERSION)

    dry_dir = tmp_path / 'dry'
    result = create_daily_backup(source, day=DAY, backup_dir=dry_dir, dry_run=True)
    assert result['status'] == 'dry_run'
    assert result['removed'] == 0
    assert not dry_dir.exists()


@pytest.mark.parametrize('day_value,keep_days', [
    (datetime(2026, 12, 20, tzinfo=timezone.utc), 7),
    (DAY, 0), (DAY, True),
])
def test_backup_parameter_validation_precedes_writes(tmp_path, day_value, keep_days):
    source = source_db(tmp_path)
    directory = tmp_path / 'backups'
    with pytest.raises(ValueError):
        create_daily_backup(source, day=day_value, backup_dir=directory, keep_days=keep_days)
    assert not directory.exists()
    with pytest.raises(FileNotFoundError):
        create_daily_backup(tmp_path / 'missing.db', day=DAY)


def test_retention_keeps_seven_days_and_ignores_unowned_names_and_directories(tmp_path):
    source = source_db(tmp_path)
    directory = tmp_path / 'backups'
    directory.mkdir()
    for offset in range(1, 10):
        file_day = DAY.fromordinal(DAY.toordinal() - offset)
        (directory / f'agent-{file_day.isoformat()}.db').write_bytes(b'old')
    ignored = [
        directory / 'agent-2026-13-01.db', directory / 'agent-2026-12-01.db.bak',
        directory / 'other-2026-12-01.db',
    ]
    for path in ignored:
        path.write_text('keep', encoding='utf-8')
    ignored_dir = directory / 'agent-2026-12-01.db'
    ignored_dir.mkdir()

    result = create_daily_backup(source, day=DAY, backup_dir=directory, keep_days=7)
    assert result['removed'] == 3
    kept = sorted(path.name for path in directory.glob('agent-2026-12-*.db') if path.is_file())
    assert kept == [f'agent-2026-12-{day:02d}.db' for day in range(14, 21)]
    assert all(path.exists() for path in ignored)
    assert ignored_dir.is_dir()


def test_backup_failure_removes_temporary_file_and_does_not_prune_old_backup(tmp_path, monkeypatch):
    source = source_db(tmp_path)
    directory = tmp_path / 'backups'
    directory.mkdir()
    old = directory / 'agent-2026-12-01.db'
    old.write_bytes(b'preserve')

    def fail_replace(*args):
        raise OSError('replace failed')

    monkeypatch.setattr('src.core.backup.os.replace', fail_replace)
    with pytest.raises(OSError):
        create_daily_backup(source, day=DAY, backup_dir=directory)
    assert old.read_bytes() == b'preserve'
    assert not (directory / 'agent-2026-12-20.db').exists()
    assert not list(directory.glob('.backup-*.tmp'))


def test_restore_drill_preserves_representative_data_and_needs_no_migration(tmp_path):
    source = tmp_path / 'restore-source.db'
    with closing(connect(source)) as con, con:
        migrate(con)
        con.execute("INSERT INTO users(qq,created_at) VALUES ('owner','t')")
        con.execute("INSERT INTO messages(user_id,role,content,ts) VALUES (1,'user','before','t')")
        con.execute("INSERT INTO daily_events(user_id,date,type,content,source_type,source_id) "
                    "VALUES (1,'2026-12-20','memo','event','memo',1)")
        con.execute("INSERT INTO memory_items(user_id,kind,content,created_at,scope,status,updated_at) "
                    "VALUES (1,'fact','memory','t','user','active','t')")
        con.execute("INSERT INTO outbox(user_id,kind,payload,due_at,status,idem_key) "
                    "VALUES (1,'share','{}','t','pending','restore-key')")
    tables = ('users', 'messages', 'daily_events', 'memory_items', 'outbox')
    with closing(connect(source)) as con:
        expected = {table: [tuple(row) for row in con.execute(
            f'SELECT * FROM {table} ORDER BY id'
        )] for table in tables}
    result = create_daily_backup(source, day=DAY)
    backup = source.parent / 'backups' / result['file']
    with closing(connect(source)) as con, con:
        con.execute("DELETE FROM messages")
        con.execute("UPDATE memory_items SET content='changed'")
    restored = tmp_path / 'restored.db'
    shutil.copy2(backup, restored)
    assert readonly_check(restored) == ('ok', [], LATEST_VERSION)
    with closing(connect(restored)) as con, con:
        assert migrate(con) == LATEST_VERSION
        assert con.execute('SELECT content FROM messages').fetchone()[0] == 'before'
        assert con.execute('SELECT content FROM daily_events').fetchone()[0] == 'event'
        assert con.execute('SELECT content FROM memory_items').fetchone()[0] == 'memory'
        assert con.execute('SELECT idem_key FROM outbox').fetchone()[0] == 'restore-key'
        actual = {table: [tuple(row) for row in con.execute(
            f'SELECT * FROM {table} ORDER BY id'
        )] for table in tables}
        assert actual == expected
    assert list(tmp_path.glob('restored.db.*.bak')) == []


def test_daily_backup_job_uses_shanghai_day_and_supports_dry_run(tmp_path):
    async def run():
        source = source_db(tmp_path)
        directory = tmp_path / 'jobs'
        job = DailyBackupJob(source, backup_dir=directory, clock=lambda: NOW)
        dry = await job(dry_run=True)
        assert dry['date'] == '2026-12-21'
        assert dry['status'] == 'dry_run'
        assert not directory.exists()
        created = await job(now=NOW, dry_run=False)
        assert created['file'] == 'agent-2026-12-21.db'
        assert (directory / created['file']).is_file()
        with pytest.raises(ValueError):
            await job(now=NOW.replace(tzinfo=None))

    asyncio.run(run())


def test_bot_startup_runs_today_backup_before_registering_and_starting(bot_module, tmp_path):
    async def run():
        source = bot_module.scheduler_service.db_path
        now = datetime(2026, 12, 20, 9, 0, tzinfo=SHANGHAI)
        bot_module.scheduler_service = SchedulerService(source, clock=lambda: now)
        calls = []

        async def backup(*, now, dry_run):
            assert not bot_module.scheduler_service.scheduler.running
            assert bot_module.scheduler_service.scheduler.get_job('daily_backup') is None
            calls.append((now, dry_run))

        bot_module.backup_job = backup
        await bot_module.on_startup()
        try:
            assert calls == [(now, False)]
            with closing(sqlite3.connect(source)) as con:
                record = con.execute(
                    "SELECT run_date,status FROM job_runs WHERE job='daily_backup'"
                ).fetchone()
            assert record == ('2026-12-20', 'success')
            scheduled = bot_module.scheduler_service.scheduler.get_job('daily_backup')
            assert scheduled is not None
            assert scheduled.next_run_time.astimezone(SHANGHAI).hour == 4
            assert '下次备份：' in bot_module.scheduled_status()
        finally:
            await bot_module.scheduler_service.shutdown()

    asyncio.run(run())


def test_bot_startup_skips_completed_backup_and_failure_does_not_block_start(bot_module):
    async def run():
        source = bot_module.scheduler_service.db_path
        now = datetime(2026, 12, 20, 9, 0, tzinfo=SHANGHAI)
        with closing(connect(source)) as con, con:
            con.execute(
                "INSERT INTO job_runs(job,run_date,status,started_at,finished_at,error) "
                "VALUES ('daily_backup','2026-12-20','success','t','t',NULL)"
            )
        bot_module.scheduler_service = SchedulerService(source, clock=lambda: now)
        calls = []

        async def completed(*, now, dry_run):
            calls.append(True)

        bot_module.backup_job = completed
        await bot_module.on_startup()
        try:
            assert calls == []
            assert bot_module.scheduler_service.scheduler.running
        finally:
            await bot_module.scheduler_service.shutdown()

        with closing(connect(source)) as con, con:
            con.execute("DELETE FROM job_runs WHERE job='daily_backup'")
        bot_module.scheduler_service = SchedulerService(source, clock=lambda: now)

        async def failing(*, now, dry_run):
            raise RuntimeError('private backup failure')

        bot_module.backup_job = failing
        await bot_module.on_startup()
        try:
            assert bot_module.scheduler_service.scheduler.running
            with closing(sqlite3.connect(source)) as con:
                row = con.execute(
                    "SELECT status,error FROM job_runs WHERE job='daily_backup'"
                ).fetchone()
            assert row == ('failed', 'RuntimeError')
        finally:
            await bot_module.scheduler_service.shutdown()

    asyncio.run(run())


def test_existing_backup_with_foreign_key_violation_is_rebuilt(tmp_path):
    source = source_db(tmp_path)
    directory = tmp_path / 'backups'
    directory.mkdir()
    target = directory / 'agent-2026-12-20.db'
    shutil.copy2(source, target)
    with closing(sqlite3.connect(target)) as con, con:
        con.execute('PRAGMA foreign_keys=OFF')
        con.execute("INSERT INTO messages(user_id,role,content,ts) VALUES (999,'user','synthetic','t')")
    assert readonly_check(target)[1]
    assert create_daily_backup(source, day=DAY)['status'] == 'created'
    assert readonly_check(target) == ('ok', [], LATEST_VERSION)


def test_dry_run_does_not_rebuild_corrupt_target_or_prune_old_files(tmp_path):
    source = source_db(tmp_path)
    directory = tmp_path / 'backups'
    directory.mkdir()
    target = directory / 'agent-2026-12-20.db'
    old = directory / 'agent-2026-12-01.db'
    target.write_bytes(b'broken')
    old.write_bytes(b'old')
    before = {path.name: path.read_bytes() for path in directory.iterdir()}
    assert create_daily_backup(source, day=DAY, dry_run=True)['removed'] == 0
    assert {path.name: path.read_bytes() for path in directory.iterdir()} == before


def test_backup_validation_failure_preserves_corrupt_target_and_all_old_files(tmp_path, monkeypatch):
    import src.core.backup as backup_module

    source = source_db(tmp_path)
    directory = tmp_path / 'backups'
    directory.mkdir()
    target = directory / 'agent-2026-12-20.db'
    old = directory / 'agent-2026-12-01.db'
    target.write_bytes(b'broken-target')
    old.write_bytes(b'keep-old')
    validate = backup_module._validate_database

    def fail_temp(path, **kwargs):
        if path.suffix == '.tmp':
            raise RuntimeError('synthetic-validation-failure')
        return validate(path, **kwargs)

    monkeypatch.setattr(backup_module, '_validate_database', fail_temp)
    with pytest.raises(RuntimeError):
        create_daily_backup(source, day=DAY)
    assert target.read_bytes() == b'broken-target'
    assert old.read_bytes() == b'keep-old'
    assert not list(directory.glob('.backup-*.tmp'))


def test_same_day_valid_backup_skips_rewrite_but_still_prunes(tmp_path):
    source = source_db(tmp_path)
    result = create_daily_backup(source, day=DAY)
    directory = source.parent / 'backups'
    target = directory / result['file']
    stat = target.stat()
    (directory / 'agent-2026-12-13.db').write_bytes(b'old')
    result = create_daily_backup(source, day=DAY)
    assert result['status'] == 'skipped'
    assert result['removed'] == 1
    assert target.stat().st_mtime_ns == stat.st_mtime_ns


def test_backup_rejects_schema_mismatch_before_replacing_target(tmp_path, monkeypatch):
    import src.core.backup as backup_module

    source = source_db(tmp_path)
    original = backup_module._validate_database

    def mismatched(path, **kwargs):
        if path.suffix == '.tmp':
            return original(path, expected_version=LATEST_VERSION + 1)
        return original(path, **kwargs)

    monkeypatch.setattr(backup_module, '_validate_database', mismatched)
    with pytest.raises(RuntimeError, match='schema version mismatch'):
        create_daily_backup(source, day=DAY)
    directory = source.parent / 'backups'
    assert list(directory.iterdir()) == []


def test_invalid_existing_sqlite_backup_without_schema_is_rebuilt(tmp_path):
    source = source_db(tmp_path)
    directory = tmp_path / 'backups'
    directory.mkdir()
    target = directory / 'agent-2026-12-20.db'
    with closing(sqlite3.connect(target)) as con, con:
        con.execute('CREATE TABLE unrelated(id INTEGER)')
    assert create_daily_backup(source, day=DAY)['status'] == 'created'
    assert readonly_check(target) == ('ok', [], LATEST_VERSION)
