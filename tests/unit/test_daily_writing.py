import asyncio
from contextlib import closing
from datetime import timedelta, timezone
import json
import sqlite3

from openai import InternalServerError
import pytest
from test_bedtime import NOW, review_stack, rows
from test_bot_handlers import bot_module

from src.core.memory import MemoryStore
from src.core.scheduler import SchedulerService
from src.jobs.daily_writing import DailyWritingJob
from src.providers.llm import StructuredOutputError
from src.storage.db import LATEST_VERSION, MIGRATIONS, connect, migrate


NIGHT = NOW.replace(hour=23, minute=30)
QUOTE = '本地协议验收记录 0：今天阅读了测试材料。'
DIARY = (
    '我是 AI 助手，今天只依据已经保存的记录整理这篇日记，不把材料中的经历当成自己的身体经历。'
    f'在本地协议验收中，我看到的原始记录是：「{QUOTE}」。'
    '我将这条文字保留为今天整理的依据，它能够说明记录中出现了什么，却不能证明未被记录的细节。'
    '对我来说，把引文和自己的叙述区分开很重要；没有依据的地点、人物和情绪，我都不应替任何人补写。'
    '我也不会把新闻里的事情写成用户或我亲自经历的事情。这次整理只保留文字中明确表达的内容，'
    '至于阅读后的感受、后续安排以及其他没有说明的信息，我暂时不作判断，留待今后的实际交流。'
)


def writing(**changes):
    return {'summary': f'当天记录原文：「{QUOTE}」。', 'diary': DIARY,
            'mood': '认真期待', 'diary_event_ids': [1],
            'evidence': [{'event_id': 1, 'quote': QUOTE}], **changes}


def invoke(job, **kwargs):
    return job(now=NIGHT, **kwargs)


def test_daily_writing_saves_pair_with_real_owner_sources_and_no_delivery(tmp_path):
    async def run():
        async with review_stack(tmp_path, responses=[writing()]) as (review, box, requests, received, state, ids):
            job = DailyWritingJob(box.db_path, 'owner', review.llm)
            result = await invoke(job)
            assert result['diary'] == DIARY and 200 <= len(DIARY) <= 400
            assert result['summary_source_event_ids'] == result['diary_source_event_ids'] == [1]
            assert len(requests) == 1 and not received
            assert rows(box.db_path, 'outbox') == []
            assert rows(box.db_path, 'diaries')[0]['date'] == '2026-11-28'
            assert rows(box.db_path, 'daily_summaries')[0]['summary'] == result['summary']
            assert json.loads(rows(box.db_path, 'diaries')[0]['source_event_ids']) == [1]
            prompt = requests[0]['messages'][1]['content']
            assert '另一个用户' not in prompt and '亲身经历' in prompt
            assert await invoke(DailyWritingJob(box.db_path, 'owner', review.llm)) == result
            assert len(requests) == 1
    asyncio.run(run())


@pytest.mark.parametrize('count', [0])
def test_empty_day_does_not_call_model_or_write_artifacts(tmp_path, count):
    async def run():
        async with review_stack(tmp_path, count=count, responses=[writing()]) as (review, box, requests, received, state, ids):
            assert await invoke(DailyWritingJob(box.db_path, 'owner', review.llm)) is None
            assert not requests and not received
            assert not rows(box.db_path, 'diaries') and not rows(box.db_path, 'daily_summaries')
    asyncio.run(run())


def test_one_event_is_enough_for_daily_writing(tmp_path):
    async def run():
        async with review_stack(tmp_path, count=1, responses=[writing()]) as (review, box, requests, received, state, ids):
            assert await invoke(DailyWritingJob(box.db_path, 'owner', review.llm))
            assert len(requests) == 1
    asyncio.run(run())


def test_dry_run_any_time_leaves_database_unchanged(tmp_path):
    async def run():
        async with review_stack(tmp_path, responses=[writing()]) as (review, box, requests, received, state, ids):
            with closing(connect(box.db_path)) as con:
                before = list(con.iterdump())
            result = await DailyWritingJob(box.db_path, 'owner', review.llm)(now=NOW, dry_run=True)
            assert result['diary'] == DIARY and len(requests) == 1 and not received
            with closing(connect(box.db_path)) as con:
                assert list(con.iterdump()) == before
    asyncio.run(run())


def test_before_night_skips_without_model_call(tmp_path):
    async def run():
        async with review_stack(tmp_path, responses=[writing()]) as (review, box, requests, received, state, ids):
            assert await DailyWritingJob(box.db_path, 'owner', review.llm)(now=NOW) is None
            assert not requests
    asyncio.run(run())


@pytest.mark.parametrize('changes', [
    {'diary': '我' * 199}, {'diary': '我' * 401},
    {'diary': ' ' * 210 + '我'}, {'diary': DIARY.replace('我是', '它是', 1)},
    {'summary': '  '}, {'summary': '没有引用的摘要'},
    {'diary_event_ids': [9999]},
    {'evidence': []}, {'evidence': [{'event_id': 9999, 'quote': QUOTE}]},
    {'evidence': [{'event_id': 4, 'quote': QUOTE}]},
    {'evidence': [{'event_id': True, 'quote': QUOTE}]},
    {'evidence': [{'event_id': '1', 'quote': QUOTE}]},
    {'evidence': [{'event_id': 1, 'quote': '未记录的经历'}]},
    {'evidence': [{'event_id': 1, 'quote': QUOTE}] * 2},
    {'evidence': [{'event_id': 1, 'quote': ' '}]},
    {'mood': '长' * 13},
])
def test_invalid_writing_fails_after_one_repair_without_partial_rows(tmp_path, changes):
    async def run():
        async with review_stack(tmp_path, responses=[writing(**changes)]) as (review, box, requests, received, state, ids):
            with pytest.raises(StructuredOutputError):
                await invoke(DailyWritingJob(box.db_path, 'owner', review.llm))
            assert len(requests) == 2 and not received
            assert not rows(box.db_path, 'diaries') and not rows(box.db_path, 'daily_summaries')
    asyncio.run(run())


def test_single_repair_can_succeed(tmp_path):
    async def run():
        async with review_stack(tmp_path, responses=['not json', writing()]) as (review, box, requests, received, state, ids):
            assert await invoke(DailyWritingJob(box.db_path, 'owner', review.llm))
            assert len(requests) == 2
    asyncio.run(run())


def test_model_error_propagates_and_failed_job_can_retry(tmp_path):
    async def run():
        async with review_stack(tmp_path, responses=[writing()]) as (review, box, requests, received, state, ids):
            job = DailyWritingJob(box.db_path, 'owner', review.llm)
            scheduler = SchedulerService(box.db_path, clock=lambda: NIGHT)
            state['status'] = 503
            with pytest.raises(InternalServerError):
                await scheduler.run_job('daily_writing', job, NIGHT.date(), now=NIGHT)
            assert rows(box.db_path, 'job_runs')[0]['status'] == 'failed'
            assert not rows(box.db_path, 'diaries')
            state['status'] = 200
            assert await scheduler.run_job('daily_writing', job, NIGHT.date(), now=NIGHT)
            assert not await scheduler.run_job('daily_writing', job, NIGHT.date(), now=NIGHT)
            assert len(requests) == 2 and not received
    asyncio.run(run())


def test_failed_diary_insert_rolls_back_summary(tmp_path):
    async def run():
        async with review_stack(tmp_path, responses=[writing()]) as (review, box, requests, received, state, ids):
            with closing(connect(box.db_path)) as con:
                con.execute("CREATE TRIGGER reject_diary BEFORE INSERT ON diaries BEGIN SELECT RAISE(ABORT,'reject diary'); END")
            with pytest.raises(sqlite3.IntegrityError, match='reject diary'):
                await invoke(DailyWritingJob(box.db_path, 'owner', review.llm))
            assert not rows(box.db_path, 'diaries') and not rows(box.db_path, 'daily_summaries')
    asyncio.run(run())


def test_partial_legacy_artifact_is_not_overwritten_without_regenerate(tmp_path):
    async def run():
        async with review_stack(tmp_path, responses=[writing()]) as (review, box, requests, received, state, ids):
            with closing(connect(box.db_path)) as con, con:
                con.execute("INSERT INTO diaries(user_id,date,content) VALUES (1,'2026-11-28','历史原文')")
            job = DailyWritingJob(box.db_path, 'owner', review.llm)
            result = await invoke(job)
            assert result['diary'] == '历史原文' and result['diary_source_event_ids'] is None
            assert result['summary_source_event_ids'] == [1]
            assert await invoke(job) == result and len(requests) == 1
            assert (await invoke(job, regenerate=True))['diary'] == DIARY
            assert len(requests) == 2 and len(rows(box.db_path, 'diaries')) == 1
    asyncio.run(run())


def test_previous_day_explicit_run_keeps_original_day_after_midnight(tmp_path):
    async def run():
        async with review_stack(tmp_path, responses=[writing()]) as (review, box, requests, received, state, ids):
            tomorrow = NIGHT + timedelta(hours=1)
            with closing(connect(box.db_path)) as con:
                MemoryStore(con).record_event('owner', 'memo', '次日记录不可进入昨日总结', tomorrow.astimezone(timezone.utc), 'memo', 99)
            result = await DailyWritingJob(box.db_path, 'owner', review.llm)(now=tomorrow, run_date=NIGHT.date())
            assert result and '次日记录' not in requests[0]['messages'][1]['content']
            assert rows(box.db_path, 'diaries')[0]['date'] == '2026-11-28'
    asyncio.run(run())


def test_future_legacy_and_other_day_events_are_not_evidence(tmp_path):
    async def run():
        async with review_stack(tmp_path, count=0, responses=[writing()]) as (review, box, requests, received, state, ids):
            with closing(connect(box.db_path)) as con:
                memory = MemoryStore(con)
                memory.record_event('owner', 'memo', '同日未来', (NIGHT + timedelta(minutes=1)).astimezone(timezone.utc), 'memo', 1)
                memory.record_event('owner', 'memo', '昨日', (NIGHT - timedelta(days=1)).astimezone(timezone.utc), 'memo', 2)
                with con:
                    con.execute("INSERT INTO daily_events(user_id,date,type,content) SELECT id,'2026-11-28','memo','未知时间' FROM users WHERE qq='owner'")
            assert await invoke(DailyWritingJob(box.db_path, 'owner', review.llm)) is None
            assert not requests
    asyncio.run(run())


def test_nightly_job_registers_without_outbox_or_network(tmp_path, bot_module):
    async def run():
        async with review_stack(tmp_path, responses=[writing()]) as (review, box, requests, received, state, ids):
            bot_module.scheduler_service = SchedulerService(box.db_path, clock=lambda: NIGHT)
            bot_module.daily_writing_job = DailyWritingJob(box.db_path, 'owner', review.llm)
            await bot_module.on_startup()
            try:
                scheduled = bot_module.scheduler_service.scheduler.get_jobs()
                assert [item.id for item in scheduled] == ['daily_writing']
                trigger = scheduled[0].trigger
                assert str(trigger.timezone) == 'Asia/Shanghai'
                assert trigger.jitter is None
                assert '23' in str(trigger) and '30' in str(trigger)
                assert '业务调度：已启用' in bot_module.scheduled_status()
                assert 'outbox：未启用' in bot_module.scheduled_status()
                assert '下次日记/日总结：' in bot_module.scheduled_status()
                assert not requests and not received
            finally:
                await bot_module.scheduler_service.shutdown()
    asyncio.run(run())


@pytest.mark.parametrize('old_version', [1, 2, 3, 4])
def test_writing_migration_preserves_legacy_and_backs_up(tmp_path, old_version):
    path = tmp_path / 'legacy.db'
    with closing(connect(path)) as con:
        for version in range(1, old_version + 1):
            con.executescript(MIGRATIONS[version].read_text(encoding='utf-8'))
            con.execute('INSERT INTO schema_version VALUES (?,?)', (version, NIGHT.isoformat()))
            con.commit()
        with con:
            con.execute("INSERT INTO users(qq,created_at) VALUES ('owner','t')")
            con.execute("INSERT INTO diaries(user_id,date,content,mood) VALUES (1,'2026-11-28','旧日记','旧心情')")
            con.execute("INSERT INTO daily_summaries(user_id,date,summary) VALUES (1,'2026-11-28','旧总结')")
        assert migrate(con) == LATEST_VERSION
        assert migrate(con) == LATEST_VERSION
        assert tuple(con.execute('SELECT content,mood,source_event_ids FROM diaries').fetchone()) == ('旧日记', '旧心情', None)
        assert tuple(con.execute('SELECT summary,source_event_ids FROM daily_summaries').fetchone()) == ('旧总结', None)
        assert con.execute('PRAGMA foreign_key_check').fetchall() == []
        for table, column in [('diaries', 'content'), ('daily_summaries', 'summary')]:
            with pytest.raises(sqlite3.IntegrityError):
                with con:
                    con.execute(f"INSERT INTO {table}(user_id,date,{column}) VALUES (1,'2026-11-28','重复')")
    backups = list(tmp_path.glob('legacy.db.*.bak'))
    assert len(backups) == 1
    with closing(sqlite3.connect(backups[0])) as backup:
        assert backup.execute('SELECT max(version) FROM schema_version').fetchone()[0] == old_version
        assert backup.execute('SELECT content FROM diaries').fetchone()[0] == '旧日记'
        assert 'source_event_ids' not in {row[1] for row in backup.execute('PRAGMA table_info(diaries)')}


@pytest.mark.parametrize('table,column', [('diaries', 'content'), ('daily_summaries', 'summary')])
def test_duplicate_legacy_days_fail_migration_without_data_loss(tmp_path, table, column):
    path = tmp_path / 'duplicate.db'
    with closing(connect(path)) as con:
        for version in range(1, 5):
            con.executescript(MIGRATIONS[version].read_text(encoding='utf-8'))
            con.execute('INSERT INTO schema_version VALUES (?,?)', (version, NIGHT.isoformat()))
            con.commit()
        with con:
            con.execute("INSERT INTO users(qq,created_at) VALUES ('owner','t')")
            con.executemany(f"INSERT INTO {table}(user_id,date,{column}) VALUES (1,'2026-11-28',?)", [('one',), ('two',)])
        with pytest.raises(sqlite3.IntegrityError):
            migrate(con)
        assert not con.in_transaction
        assert con.execute('SELECT max(version) FROM schema_version').fetchone()[0] == 4
        assert con.execute(f'SELECT count(*) FROM {table}').fetchone()[0] == 2
        for artifact in ['diaries', 'daily_summaries']:
            assert 'source_event_ids' not in {row[1] for row in con.execute(f'PRAGMA table_info({artifact})')}
    assert len(list(tmp_path.glob('duplicate.db.*.bak'))) == 1

@pytest.mark.parametrize('length', [200, 400])
def test_exact_diary_length_boundaries(tmp_path, length):
    async def run():
        quote = '今天阅读了测试材料。'
        body = '我' + f'「{quote}」'
        body += '。' * (length - len(body))
        async with review_stack(tmp_path, responses=[writing(diary=body, summary=f'记录「{quote}」', evidence=[{'event_id': 1, 'quote': quote}])]) as (review, box, requests, received, state, ids):
            result = await invoke(DailyWritingJob(box.db_path, 'owner', review.llm))
            assert len(result['diary']) == length
    asyncio.run(run())


def test_unquoted_evidence_is_rejected(tmp_path):
    async def run():
        async with review_stack(tmp_path, responses=[writing(summary=QUOTE)]) as (review, box, requests, received, state, ids):
            with pytest.raises(StructuredOutputError):
                await invoke(DailyWritingJob(box.db_path, 'owner', review.llm))
            assert len(requests) == 2
    asyncio.run(run())


def test_simultaneous_runs_keep_one_pair_and_return_saved_text(tmp_path):
    async def run():
        async with review_stack(tmp_path, responses=[writing()]) as (review, box, requests, received, state, ids):
            jobs = [DailyWritingJob(box.db_path, 'owner', review.llm) for _ in range(2)]
            first, second = await asyncio.gather(*(invoke(job) for job in jobs))
            assert first == second
            assert len(rows(box.db_path, 'diaries')) == len(rows(box.db_path, 'daily_summaries')) == 1
            assert not received
    asyncio.run(run())


def test_failed_regenerate_preserves_both_original_artifacts(tmp_path):
    async def run():
        async with review_stack(tmp_path, responses=[writing(), writing(summary=f'新总结「{QUOTE}」')]) as (review, box, requests, received, state, ids):
            job = DailyWritingJob(box.db_path, 'owner', review.llm)
            original = await invoke(job)
            with closing(connect(box.db_path)) as con:
                con.execute("CREATE TRIGGER reject_diary BEFORE INSERT ON diaries BEGIN SELECT RAISE(ABORT,'reject regenerate'); END")
            with pytest.raises(sqlite3.IntegrityError, match='reject regenerate'):
                await invoke(job, regenerate=True)
            assert await invoke(job) == original
    asyncio.run(run())


def test_different_shanghai_days_use_separate_sources_and_rows(tmp_path):
    async def run():
        next_quote = '第二天本地验收记录。'
        second = writing(summary=f'第二天原文「{next_quote}」', diary=DIARY.replace(QUOTE, next_quote),
                         evidence=[{'event_id': 5, 'quote': next_quote}], diary_event_ids=[5])
        async with review_stack(tmp_path, responses=[writing(), second]) as (review, box, requests, received, state, ids):
            job = DailyWritingJob(box.db_path, 'owner', review.llm)
            assert await invoke(job)
            tomorrow = NIGHT + timedelta(days=1)
            with closing(connect(box.db_path)) as con:
                MemoryStore(con).record_event('owner', 'memo', next_quote,
                                             tomorrow.astimezone(timezone.utc), 'memo', 88)
            result = await job(now=tomorrow)
            assert result['diary_source_event_ids'] == [5]
            assert QUOTE not in result['diary']
            assert [row['date'] for row in rows(box.db_path, 'diaries')] == ['2026-11-28', '2026-11-29']
            assert QUOTE not in requests[1]['messages'][1]['content']
    asyncio.run(run())


def test_generation_crossing_midnight_does_not_redate_artifacts(tmp_path):
    async def run():
        async with review_stack(tmp_path, responses=[writing()]) as (review, box, requests, received, state, ids):
            state['clock'] = NIGHT
            state['after_model'] = lambda: state.update(clock=NIGHT + timedelta(hours=1))
            job = DailyWritingJob(box.db_path, 'owner', review.llm, clock=lambda: state['clock'])
            assert await job()
            assert rows(box.db_path, 'diaries')[0]['date'] == '2026-11-28'
    asyncio.run(run())


@pytest.mark.parametrize('bad_now,bad_day', [
    (NIGHT.replace(tzinfo=None), None), (NIGHT, NIGHT.date() + timedelta(days=1)),
    (NIGHT, '2026-11-28'),
])
def test_invalid_time_or_run_date_rejected_before_io(tmp_path, bad_now, bad_day):
    async def run():
        async with review_stack(tmp_path, responses=[writing()]) as (review, box, requests, received, state, ids):
            with pytest.raises(ValueError):
                await DailyWritingJob(box.db_path, 'owner', review.llm)(now=bad_now, run_date=bad_day)
            assert not requests and not received
    asyncio.run(run())


def test_all_jobs_share_one_delivery_worker(tmp_path, bot_module):
    from src.jobs.morning import MorningNewsJob

    async def run():
        async with review_stack(tmp_path, responses=[writing()]) as (review, box, requests, received, state, ids):
            bot_module.scheduler_service = SchedulerService(box.db_path, clock=lambda: NIGHT)
            bot_module.morning_job = MorningNewsJob(box.db_path, 'owner', review.llm, box)
            bot_module.bedtime_job = review
            bot_module.daily_writing_job = DailyWritingJob(box.db_path, 'owner', review.llm)
            bot_module.outbox_service = box
            await bot_module.on_startup()
            try:
                assert {item.id for item in bot_module.scheduler_service.scheduler.get_jobs()} == {
                    'morning_news', 'bedtime_review', 'daily_writing', 'outbox_flush',
                }
                assert not requests and not received
            finally:
                await bot_module.scheduler_service.shutdown()
    asyncio.run(run())


def test_diary_without_verbatim_quotes_is_accepted_by_real_provider(tmp_path):
    body = DIARY.replace(f'「{QUOTE}」', '今天保存的记录')
    assert '「' not in body and QUOTE not in body
    async def run():
        async with review_stack(tmp_path, responses=[writing(diary=body)]) as (review, box, requests, received, state, ids):
            result = await invoke(DailyWritingJob(box.db_path, 'owner', review.llm))
            assert result['diary'] == body and result['mood'] == '认真期待'
            assert result['diary_source_event_ids'] == [1]
            assert len(requests) == 1 and not received
    asyncio.run(run())
