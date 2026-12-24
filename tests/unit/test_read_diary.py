import asyncio
from contextlib import closing
from datetime import datetime, timezone
from unittest.mock import AsyncMock

import pytest
from scripts.demo_tools import DemoJsonLLM, DemoProvider, call

from src.core.metrics import utc_text
from src.core.outbox import OutboxService
from src.core.tooling import build_tool_loop, build_tool_registry
from src.providers.llm import ToolCompletion
from src.storage.db import connect, migrate
from src.tools import ToolContext, ToolError, ToolRegistry
from src.tools.read_diary import build_spec


NOW = datetime(2026, 12, 24, 16, 30, tzinfo=timezone.utc)


@pytest.fixture
def db_path(tmp_path):
    path = tmp_path / 'read-diary.db'
    with closing(connect(path)) as con:
        migrate(con)
        with con:
            con.executemany('INSERT INTO users(qq,created_at) VALUES (?,?)',
                            [('fictional-owner', utc_text(NOW)), ('other', utc_text(NOW))])
            con.executemany('INSERT INTO diaries(user_id,date,content,mood) VALUES (?,?,?,?)', [
                (1, '2026-12-25', '私密虚构日记', '认真期待'),
                (1, '2026-12-24', '旧的虚构日记', None),
                (2, '2026-12-25', '其他用户私密标记', '其他心情'),
            ])
    return path


def registry(path):
    result = ToolRegistry()
    result.register(build_spec(path))
    return result


@pytest.mark.parametrize('args,expected', [
    ({}, '2026-12-25 日记\n心情：认真期待\n私密虚构日记'),
    ({'date': None}, '2026-12-25 日记\n心情：认真期待\n私密虚构日记'),
    ({'date': '2026-12-24'}, '2026-12-24 日记\n旧的虚构日记'),
    ({'date': '2026-12-23'}, '2026-12-23 暂无日记记录。'),
    ({'date': '2026-12-26'}, '不能查看未来日期的日记记录。'),
    ({'date': '20261224'}, '日期格式应为 YYYY-MM-DD。'),
    ({'date': '2026-02-30'}, '日期格式应为 YYYY-MM-DD。'),
    ({'date': '2026-12-24 extra'}, '日期格式应为 YYYY-MM-DD。'),
    ({'date': ''}, '日期格式应为 YYYY-MM-DD。'),
])
@pytest.mark.parametrize('dry_run', [False, True])
def test_read_diary_dates_output_and_byte_identical_database(db_path, args, expected, dry_run):
    tools = registry(db_path)
    parsed = tools.parse_arguments('read_diary', args, is_owner=True)
    before = db_path.read_bytes()
    result = asyncio.run(tools.get('read_diary').handler(
        ToolContext('fictional-owner', True, NOW, dry_run=dry_run), parsed))
    assert result.content == expected
    assert db_path.read_bytes() == before
    assert tools.get('read_diary').owner_only
    assert '日记是私密记录' in tools.get('read_diary').description


@pytest.mark.parametrize('args', [{'date': 20261225}, {'date': True}, {'extra': 'bad'}])
def test_strict_arguments(db_path, args):
    with pytest.raises(ToolError) as exc:
        registry(db_path).parse_arguments('read_diary', args, is_owner=True)
    assert exc.value.code == 'invalid_arguments'


def test_owner_filter_and_readonly_connection(db_path, monkeypatch):
    import src.core.diary_commands as module
    real_connect = module.sqlite3.connect
    calls = []
    def readonly(*args, **kwargs):
        calls.append((args, kwargs))
        assert args[0].endswith('?mode=ro') and kwargs == {'uri': True}
        return real_connect(*args, **kwargs)
    monkeypatch.setattr(module.sqlite3, 'connect', readonly)
    tools = registry(db_path)
    async def run():
        for user, expected in [('other', '其他用户私密标记'), ('missing-owner', '暂无日记记录')]:
            output = await tools.get('read_diary').handler(ToolContext(user, True, NOW),
                tools.parse_arguments('read_diary', {}, is_owner=True))
            assert expected in output.content
            assert '私密虚构日记' not in output.content
    before = db_path.read_bytes()
    asyncio.run(run())
    assert len(calls) == 2 and db_path.read_bytes() == before


def test_registered_read_diary_denied_for_nonowner(db_path):
    tools = build_tool_registry(db_path, outbox=OutboxService(db_path, AsyncMock()), json_llm=DemoJsonLLM())
    assert 'read_diary' in [entry['function']['name'] for entry in tools.schemas_for_model(is_owner=True)]
    assert tools.schemas_for_model(is_owner=False) == []
    with pytest.raises(ToolError) as exc:
        tools.resolve('read_diary', is_owner=False)
    assert exc.value.code == 'permission_denied'


@pytest.mark.parametrize('owner', [True, False])
def test_tool_loop_audits_read_but_never_emits_events_or_messages(db_path, owner):
    provider = DemoProvider([call('read_diary', {}), ToolCompletion('完成', ())])
    loop = build_tool_loop(db_path, outbox=OutboxService(db_path, AsyncMock()),
                          json_llm=DemoJsonLLM(), provider=provider, clock=lambda: NOW)
    assert asyncio.run(loop.run([], ToolContext('fictional-owner', owner, NOW))) == '完成'
    with closing(connect(db_path)) as con:
        row = con.execute('SELECT status,result FROM tool_calls').fetchone()
        assert row['status'] == ('success' if owner else 'denied')
        if owner:
            assert row['result'] == '2026-12-25 日记\n心情：认真期待\n私密虚构日记'
        else:
            assert '私密虚构日记' not in (row['result'] or '')
        for table in ('messages', 'daily_events', 'daily_metrics', 'outbox'):
            assert con.execute(f'SELECT COUNT(*) FROM {table}').fetchone()[0] == 0
        assert con.execute('SELECT COUNT(*) FROM diaries').fetchone()[0] == 3
