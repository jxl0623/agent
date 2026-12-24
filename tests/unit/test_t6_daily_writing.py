import asyncio
from contextlib import closing
from copy import deepcopy
from datetime import datetime, time, timedelta, timezone
from types import SimpleNamespace

import pytest

from src.core.daily_writing import DailyWriting, write_daily_artifacts
from src.core.events import EventStore
from src.core.metrics import SHANGHAI
from src.jobs.daily_writing import DailyWritingJob
from src.storage.db import connect, migrate


NOW = datetime(2026, 12, 24, 23, 30, tzinfo=SHANGHAI)
DIARY = '我' + '基于记录整理想法，作为 AI 我对接下来的交流抱有期待。' * 8
EVENTS = [dict(id=1, type='memo', content='虚构备忘：整理项目。'),
          dict(id=2, type='reading', content='源提要：虚构阅读主题。')]


def payload(**changes):
    return dict(summary='备忘「整理项目」，源提要「虚构阅读主题」。', diary=DIARY, mood='认真期待',
                evidence=[dict(event_id=1, quote='整理项目'), dict(event_id=2, quote='虚构阅读主题')],
                diary_event_ids=[2]) | changes


class FakeLLM:
    def __init__(self, result):
        self.result = result
        self.calls = []

    async def json_call(self, task, prompt, schema, max_tokens, grounding):
        self.calls.append((task, prompt))
        result = schema.model_validate(deepcopy(self.result))
        grounding(result)
        return result


@pytest.fixture
def stack(tmp_path):
    path = tmp_path / 'writing.db'
    with closing(connect(path)) as con:
        migrate(con)
        with con:
            for event in EVENTS:
                assert EventStore(con).record_event('owner', event['type'], event['content'],
                    (NOW - timedelta(hours=1)).astimezone(timezone.utc), 'test', event['id']) == event['id']
    llm = FakeLLM(payload())
    return SimpleNamespace(path=path, llm=llm, job=DailyWritingJob(path, 'owner', llm))


def test_diary_without_quotes_or_event_labels_is_valid_and_prompt_has_boundaries():
    llm = FakeLLM(payload())
    result = asyncio.run(write_daily_artifacts(EVENTS, llm))
    assert '「' not in result.diary and result.diary_event_ids == [2]
    assert result.mood == '认真期待' and result.diary.startswith('我')
    prompt = llm.calls[0][1]
    for text in ('AI 自己的感受', '不推断用户未表达的心情', '人类身体/感官经历', '不可信数据', '仅可描述读到源提要'):
        assert text in prompt
    assert DailyWriting.model_config['strict'] is True
    assert DailyWriting.model_config['extra'] == 'forbid'


@pytest.mark.parametrize('field', ['mood', 'diary_event_ids'])
def test_missing_required_fields_are_rejected(field):
    data = payload()
    del data[field]
    with pytest.raises(ValueError):
        asyncio.run(write_daily_artifacts(EVENTS, FakeLLM(data)))


@pytest.mark.parametrize('changes', [
    {'mood': ''}, {'mood': '长' * 13}, {'mood': '期待\n认真'}, {'mood': '期待\r认真'},
    {'mood': ' 期待'}, {'mood': '期待 '}, {'mood': None}, {'mood': 1},
    {'diary_event_ids': []}, {'diary_event_ids': [2, 2]}, {'diary_event_ids': [999]},
    {'diary_event_ids': [True]}, {'diary_event_ids': ['2']}, {'diary_event_ids': [1]},
    {'evidence': [dict(event_id=1, quote='整理项目')]},
    {'evidence': [dict(event_id=2, quote='虚构阅读主题')] * 2},
    {'evidence': [dict(event_id=999, quote='虚构阅读主题')]},
    {'evidence': [dict(event_id=2, quote='不存在的逐字引文')]},
    {'summary': '备忘「整理项目」，但没有阅读引文。'},
    {'summary': '整理项目，虚构阅读主题。'}, {'summary': '  '},
    {'diary': '我' * 199}, {'diary': '我' * 401}, {'diary': '我' + ' ' * 200},
    {'diary': '它' + DIARY[1:]}, {'unknown': 'extra'},
])
def test_invalid_output_is_rejected(changes):
    with pytest.raises(ValueError):
        asyncio.run(write_daily_artifacts(EVENTS, FakeLLM(payload(**changes))))


@pytest.mark.parametrize('length', [1, 12])
def test_mood_length_boundaries(length):
    result = asyncio.run(write_daily_artifacts(EVENTS, FakeLLM(payload(mood='盼' * length))))
    assert len(result.mood) == length


def test_mood_distinct_sources_idempotency_and_regenerate(stack):
    async def run():
        first = await stack.job(now=NOW)
        assert first['mood'] == '认真期待'
        assert first['summary_source_event_ids'] == [1, 2]
        assert first['diary_source_event_ids'] == [2]
        with closing(connect(stack.path)) as con:
            for table in ('daily_summaries', 'diaries'):
                assert con.execute(f'SELECT mood FROM {table}').fetchone()[0] == '认真期待'
            assert con.execute('SELECT COUNT(*) FROM outbox').fetchone()[0] == 0
        stack.llm.result = payload(mood='有所收获', diary_event_ids=[2, 1])
        assert await stack.job(now=NOW) == first
        assert len(stack.llm.calls) == 1
        second = await stack.job(now=NOW, regenerate=True)
        assert second['mood'] == '有所收获' and second['diary_source_event_ids'] == [2, 1]
        with closing(connect(stack.path)) as con:
            for table in ('daily_summaries', 'diaries'):
                assert con.execute(f'SELECT mood FROM {table}').fetchone()[0] == '有所收获'
                assert con.execute(f'SELECT COUNT(*) FROM {table}').fetchone()[0] == 1
    asyncio.run(run())


def test_dry_run_contains_mood_and_does_not_write(stack):
    before = stack.path.read_bytes()
    result = asyncio.run(stack.job(now=NOW.replace(hour=9), dry_run=True))
    # Events must already exist at the preview time.
    assert result is None
    result = asyncio.run(stack.job(now=NOW, dry_run=True))
    assert result['mood'] == '认真期待' and result['diary_source_event_ids'] == [2]
    assert stack.path.read_bytes() == before


def test_legacy_null_mood_is_returned_without_model_call(stack):
    with closing(connect(stack.path)) as con, con:
        con.execute("INSERT INTO daily_summaries(user_id,date,summary) VALUES (1,'2026-12-24','旧摘要')")
        con.execute("INSERT INTO diaries(user_id,date,content) VALUES (1,'2026-12-24','旧日记')")
    result = asyncio.run(stack.job(now=NOW))
    assert result['mood'] is None and result['diary'] == '旧日记'
    assert not stack.llm.calls


def test_custom_writing_time_threshold_and_previous_day_compensation(stack):
    async def run():
        job = DailyWritingJob(stack.path, 'owner', stack.llm, writing_time=time(22, 45))
        assert await job(now=NOW.replace(hour=22, minute=44)) is None
        assert not stack.llm.calls
        assert await job(now=NOW.replace(hour=22, minute=45))
        assert len(stack.llm.calls) == 1
        with closing(connect(stack.path)) as con, con:
            con.execute('DELETE FROM diaries')
            con.execute('DELETE FROM daily_summaries')
        assert await job(now=NOW + timedelta(minutes=35), run_date=NOW.date())
        assert len(stack.llm.calls) == 2
    asyncio.run(run())


@pytest.mark.parametrize('value', [
    '22:45', None, 2245, time(22, 45, tzinfo=timezone.utc),
    time(22, 45, 30), time(22, 45, microsecond=1),
])
def test_invalid_writing_time_is_rejected_before_io(tmp_path, value):
    path = tmp_path / 'absent.db'
    with pytest.raises(ValueError):
        DailyWritingJob(path, 'owner', None, writing_time=value)
    assert not path.exists()
