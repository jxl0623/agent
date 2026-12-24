import asyncio
from contextlib import closing
from datetime import datetime, timezone
import json

import pytest

from src.core.conversation import ConversationService
from src.core.diary_commands import DiaryCommands, DIARY_USAGE, is_diary_command
from src.core.metrics import utc_text
from src.storage.db import connect, migrate


NOW = datetime(2026, 12, 24, 16, 30, tzinfo=timezone.utc)


@pytest.fixture
def diary(tmp_path):
    path = tmp_path / 'diary.db'
    with closing(connect(path)) as con:
        migrate(con)
        with con:
            con.execute('INSERT INTO users(qq,created_at) VALUES (?,?)', ('owner', utc_text(NOW)))
            for day, sources in [('2026-12-25', '[1,2]'), ('2026-12-24', None), ('2026-12-23', '[]')]:
                con.execute('INSERT INTO diaries(user_id,date,content,source_event_ids) VALUES (1,?,?,?)',
                            (day, '虚构日记', sources))
    return path, DiaryCommands(path, 'owner', clock=lambda: NOW)


@pytest.mark.parametrize(('command', 'expected'), [
    ('/diary','2026-12-25 日记\n虚构日记\n来源事件：1、2'),
    ('/diary 2026-12-24','2026-12-24 日记\n虚构日记\n来源事件：未记录（历史数据，无法核验）'),
    ('/diary 2026-12-23','2026-12-23 日记\n虚构日记\n来源事件：未记录（历史数据，无法核验）'),
    ('/diary 2026-12-22','2026-12-22 暂无日记记录。'),
    ('/diary 2026-12-26','不能查看未来日期的日记记录。'),
    ('/diary 20261224',DIARY_USAGE), ('/diary 2026-02-30',DIARY_USAGE),
    ('/diary 2026-12-24 extra',DIARY_USAGE), ('/diary bad',DIARY_USAGE),
])
def test_read_only_dates_and_usage(diary, command, expected):
    path, commands = diary
    before = path.read_bytes()
    assert asyncio.run(commands.execute(command)) == expected
    assert path.read_bytes() == before
    with closing(connect(path)) as con:
        assert con.execute('SELECT COUNT(*) FROM messages').fetchone()[0] == 0


@pytest.mark.parametrize('command', ['/diaryx', 'hello', '', '/dream'])
def test_shared_predicate_rejects_noncommands(diary, command):
    assert not is_diary_command(command)
    with pytest.raises(ValueError):
        asyncio.run(diary[1].execute(command))


def test_receipts_and_predicate_are_shared(diary):
    path, _ = diary
    service = ConversationService(path, None, 1, clock=lambda: NOW)
    assert service.apply_command('owner', '/diary', 'same') is True
    assert service.apply_command('owner', '/diary 2026-12-24', 'same') is False
    with closing(connect(path)) as con:
        assert con.execute('SELECT commands FROM daily_metrics').fetchone()[0] == 1
        assert con.execute('SELECT COUNT(*) FROM messages').fetchone()[0] == 0
    import src.core.conversation as module
    assert module.is_diary_command is is_diary_command


def test_diary_owner_isolation(diary):
    assert '暂无' in asyncio.run(DiaryCommands(diary[0], 'other', clock=lambda: NOW).execute('/diary'))


@pytest.mark.parametrize('mood', ['认真期待', None])
def test_diary_mood_after_title_and_before_body_without_writes(diary, mood):
    path, commands = diary
    with closing(connect(path)) as con, con:
        con.execute("UPDATE diaries SET mood=? WHERE date='2026-12-25'", (mood,))
    before = path.read_bytes()
    mood_line = f'心情：{mood}\n' if mood else ''
    assert asyncio.run(commands.execute('/diary')) == f'2026-12-25 日记\n{mood_line}虚构日记\n来源事件：1、2'
    assert path.read_bytes() == before
