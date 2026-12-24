from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from datetime import date, datetime, timedelta, timezone
import base64
import hashlib
from pathlib import Path
import sqlite3

import pytest

from src.core.media import MediaStore
from src.storage.db import LATEST_VERSION, MIGRATIONS, connect, migrate


NOW = datetime(2026, 11, 28, 10, tzinfo=timezone.utc)
IMAGE = base64.b64decode('iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mNkYAAAAAYAAjCB0C8AAAAASUVORK5CYII=')


@pytest.fixture
def storage(tmp_path):
    with closing(connect(tmp_path / 'media.db')) as con:
        migrate(con)
        with con:
            con.execute("INSERT INTO users(qq,created_at) VALUES ('owner',?)", (NOW.isoformat(),))
            con.execute("INSERT INTO users(qq,created_at) VALUES ('other',?)", (NOW.isoformat(),))
            for uid in (1, 1, 2):
                con.execute("INSERT INTO messages(user_id,role,content,ts) VALUES (?,'user','image',?)",
                            (uid, NOW.isoformat()))
        yield con, MediaStore(con, tmp_path / 'media')


def add(store, message_id=1, position=0, **kwargs):
    return store.add('owner', message_id, position, IMAGE, 'image/png', NOW, **kwargs)


def test_dedupe_per_owner_and_preserve_description(storage):
    con, store = storage
    first = add(store, caption='原始图片描述', ocr_text='原始文字')
    duplicate = add(store, caption='不可覆盖', ocr_text='不可覆盖')
    second_link = add(store, message_id=2)
    other = store.add('other', 3, 0, IMAGE, 'image/png', NOW)
    assert first == duplicate == second_link
    assert other != first
    rows = con.execute('SELECT * FROM media ORDER BY id').fetchall()
    assert len(rows) == 2
    assert rows[0]['hash'] == hashlib.sha256(IMAGE).hexdigest()
    assert rows[0]['caption'] == '原始图片描述'
    assert rows[0]['ocr_text'] == '原始文字'
    assert rows[0]['path'] != rows[1]['path']
    for row in rows:
        assert store.media_dir in Path(row['path']).parents
        assert Path(row['path']).read_bytes() == IMAGE
    assert con.execute('SELECT count(*) FROM message_media').fetchone()[0] == 3
    assert store.for_message('owner', 1)[0]['id'] == first
    assert store.for_message('other', 1) == []


def test_unlinked_add_deduplicates_per_user_without_message_links(storage):
    con, store = storage
    owner_first = store.add('owner', None, 0, IMAGE, 'image/png', NOW)
    owner_duplicate = store.add('owner', None, 1, IMAGE, 'image/png', NOW)
    other = store.add('other', None, 0, IMAGE, 'image/png', NOW)

    assert owner_first == owner_duplicate
    assert other != owner_first
    assert con.execute('SELECT count(*) FROM media').fetchone()[0] == 2
    assert con.execute('SELECT count(*) FROM message_media').fetchone()[0] == 0
    assert store.for_message('owner', 1) == []
    assert store.for_message('other', 3) == []

    store.add('new-user', None, 0, b'new image', 'image/png', NOW)
    assert con.execute("SELECT count(*) FROM users WHERE qq='new-user'").fetchone()[0] == 1


def test_unlinked_add_creates_user_and_rolls_back_on_file_failure(storage):
    con, store = storage
    store.media_dir.write_text('not a directory', encoding='utf-8')

    with pytest.raises(OSError):
        store.add('new-user', None, 0, IMAGE, 'image/png', NOW)

    assert con.execute("SELECT count(*) FROM users WHERE qq='new-user'").fetchone()[0] == 0
    assert con.execute('SELECT count(*) FROM media').fetchone()[0] == 0
    assert con.execute('SELECT count(*) FROM message_media').fetchone()[0] == 0
    assert not con.in_transaction


def test_link_message_associates_unlinked_media(storage):
    con, store = storage
    media_id = store.add('owner', None, 0, IMAGE, 'image/png', NOW)

    store.link_message('owner', 1, media_id, 0)

    linked = store.for_message('owner', 1)
    assert [(row['id'], row['position']) for row in linked] == [(media_id, 0)]
    assert con.execute('SELECT count(*) FROM message_media').fetchone()[0] == 1


def test_link_message_is_idempotent(storage):
    con, store = storage
    media_id = store.add('owner', None, 0, IMAGE, 'image/png', NOW)

    store.link_message('owner', 1, media_id, 0)
    store.link_message('owner', 1, media_id, 0)

    assert con.execute('SELECT count(*) FROM message_media').fetchone()[0] == 1


def test_link_message_rejects_position_conflict(storage):
    con, store = storage
    first = store.add('owner', None, 0, IMAGE, 'image/png', NOW)
    second = store.add('owner', None, 1, b'different image', 'image/png', NOW)
    store.link_message('owner', 1, first, 0)

    with pytest.raises(ValueError, match='position'):
        store.link_message('owner', 1, second, 0)

    assert [(row['id'], row['position']) for row in store.for_message('owner', 1)] == [(first, 0)]
    assert con.execute('SELECT count(*) FROM message_media').fetchone()[0] == 1


def test_link_message_rejects_cross_user_message_or_media(storage):
    con, store = storage
    owner_media = store.add('owner', None, 0, IMAGE, 'image/png', NOW)
    other_media = store.add('other', None, 0, b'other user image', 'image/png', NOW)

    with pytest.raises(ValueError, match='belong to this user'):
        store.link_message('owner', 3, owner_media, 0)
    with pytest.raises(ValueError, match='belong to this user'):
        store.link_message('owner', 1, other_media, 0)

    assert con.execute('SELECT count(*) FROM message_media').fetchone()[0] == 0


def test_multiple_positions_and_conflicting_slot(storage):
    con, store = storage
    first = add(store)
    assert add(store, position=1) == first
    before = con.execute('SELECT count(*) FROM media').fetchone()[0]
    with pytest.raises(ValueError, match='position'):
        store.add('owner', 1, 0, b'different image', 'image/png', NOW)
    assert con.execute('SELECT count(*) FROM media').fetchone()[0] == before
    assert [row['position'] for row in store.for_message('owner', 1)] == [0, 1]
    assert len(list(store.media_dir.rglob('*' + hashlib.sha256(IMAGE).hexdigest()))) == 1


def test_cleanup_preserves_references_metadata_and_search(storage):
    con, store = storage
    media_id = add(store, caption='长期记忆图片', ocr_text='图片识别文字')
    row = con.execute('SELECT * FROM media WHERE id=?', (media_id,)).fetchone()
    path = Path(row['path'])
    with con:
        con.execute("INSERT INTO daily_events(user_id,date,type,content,source_type,source_id) "
                    "VALUES (1,'2026-11-28','image','图片描述','media',?)", (media_id,))
    assert store.cleanup_expired(NOW + timedelta(days=29)) == 0
    assert path.exists()
    assert store.cleanup_expired(NOW + timedelta(days=30)) == 1
    assert not path.exists()
    assert store.cleanup_expired(NOW + timedelta(days=31)) == 0
    assert con.execute('SELECT caption,ocr_text FROM media WHERE id=?', (media_id,)).fetchone()[:] == (
        '长期记忆图片', '图片识别文字')
    assert con.execute('SELECT count(*) FROM message_media').fetchone()[0] == 1
    assert con.execute('SELECT source_id FROM daily_events').fetchone()[0] == media_id
    assert con.execute("SELECT rowid FROM media_fts WHERE media_fts MATCH '记忆图片'").fetchone()[0] == media_id
    assert add(store, message_id=2) == media_id
    assert path.read_bytes() == IMAGE


def test_reappearance_extends_retention(storage):
    con, store = storage
    media_id = add(store)
    later = NOW + timedelta(days=20)
    assert store.add('owner', 2, 0, IMAGE, 'image/png', later) == media_id
    assert store.cleanup_expired(NOW + timedelta(days=30)) == 0
    assert store.cleanup_expired(later + timedelta(days=30)) == 1


@pytest.mark.parametrize('case', ['wrong_owner', 'unknown_message', 'negative_position', 'empty_bytes', 'naive_time'])
def test_invalid_input_has_no_file_or_database_writes(storage, case):
    con, store = storage
    args = ['owner', 1, 0, IMAGE, 'image/png', NOW]
    if case == 'wrong_owner':
        args[0] = 'other'
    elif case == 'unknown_message':
        args[1] = 999
    elif case == 'negative_position':
        args[2] = -1
    elif case == 'empty_bytes':
        args[3] = b''
    else:
        args[5] = NOW.replace(tzinfo=None)
    with pytest.raises(ValueError):
        store.add(*args)
    assert con.execute('SELECT count(*) FROM media').fetchone()[0] == 0
    assert not store.media_dir.exists()


def test_cleanup_refuses_paths_outside_media_root(storage, tmp_path):
    con, store = storage
    outside = tmp_path / 'keep.txt'
    outside.write_text('preserve', encoding='utf-8')
    with con:
        con.execute('INSERT INTO media(user_id,path,created_at,expires_at) VALUES (1,?,?,?)',
                    (str(outside), NOW.isoformat(), NOW.isoformat()))
    with pytest.raises(ValueError, match='media directory'):
        store.cleanup_expired(NOW)
    assert outside.read_text(encoding='utf-8') == 'preserve'


def test_link_deletion_cascades_without_deleting_other_media(storage):
    con, store = storage
    media_id = add(store)
    add(store, message_id=2)
    with con:
        con.execute('DELETE FROM messages WHERE id=1')
    assert con.execute('SELECT message_id FROM message_media').fetchone()[0] == 2
    assert con.execute('SELECT id FROM media').fetchone()[0] == media_id
    with con:
        con.execute('DELETE FROM media WHERE id=?', (media_id,))
    assert con.execute('SELECT count(*) FROM message_media').fetchone()[0] == 0


def test_caller_transaction_is_not_committed(storage):
    con, store = storage
    con.execute("UPDATE users SET nickname='pending' WHERE id=1")
    with pytest.raises(RuntimeError, match='transaction'):
        add(store)
    assert con.in_transaction
    con.rollback()


@pytest.mark.parametrize('old_version', range(1, 7))
def test_migration_preserves_history_links_fts_and_backup(tmp_path, old_version):
    path = tmp_path / 'legacy.db'
    with closing(connect(path)) as con:
        for version in range(1, old_version + 1):
            con.executescript(MIGRATIONS[version].read_text(encoding='utf-8'))
            con.execute('INSERT INTO schema_version VALUES (?,?)', (version, NOW.isoformat()))
            con.commit()
        with con:
            con.execute("INSERT INTO users(qq,created_at) VALUES ('owner','t')")
            con.execute("INSERT INTO users(qq,created_at) VALUES ('other','t')")
            con.execute("INSERT INTO messages(user_id,role,content,ts) VALUES (1,'user','legacy','t')")
            for index in range(2):
                con.execute('INSERT INTO media(id,user_id,message_id,path,caption,ocr_text,hash,created_at) '
                            'VALUES (?,1,1,?,?,?,?,?)',
                            (index + 1, f'old-{index}.png', '历史图片描述', '历史识别文字', f'hash-{index}', 't'))
            con.execute("INSERT INTO media(user_id,path,created_at) VALUES (1,'unlinked.png','t')")
        assert migrate(con) == LATEST_VERSION == 14
        assert migrate(con) == LATEST_VERSION
        assert [tuple(row) for row in con.execute('SELECT * FROM message_media ORDER BY position')] == [(1, 1, 0), (1, 2, 1)]
        assert con.execute('SELECT count(*) FROM media').fetchone()[0] == 3
        assert con.execute('SELECT caption,ocr_text,message_id FROM media WHERE id=1').fetchone()[:] == (
            '历史图片描述', '历史识别文字', 1)
        assert len(con.execute("SELECT rowid FROM media_fts WHERE media_fts MATCH '图片描述'").fetchall()) == 2
        with con:
            con.execute("INSERT INTO media(user_id,path,hash,created_at) VALUES (2,'other.png','hash-0','t')")
        with pytest.raises(sqlite3.IntegrityError):
            with con:
                con.execute("INSERT INTO media(user_id,path,hash,created_at) VALUES (1,'duplicate.png','hash-0','t')")
        assert con.execute('PRAGMA foreign_key_check').fetchall() == []
    backups = list(tmp_path.glob('legacy.db.*.bak'))
    assert len(backups) == 1
    with closing(sqlite3.connect(backups[0])) as backup:
        assert backup.execute('SELECT max(version) FROM schema_version').fetchone()[0] == old_version
        assert backup.execute('SELECT message_id FROM media WHERE id=1').fetchone()[0] == 1
        assert backup.execute("SELECT count(*) FROM sqlite_master WHERE name='message_media'").fetchone()[0] == 0


def test_migration_failure_rolls_back_and_backs_up(tmp_path):
    path = tmp_path / 'rollback.db'
    with closing(connect(path)) as con:
        for version in range(1, 7):
            con.executescript(MIGRATIONS[version].read_text(encoding='utf-8'))
            con.execute('INSERT INTO schema_version VALUES (?,?)', (version, 't'))
            con.commit()
        with con:
            con.execute("INSERT INTO users(qq,created_at) VALUES ('owner','t')")
            con.execute("INSERT INTO media(user_id,path,caption,hash,created_at) VALUES (1,'keep.png','原始图片','h','t')")
            con.execute('CREATE TABLE message_media(existing TEXT)')
        with pytest.raises(sqlite3.OperationalError):
            migrate(con)
        assert not con.in_transaction
        assert con.execute('SELECT max(version) FROM schema_version').fetchone()[0] == 6
        assert con.execute('SELECT hash FROM media').fetchone()[0] == 'h'
        assert con.execute("SELECT rowid FROM media_fts WHERE media_fts MATCH '原始图片'").fetchone()[0] == 1
        with pytest.raises(sqlite3.IntegrityError):
            with con:
                con.execute("INSERT INTO media(user_id,path,hash,created_at) VALUES (1,'dup.png','h','t')")
    assert len(list(tmp_path.glob('rollback.db.*.bak'))) == 1


def test_concurrent_dedupe_and_links(storage, tmp_path):
    con, _ = storage
    path = tmp_path / 'media.db'
    def save(index):
        with closing(connect(path)) as worker:
            return add(MediaStore(worker, tmp_path / 'media'), message_id=1 + index % 2)
    with ThreadPoolExecutor(max_workers=4) as pool:
        ids = list(pool.map(save, range(8)))
    assert len(set(ids)) == 1
    assert con.execute('SELECT count(*) FROM media').fetchone()[0] == 1
    assert con.execute('SELECT count(*) FROM message_media').fetchone()[0] == 2


def test_file_write_failure_rolls_back_metadata_and_link(storage):
    con, store = storage
    store.media_dir.write_text('not a directory', encoding='utf-8')
    with pytest.raises(OSError):
        add(store)
    assert not con.in_transaction
    assert con.execute('SELECT count(*) FROM media').fetchone()[0] == 0
    assert con.execute('SELECT count(*) FROM message_media').fetchone()[0] == 0
    assert store.media_dir.read_text(encoding='utf-8') == 'not a directory'


def test_commit_failure_removes_new_file_and_rolls_back_rows(storage):
    con, store = storage
    with con:
        con.execute('CREATE TABLE deferred_media_check (user_id INTEGER REFERENCES users(id) '
                    'DEFERRABLE INITIALLY DEFERRED)')
        con.execute('CREATE TRIGGER deferred_media_check_insert AFTER INSERT ON media BEGIN '
                    'INSERT INTO deferred_media_check VALUES (999); END')
    with pytest.raises(sqlite3.IntegrityError):
        add(store)
    assert not con.in_transaction
    assert con.execute('SELECT count(*) FROM media').fetchone()[0] == 0
    assert con.execute('SELECT count(*) FROM message_media').fetchone()[0] == 0
    assert not any(path.is_file() for path in store.media_dir.rglob('*'))


def test_shared_legacy_path_is_retained_until_all_rows_expire(storage):
    con, store = storage
    store.media_dir.mkdir()
    shared = store.media_dir / 'shared.png'
    shared.write_bytes(IMAGE)
    with con:
        for uid, expiry in [(1, NOW), (2, NOW + timedelta(days=1))]:
            con.execute('INSERT INTO media(user_id,path,created_at,expires_at) VALUES (?,?,?,?)',
                        (uid, str(shared), NOW.isoformat(), expiry.isoformat()))
    assert store.cleanup_expired(NOW) == 0
    assert shared.exists()
    assert store.cleanup_expired(NOW + timedelta(days=1)) == 1
    assert con.execute('SELECT count(*) FROM media').fetchone()[0] == 2


def test_database_rejects_cross_owner_and_invalid_links(storage):
    con, store = storage
    media_id = add(store)
    for message_id, position in [(3, 0), (999, 0), (2, -1)]:
        with pytest.raises(sqlite3.IntegrityError):
            with con:
                con.execute('INSERT INTO message_media VALUES (?,?,?)', (message_id, media_id, position))
    assert con.execute('SELECT count(*) FROM message_media').fetchone()[0] == 1


def test_cleanup_rejects_symlink_outside_media_root(storage, tmp_path):
    con, store = storage
    outside = tmp_path / 'outside'
    outside.mkdir()
    protected = outside / 'keep.png'
    protected.write_bytes(IMAGE)
    store.media_dir.mkdir()
    shortcut = store.media_dir / 'shortcut'
    try:
        shortcut.symlink_to(outside, target_is_directory=True)
    except OSError:
        pytest.skip('Windows account cannot create symlinks')
    with con:
        con.execute('INSERT INTO media(user_id,path,created_at,expires_at) VALUES (1,?,?,?)',
                    (str(shortcut / protected.name), NOW.isoformat(), NOW.isoformat()))
    with pytest.raises(ValueError, match='media directory'):
        store.cleanup_expired(NOW)
    assert protected.read_bytes() == IMAGE


def test_custom_retention_and_timestamp_offsets(storage):
    con, store = storage
    custom = MediaStore(con, store.media_dir, retention_days=2)
    local = NOW.astimezone(timezone(timedelta(hours=8)))
    media_id = custom.add('owner', 1, 0, IMAGE, 'image/png', local)
    row = con.execute('SELECT created_at,expires_at FROM media WHERE id=?', (media_id,)).fetchone()
    assert datetime.fromisoformat(row['created_at']) == NOW
    assert datetime.fromisoformat(row['expires_at']) == NOW + timedelta(days=2)
    assert custom.cleanup_expired(NOW + timedelta(days=2)) == 1


def test_update_description_fills_empty_fields_without_overwriting(storage):
    con, store = storage
    media_id = add(store, caption=None, ocr_text=None)

    store.update_description('owner', media_id, '第一次描述', '第一次文字')
    store.update_description('owner', media_id, '第二次描述', '第二次文字')

    row = con.execute('SELECT caption,ocr_text FROM media WHERE id=?', (media_id,)).fetchone()
    assert tuple(row) == ('第一次描述', '第一次文字')


def test_update_description_fills_only_the_missing_field(storage):
    con, store = storage
    media_id = add(store, caption='已有描述', ocr_text=None)

    store.update_description('owner', media_id, '新描述', '识别文字')

    row = con.execute('SELECT caption,ocr_text FROM media WHERE id=?', (media_id,)).fetchone()
    assert tuple(row) == ('已有描述', '识别文字')


@pytest.mark.parametrize(
    ('caption', 'ocr_text', 'expected'),
    [('图片描述', 'OCR 内容', '图片描述'), (None, 'OCR 内容', 'OCR 内容'), (None, None, '[图片]')],
)
def test_link_message_records_image_event_with_media_content(storage, caption, ocr_text, expected):
    from datetime import date

    from src.core.events import EventStore

    con, store = storage
    media_id = store.add('owner', None, 0, IMAGE, 'image/png', NOW,
                         caption=caption, ocr_text=ocr_text)

    store.link_message('owner', 1, media_id, 0)

    rows = EventStore(con).for_date('owner', date(2026, 11, 28))
    assert len(rows) == 1
    event = rows[0]
    assert (event['type'], event['content'], event['source_type'], event['source_id']) == (
        'image', expected, 'media', media_id,
    )
    assert (event['date'], event['ts'], event['dedupe_key'], event['importance']) == (
        '2026-11-28', '2026-11-28T10:00:00.000000Z',
        f'media:{media_id}:message:1', 0.5,
    )


def test_repeated_link_is_idempotent_and_repairs_missing_event(storage):
    con, store = storage
    media_id = store.add('owner', None, 0, IMAGE, 'image/png', NOW)
    store.link_message('owner', 1, media_id, 0)
    store.link_message('owner', 1, media_id, 0)
    assert con.execute('SELECT count(*) FROM daily_events WHERE type=\'image\'').fetchone()[0] == 1

    with con:
        con.execute('DELETE FROM daily_events WHERE type=\'image\'')
    store.link_message('owner', 1, media_id, 0)

    assert con.execute('SELECT count(*) FROM message_media').fetchone()[0] == 1
    assert con.execute('SELECT count(*) FROM daily_events WHERE type=\'image\'').fetchone()[0] == 1


def test_media_events_dedupe_by_message_not_position(storage):
    con, store = storage
    media_id = store.add('owner', None, 0, IMAGE, 'image/png', NOW)

    store.link_message('owner', 1, media_id, 0)
    store.link_message('owner', 1, media_id, 1)
    store.link_message('owner', 2, media_id, 0)

    rows = con.execute(
        'SELECT dedupe_key FROM daily_events WHERE type=\'image\' ORDER BY dedupe_key'
    ).fetchall()
    assert [row['dedupe_key'] for row in rows] == [
        f'media:{media_id}:message:1', f'media:{media_id}:message:2',
    ]
    assert con.execute('SELECT count(*) FROM message_media').fetchone()[0] == 3


def test_image_event_failure_rolls_back_message_link(storage):
    con, store = storage
    media_id = store.add('owner', None, 0, IMAGE, 'image/png', NOW)
    con.execute(
        "CREATE TRIGGER reject_image_event BEFORE INSERT ON daily_events "
        "WHEN NEW.type='image' BEGIN SELECT RAISE(ABORT, 'reject image event'); END"
    )

    with pytest.raises(sqlite3.IntegrityError, match='reject image event'):
        store.link_message('owner', 1, media_id, 0)

    assert con.execute('SELECT count(*) FROM message_media').fetchone()[0] == 0
    assert con.execute('SELECT count(*) FROM daily_events WHERE type=\'image\'').fetchone()[0] == 0
    assert not con.in_transaction


def test_image_events_are_user_isolated_and_available_to_review_and_diary(storage):
    from datetime import date

    from src.core.events import EventStore
    from src.jobs.bedtime import BedtimeReviewJob
    from src.jobs.daily_writing import DailyWritingJob

    con, store = storage
    first = store.add('owner', None, 0, IMAGE, 'image/png', NOW, caption='第一张')
    second = store.add('owner', None, 0, b'another image', 'image/png', NOW, caption='第二张')
    other = store.add('other', None, 0, b'other user image', 'image/png', NOW, caption='其他用户')
    store.link_message('owner', 1, first, 0)
    store.link_message('owner', 2, second, 0)
    store.link_message('other', 3, other, 0)

    owner_events = EventStore(con).for_date('owner', date(2026, 11, 28))
    other_events = EventStore(con).for_date('other', date(2026, 11, 28))
    assert {event['source_id'] for event in owner_events} == {first, second}
    assert {event['source_id'] for event in other_events} == {other}

    db_path = con.execute('PRAGMA database_list').fetchone()[2]
    _, review_candidates = BedtimeReviewJob(db_path, 'owner', None, None)._load(NOW, True)
    _, diary_candidates = DailyWritingJob(db_path, 'owner', None)._load(
        date(2026, 11, 28), NOW, True,
    )
    assert {event['source_id'] for event in review_candidates if event['type'] == 'image'} == {first, second}
    assert {event['source_id'] for event in diary_candidates if event['type'] == 'image'} == {first, second}



def test_count_created_on_uses_shanghai_day_and_is_user_scoped(storage):
    _, store = storage
    before_midnight = datetime(2026, 11, 28, 15, 59, 59, tzinfo=timezone.utc)
    shanghai_midnight = datetime(2026, 11, 28, 16, 0, tzinfo=timezone.utc)
    store.add('owner', None, 0, b'before midnight', 'image/png', before_midnight)
    store.add('owner', None, 1, b'after midnight', 'image/png', shanghai_midnight)
    store.add('other', None, 0, b'other user', 'image/png', shanghai_midnight)

    assert store.count_created_on('owner', date(2026, 11, 28)) == 1
    assert store.count_created_on('owner', date(2026, 11, 29)) == 1
    assert store.count_created_on('other', date(2026, 11, 29)) == 1
    assert store.count_created_on('other', date(2026, 11, 28)) == 0


def test_duplicate_hash_does_not_increase_created_media_count(storage):
    _, store = storage
    first_day = datetime(2026, 11, 28, 16, tzinfo=timezone.utc)
    next_day = first_day + timedelta(days=1)
    first = store.add('owner', None, 0, IMAGE, 'image/png', first_day)
    duplicate = store.add('owner', None, 1, IMAGE, 'image/png', next_day)

    assert duplicate == first
    assert store.count_created_on('owner', date(2026, 11, 29)) == 1
    assert store.count_created_on('owner', date(2026, 11, 30)) == 0


def test_get_description_is_user_scoped(storage):
    _, store = storage
    media_id = store.add('owner', None, 0, IMAGE, 'image/png', NOW,
                         caption='缓存描述', ocr_text='图片文字')

    assert store.get_description('owner', media_id) == ('缓存描述', '图片文字')
    assert store.get_description('other', media_id) is None
    assert store.get_description('owner', media_id + 100) is None
