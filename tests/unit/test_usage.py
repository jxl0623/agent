import asyncio
import sqlite3
from contextlib import closing
from datetime import date, datetime, timezone
from pathlib import Path
from types import SimpleNamespace

import pytest
from pydantic import BaseModel

from scripts import usage_report
from src.core.usage import (
    USAGE_KINDS, UsageRecorder, UsageService, response_tokens,
)
from src.llm.client import LLMClient
from src.providers.llm import JsonLLMProvider, OpenAIToolProvider
from src.providers.vision import VisionProvider
from src.storage.db import LATEST_VERSION, MIGRATIONS, connect, load_sqlite_vec, migrate


class Payload(BaseModel):
    value: int


class SequenceCompletions:
    def __init__(self, *effects):
        self.effects = list(effects)
        self.calls = []

    async def create(self, **kwargs):
        self.calls.append(kwargs)
        effect = self.effects.pop(0)
        if isinstance(effect, BaseException):
            raise effect
        return effect


class FakeClient:
    def __init__(self, completions):
        self.chat = SimpleNamespace(completions=completions)

    def with_options(self, **kwargs):
        return self


def response(content, prompt=3, completion=2, total=None, *, tool_calls=()):
    usage = SimpleNamespace(prompt_tokens=prompt, completion_tokens=completion)
    if total is not None:
        usage.total_tokens = total
    message = SimpleNamespace(content=content, tool_calls=tool_calls)
    choice = SimpleNamespace(message=message, finish_reason='stop')
    return SimpleNamespace(usage=usage, choices=[choice])


def rows(path):
    with closing(sqlite3.connect(path)) as con:
        con.row_factory = sqlite3.Row
        return [dict(row) for row in con.execute('SELECT * FROM llm_usage ORDER BY id')]


def apply_through(con, version):
    for number in range(1, version + 1):
        if number == 9:
            load_sqlite_vec(con)
        con.executescript(MIGRATIONS[number].read_text(encoding='utf-8'))
        con.execute('INSERT INTO schema_version(version,applied_at) VALUES (?,?)', (number, 't'))
    con.commit()


def test_v12_to_v13_and_v1_to_v13_migrations_preserve_data_and_are_repeatable(tmp_path):
    path = tmp_path / 'v12.db'
    with closing(connect(path)) as con, con:
        apply_through(con, 12)
        con.execute("INSERT INTO users(qq,created_at) VALUES ('owner','t')")
        con.commit()
        assert migrate(con) == LATEST_VERSION == 14
        assert migrate(con) == LATEST_VERSION
        assert con.execute('SELECT qq FROM users').fetchone()[0] == 'owner'
        assert con.execute(
            "SELECT name FROM sqlite_master WHERE type='index' AND name='llm_usage_date_kind'"
        ).fetchone() is not None
    backups = list(tmp_path.glob('v12.db.*.bak'))
    assert len(backups) == 1
    with closing(sqlite3.connect(backups[0])) as backup, backup:
        assert backup.execute('SELECT MAX(version) FROM schema_version').fetchone()[0] == 12
        assert backup.execute(
            "SELECT name FROM sqlite_master WHERE name='llm_usage'"
        ).fetchone() is None

    v1 = tmp_path / 'v1.db'
    with closing(connect(v1)) as con, con:
        apply_through(con, 1)
        assert migrate(con) == LATEST_VERSION
        assert con.execute('SELECT COUNT(*) FROM llm_usage').fetchone()[0] == 0


def test_response_tokens_accepts_only_non_negative_ints_and_derives_total():
    assert response_tokens(response('ok', 4, 6)) == (4, 6, 10)
    assert response_tokens(SimpleNamespace(usage=SimpleNamespace(
        prompt_tokens=True, completion_tokens=-1, total_tokens=3.5,
    ))) == (None, None, None)
    assert response_tokens(SimpleNamespace()) == (None, None, None)


def test_usage_recorder_records_all_kinds_and_shanghai_date_boundary(tmp_path):
    path = tmp_path / 'usage.db'
    with closing(connect(path)) as con, con:
        migrate(con)
    recorder = UsageRecorder(
        path, clock=lambda: datetime(2026, 12, 20, 16, 5, tzinfo=timezone.utc),
    )
    for kind in USAGE_KINDS:
        assert recorder.record(
            kind, model='offline-model', prompt_tokens=2, completion_tokens=3,
            total_tokens=5, latency_ms=12.5, task='nightly' if kind == 'json' else None,
        )
    saved = rows(path)
    assert {row['kind'] for row in saved} == set(USAGE_KINDS)
    assert {row['date'] for row in saved} == {'2026-12-21'}
    assert {row['ts'] for row in saved} == {'2026-12-20T16:05:00.000000Z'}
    assert [row['task'] for row in saved if row['kind'] == 'json'] == ['nightly']
    assert all(row['model'] == 'offline-model' for row in saved)


def test_usage_recorder_missing_tokens_and_invalid_or_unavailable_database_are_best_effort(tmp_path):
    path = tmp_path / 'usage.db'
    with closing(connect(path)) as con, con:
        migrate(con)
    recorder = UsageRecorder(path)
    assert recorder.record('chat', model='model')
    saved = rows(path)[0]
    assert saved['prompt_tokens'] is saved['completion_tokens'] is saved['total_tokens'] is None

    before = path.read_bytes()
    invalid = [
        ('bad', {'model': 'model'}),
        ('chat', {'model': ''}),
        ('json', {'model': 'model', 'task': ''}),
        ('chat', {'model': 'model', 'prompt_tokens': True}),
        ('chat', {'model': 'model', 'latency_ms': float('inf')}),
    ]
    for kind, kwargs in invalid:
        assert recorder.record(kind, **kwargs) is False
    assert path.read_bytes() == before
    assert UsageRecorder(tmp_path / 'unmigrated.db').record('chat', model='model') is False
    assert UsageRecorder(tmp_path).record('chat', model='model') is False


def test_usage_service_for_day_and_recent_include_zero_days_and_null_tokens(tmp_path):
    path = tmp_path / 'service.db'
    with closing(connect(path)) as con, con:
        migrate(con)
        con.executemany(
            'INSERT INTO llm_usage(ts,date,kind,task,model,prompt_tokens,completion_tokens,total_tokens,latency_ms) '
            'VALUES (?,?,?,?,?,?,?,?,?)',
            [
                ('t', '2026-12-19', 'chat', None, 'm', None, 2, None, None),
                ('t', '2026-12-19', 'json', 'task', 'm', 3, 4, 7, 10.0),
                ('t', '2026-12-19', 'json', 'task', 'm', 5, 6, 11, 30.0),
            ],
        )
    service = UsageService(path)
    day = service.for_day(date(2026, 12, 19))
    assert day.totals.calls == 3
    assert (day.totals.prompt_tokens, day.totals.completion_tokens, day.totals.total_tokens) == (8, 12, 18)
    assert day.totals.avg_latency_ms == 20.0
    assert [kind for kind, _ in day.kinds] == ['chat', 'json']
    assert day.kinds[0][1].avg_latency_ms is None
    recent = service.recent(end_day=date(2026, 12, 20), days=3)
    assert [item.date for item in recent] == [date(2026, 12, 18), date(2026, 12, 19), date(2026, 12, 20)]
    assert [item.totals.calls for item in recent] == [0, 3, 0]
    with pytest.raises(ValueError):
        service.for_day(datetime(2026, 12, 19, tzinfo=timezone.utc))
    for days in (True, 0, 367):
        with pytest.raises(ValueError):
            service.recent(end_day=date(2026, 12, 20), days=days)


def test_llm_client_and_tool_provider_record_usage_without_changing_results(tmp_path):
    async def run():
        path = tmp_path / 'providers.db'
        with closing(connect(path)) as con, con:
            migrate(con)
        usage = UsageRecorder(path)
        chat = LLMClient.__new__(LLMClient)
        chat.client = FakeClient(SequenceCompletions(response('chat-ok', 7, 8)))
        chat.model, chat.temperature, chat.max_tokens, chat.usage = 'chat-model', 0.2, 50, usage
        assert await chat.chat([{'role': 'user', 'content': 'x'}]) == 'chat-ok'

        tool_response = response('tool-ok', 9, 1)
        tool = OpenAIToolProvider(FakeClient(SequenceCompletions(tool_response)), 'tool-model', usage=usage)
        result = await tool.complete([], [])
        assert result.content == 'tool-ok'
        saved = rows(path)
        assert [(row['kind'], row['model'], row['total_tokens']) for row in saved] == [
            ('chat', 'chat-model', 15), ('tool_chat', 'tool-model', 10),
        ]

    asyncio.run(run())


def test_json_and_vision_repair_attempts_each_record_a_response(tmp_path):
    async def run():
        path = tmp_path / 'repairs.db'
        with closing(connect(path)) as con, con:
            migrate(con)
        usage = UsageRecorder(path)
        json_provider = JsonLLMProvider(FakeClient(SequenceCompletions(
            response('{"bad":1}', 1, 2), response('{"value":7}', 3, 4),
        )), 'json-model', usage=usage)
        assert (await json_provider.json_call('daily-test', 'input', Payload, 50)).value == 7

        invalid = '{"caption":"English","key_points":["x"]}'
        valid = '{"caption":"中文描述","key_points":["有效要点"],"ocr_text":null}'
        vision = VisionProvider(FakeClient(SequenceCompletions(
            response(invalid, 5, 6), response(valid, 7, 8),
        )), 'vision-model', usage=usage)
        output = await vision.describe(b'image', 'image/png', 'describe')
        assert output.caption == '中文描述'
        saved = rows(path)
        assert [(row['kind'], row['task'], row['total_tokens']) for row in saved] == [
            ('json', 'daily-test', 3), ('json', 'daily-test', 7),
            ('vision', None, 11), ('vision', None, 15),
        ]

    asyncio.run(run())


def test_bad_usage_recorder_never_changes_provider_success(tmp_path):
    async def run():
        bad = UsageRecorder(tmp_path / 'missing-parent' / 'bad.db')
        provider = JsonLLMProvider(
            FakeClient(SequenceCompletions(response('{"value":1}'))), 'model', usage=bad,
        )
        assert (await provider.json_call('task', 'input', Payload, 10)).value == 1
        vision = VisionProvider(
            FakeClient(SequenceCompletions(response(
                '{"caption":"中文","key_points":["要点"],"ocr_text":null}'
            ))), 'model', usage=bad,
        )
        assert (await vision.describe(b'x', 'image/png', 'p')).caption == '中文'

    asyncio.run(run())


def test_usage_report_is_read_only_and_prints_stable_totals(tmp_path, capsys):
    path = tmp_path / 'report.db'
    with closing(connect(path)) as con, con:
        migrate(con)
        con.execute(
            "INSERT INTO llm_usage(ts,date,kind,model,prompt_tokens,completion_tokens,total_tokens,latency_ms) "
            "VALUES ('t','2026-12-20','chat','m',2,3,5,10)"
        )
    before = path.read_bytes()
    assert usage_report.main([
        '--db', str(path), '--days', '2', '--end-date', '2026-12-20',
    ]) == 0
    output = capsys.readouterr().out
    assert '2026-12-20 calls=1 prompt=2 completion=3 total=5' in output
    assert 'chat calls=1' in output
    assert 'TOTAL calls=1' in output
    assert path.read_bytes() == before


@pytest.mark.parametrize('argv', [[], ['--db', 'missing.db'], ['--days', '0']])
def test_usage_report_rejects_missing_invalid_or_unmigrated_inputs(tmp_path, argv):
    if argv == ['--days', '0']:
        argv = ['--db', str(tmp_path / 'missing.db'), '--days', '0']
    with pytest.raises(SystemExit):
        usage_report.main(argv)
    unmigrated = tmp_path / 'old.db'
    sqlite3.connect(unmigrated).close()
    with pytest.raises(SystemExit):
        usage_report.main(['--db', str(unmigrated)])

@pytest.mark.parametrize('kind', ['chat', 'tool_chat', 'json', 'vision'])
@pytest.mark.parametrize('mode', ['unmigrated', 'raising', 'absent'])
def test_all_providers_isolate_recording_failure_or_absent_recorder(tmp_path, kind, mode):
    class RaisingRecorder:
        def record(self, *args, **kwargs):
            raise RuntimeError('recording-private-marker')

    async def run():
        bad_path = tmp_path / 'does-not-exist.db'
        usage = (
            UsageRecorder(bad_path) if mode == 'unmigrated'
            else RaisingRecorder() if mode == 'raising' else None
        )
        if kind == 'chat':
            provider = LLMClient.__new__(LLMClient)
            provider.client = FakeClient(SequenceCompletions(response('ok')))
            provider.model, provider.temperature, provider.max_tokens = 'm', 0.2, 20
            provider.usage = usage
            assert await provider.chat([]) == 'ok'
        elif kind == 'tool_chat':
            provider = OpenAIToolProvider(FakeClient(SequenceCompletions(response('ok'))), 'm', usage=usage)
            assert (await provider.complete([], [])).content == 'ok'
        elif kind == 'json':
            provider = JsonLLMProvider(FakeClient(SequenceCompletions(response('{"value":1}'))), 'm', usage=usage)
            assert (await provider.json_call('task', 'input', Payload, 20)).value == 1
        else:
            provider = VisionProvider(FakeClient(SequenceCompletions(response(
                '{"caption":"中文","key_points":["要点"]}'
            ))), 'm', usage=usage)
            assert (await provider.describe(b'x', 'image/png', 'input')).caption == '中文'
        assert not bad_path.exists()

    asyncio.run(run())


@pytest.mark.parametrize('kind', ['chat', 'tool_chat', 'json', 'vision'])
def test_api_error_does_not_record_usage(tmp_path, kind):
    from src.llm.client import LLMError
    from src.providers.llm import ToolProviderError
    from src.providers.vision import VisionError

    async def run():
        path = tmp_path / 'api-error.db'
        with closing(connect(path)) as con:
            migrate(con)
        usage = UsageRecorder(path)
        client = FakeClient(SequenceCompletions(TimeoutError('offline-marker')))
        if kind == 'chat':
            provider = LLMClient.__new__(LLMClient)
            provider.client = client
            provider.model, provider.temperature, provider.max_tokens, provider.usage = 'm', 0.2, 20, usage
            with pytest.raises(LLMError):
                await provider.chat([])
        elif kind == 'tool_chat':
            provider = OpenAIToolProvider(client, 'm', usage=usage)
            with pytest.raises(ToolProviderError):
                await provider.complete([], [])
        elif kind == 'json':
            provider = JsonLLMProvider(client, 'm', usage=usage)
            with pytest.raises(TimeoutError):
                await provider.json_call('task', 'input', Payload, 20)
        else:
            provider = VisionProvider(client, 'm', usage=usage)
            with pytest.raises(VisionError):
                await provider.describe(b'x', 'image/png', 'input')
        assert rows(path) == []

    asyncio.run(run())


def test_json_rejected_responses_are_counted_and_latency_is_per_request(tmp_path, monkeypatch):
    import src.providers.llm as provider_module
    from src.providers.llm import StructuredOutputError

    async def run():
        path = tmp_path / 'invalid-output.db'
        with closing(connect(path)) as con:
            migrate(con)
        ticks = iter([1.0, 1.025, 2.0, 2.05])
        monkeypatch.setattr(provider_module, 'time', SimpleNamespace(perf_counter=lambda: next(ticks)))
        provider = JsonLLMProvider(FakeClient(SequenceCompletions(
            response('invalid-one'), response('invalid-two'),
        )), 'm', usage=UsageRecorder(path))
        with pytest.raises(StructuredOutputError):
            await provider.json_call('nightly', 'input', Payload, 20)
        saved = rows(path)
        assert [row['latency_ms'] for row in saved] == pytest.approx([25.0, 50.0])
        assert all(row['task'] == 'nightly' for row in saved)
        assert 'invalid-one' not in str(saved)

    asyncio.run(run())


def test_vision_records_per_request_latency_without_changing_output_totals(tmp_path, monkeypatch):
    import src.providers.vision as provider_module

    async def run():
        path = tmp_path / 'vision-latency.db'
        with closing(connect(path)) as con:
            migrate(con)
        ticks = iter([10.0, 10.02, 11.0, 11.03])
        total_ticks = iter([1.0, 1.5])
        monkeypatch.setattr(provider_module, 'time', SimpleNamespace(
            monotonic=lambda: next(ticks), perf_counter=lambda: next(total_ticks),
        ))
        provider = VisionProvider(FakeClient(SequenceCompletions(
            response('invalid', 1, 2), response('{"caption":"中文","key_points":["要点"]}', 3, 4),
        )), 'm', usage=UsageRecorder(path))
        output = await provider.describe(b'x', 'image/png', 'input')
        assert output.latency_ms == pytest.approx(500.0)
        assert (output.prompt_tokens, output.completion_tokens) == (4, 6)
        assert [row['latency_ms'] for row in rows(path)] == pytest.approx([20.0, 30.0])

    asyncio.run(run())


def test_response_tokens_handles_raising_properties_independently():
    class Usage:
        prompt_tokens = 5
        total_tokens = None

        @property
        def completion_tokens(self):
            raise RuntimeError('private-property-marker')

    assert response_tokens(SimpleNamespace(usage=Usage())) == (5, None, None)
    assert response_tokens(response('ok', False, 2)) == (None, 2, None)
    assert response_tokens(response('ok', 2, 3, 8)) == (2, 3, 8)


@pytest.mark.parametrize('kwargs', [
    {'model': None}, {'model': ' '}, {'task': False}, {'task': ' '},
    {'prompt_tokens': -1}, {'completion_tokens': 1.5}, {'total_tokens': True},
    {'latency_ms': -1.0}, {'latency_ms': float('nan')}, {'latency_ms': True},
])
def test_recorder_invalid_values_never_write(tmp_path, caplog, kwargs):
    path = tmp_path / 'invalid.db'
    with closing(connect(path)) as con:
        migrate(con)
    arguments = {'model': 'synthetic-model', **kwargs}
    assert UsageRecorder(path).record('json', **arguments) is False
    assert rows(path) == []
    assert 'ValueError' in caplog.text
    assert 'synthetic-model' not in caplog.text


def test_recorder_bad_clock_and_unmigrated_database_do_not_write(tmp_path):
    path = tmp_path / 'unmigrated.db'
    sqlite3.connect(path).close()
    assert UsageRecorder(path).record('chat', model='m') is False
    with closing(sqlite3.connect(path)) as con, con:
        assert con.execute('SELECT name FROM sqlite_master').fetchall() == []
    migrated = tmp_path / 'migrated.db'
    with closing(connect(migrated)) as con:
        migrate(con)
    assert UsageRecorder(migrated, clock=lambda: datetime(2026, 12, 20)).record('chat', model='m') is False
    assert rows(migrated) == []


def test_usage_service_is_read_only_and_handles_all_null_latency(tmp_path):
    path = tmp_path / 'readonly.db'
    with closing(connect(path)) as con:
        migrate(con)
    recorder = UsageRecorder(path, clock=lambda: datetime(2026, 12, 20, tzinfo=timezone.utc))
    assert recorder.record('chat', model='m')
    before = path.read_bytes()
    service = UsageService(path)
    assert service.for_day(date(2026, 12, 20)).totals.avg_latency_ms is None
    assert service.recent(end_day=date(2026, 12, 20), days=2)[0].totals.calls == 0
    with closing(service._connect()) as con:
        with pytest.raises(sqlite3.OperationalError):
            con.execute('DELETE FROM llm_usage')
    assert path.read_bytes() == before
    for invalid in ('2026-12-20', None, True):
        with pytest.raises(ValueError):
            service.for_day(invalid)
    with pytest.raises(ValueError):
        service.recent(end_day=date.min, days=2)


def test_usage_report_totals_average_only_non_null_latencies(tmp_path, capsys):
    path = tmp_path / 'report-nulls.db'
    with closing(connect(path)) as con, con:
        migrate(con)
        con.executemany(
            'INSERT INTO llm_usage(ts,date,kind,model,latency_ms) VALUES (?,?,?,?,?)',
            [('t', '2026-12-19', 'chat', 'm', 10), ('t', '2026-12-19', 'chat', 'm', None),
             ('t', '2026-12-20', 'json', 'm', 30)],
        )
    assert usage_report.main(['--db', str(path), '--days', '2', '--end-date', '2026-12-20']) == 0
    lines = capsys.readouterr().out.splitlines()
    assert lines[-1] == 'TOTAL calls=3 prompt=0 completion=0 total=0 avg_latency_ms=20.00'


@pytest.mark.parametrize('option', [
    ['--days', '367'], ['--end-date', '20261220'], ['--end-date', '2026-02-30'],
])
def test_usage_report_rejects_invalid_range_and_date(tmp_path, option):
    path = tmp_path / 'valid.db'
    with closing(connect(path)) as con:
        migrate(con)
    with pytest.raises(SystemExit) as exc:
        usage_report.main(['--db', str(path), *option])
    assert exc.value.code != 0


def test_usage_report_rejects_schema_version_gap(tmp_path):
    path = tmp_path / 'gap.db'
    with closing(connect(path)) as con, con:
        migrate(con)
        con.execute('DELETE FROM schema_version WHERE version=12')
    with pytest.raises(SystemExit):
        usage_report.main(['--db', str(path)])
