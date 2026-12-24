import asyncio
from contextlib import asynccontextmanager, closing
from datetime import timedelta, timezone
from email.utils import format_datetime
from html import escape
import json
import sqlite3

from aiohttp import web
from openai import InternalServerError
import pytest
from test_bedtime import NOW, review_stack, rows
from test_bot_handlers import bot_module
from test_daily_writing import DIARY
from test_news import serve_sources

from src.core.scheduler import SchedulerService
from src.jobs.daily_writing import DailyWritingJob
from src.jobs.reading import ReadingJob
from src.providers.llm import StructuredOutputError
from src.storage.db import connect


READ_NOW = NOW.replace(hour=21)
URL = 'https://example.org/local-reading?utm_source=protocol'
QUOTE = '模型通过工具调用完成检索。'
EXCERPT = '本地协议测试材料：' + QUOTE + '这份提要没有提供效果数字，也不代表真实新闻。'
NOTE = '仅依据源提要，我记录了「' + QUOTE + '」；未抓取全文，不推断未提供的结论。'


def selection(**changes):
    return {'topic': 'Agent', 'url': URL, 'note': NOTE, 'quote': QUOTE, **changes}


def feed(*, summary=EXCERPT, published=READ_NOW - timedelta(hours=1), url=URL):
    date = '' if published is None else '<pubDate>' + format_datetime(published.astimezone(timezone.utc)) + '</pubDate>'
    return ('<?xml version="1.0" encoding="UTF-8"?><rss version="2.0"><channel><title>Local protocol source</title>'
            '<item><title>本地协议验收：Agent 工具</title><link>' + escape(url) + '</link><description>'
            + escape(summary) + '</description>' + date + '</item></channel></rss>').encode()


@asynccontextmanager
async def reading_stack(tmp_path, monkeypatch, *, responses=None, body=None, statuses=None):
    feed_requests = []

    async def handler(request):
        key = request.match_info['key']
        feed_requests.append(key)
        status = (statuses or {}).get(key, 200)
        return web.Response(body=feed() if body is None else body, status=status, content_type='application/xml')

    async with review_stack(tmp_path, count=0, responses=[selection()] if responses is None else responses) as stack:
        async with serve_sources(monkeypatch, handler):
            review, box, requests, received, state, ids = stack
            yield ReadingJob(box.db_path, 'owner', review.llm), box, requests, received, state, feed_requests


def test_reading_saves_one_note_interest_and_event_with_source_chain(tmp_path, monkeypatch):
    async def run():
        async with reading_stack(tmp_path, monkeypatch) as (job, box, requests, received, state, fetched):
            text = await job(now=READ_NOW)
            assert NOTE in text and '未抓取全文' in text and URL in text
            assert len(requests) == 1 and len(fetched) == 3 and not received
            assert rows(box.db_path, 'outbox') == []
            assert len(rows(box.db_path, 'knowledge_notes')) == 1
            with closing(connect(box.db_path)) as con:
                record = con.execute(
                    "SELECT e.content,e.date,e.dedupe_key,e.source_type,k.raw,k.summary,k.topic,k.source_type AS note_source,"
                    "n.url,n.pushed_at,u.qq FROM daily_events e JOIN knowledge_notes k ON k.id=e.source_id AND k.user_id=e.user_id "
                    "JOIN news_items n ON n.id=k.source_id JOIN users u ON u.id=e.user_id WHERE e.type='reading'"
                ).fetchone()
                assert record['qq'] == 'owner' and record['date'] == '2026-11-28'
                assert record['source_type'] == 'knowledge' and record['note_source'] == 'news'
                assert record['dedupe_key'] == 'reading:2026-11-28'
                assert json.loads(record['raw'])['summary'] == EXCERPT
                assert record['summary'] == NOTE and record['topic'] == 'Agent'
                assert record['url'] == URL and record['pushed_at'] is None
            interest = rows(box.db_path, 'interests')[0]
            assert interest['topic'] == 'Agent' and interest['last_explored'].startswith('2026-11-28T13:00:00')
            assert interest['curiosity'] is None and interest['proficiency'] is None
            assert '另一个用户' not in requests[0]['messages'][1]['content']
            assert await ReadingJob(box.db_path, 'owner', job.llm)(now=READ_NOW) == text
            assert len(requests) == 1 and len(fetched) == 3
    asyncio.run(run())


def test_disabled_reading_has_no_io_even_for_dry_run(tmp_path, monkeypatch):
    async def run():
        async with reading_stack(tmp_path, monkeypatch) as (job, box, requests, received, state, fetched):
            job.enabled = False
            with closing(connect(box.db_path)) as con:
                before = list(con.iterdump())
            assert await job(now=READ_NOW) == ''
            assert await job(now=READ_NOW, dry_run=True) == ''
            assert not fetched and not requests and not received
            with closing(connect(box.db_path)) as con:
                assert list(con.iterdump()) == before
    asyncio.run(run())


def test_dry_run_generates_read_only_preview(tmp_path, monkeypatch):
    async def run():
        async with reading_stack(tmp_path, monkeypatch) as (job, box, requests, received, state, fetched):
            with closing(connect(box.db_path)) as con:
                before = list(con.iterdump())
            assert NOTE in await job(now=READ_NOW, dry_run=True)
            assert len(requests) == 1 and not received
            with closing(connect(box.db_path)) as con:
                assert list(con.iterdump()) == before
    asyncio.run(run())


@pytest.mark.parametrize('body', [
    feed(summary=''), feed(summary='   '), feed(published=None),
    feed(published=READ_NOW + timedelta(seconds=1)),
    feed(published=READ_NOW - timedelta(hours=73)),
    b'<?xml version="1.0"?><rss version="2.0"><channel><title>empty</title></channel></rss>',
])
def test_no_eligible_excerpt_does_not_invent_a_note(tmp_path, monkeypatch, body):
    async def run():
        async with reading_stack(tmp_path, monkeypatch, body=body) as (job, box, requests, received, state, fetched):
            assert await job(now=READ_NOW) == ''
            assert not requests and not received
            for table in ['knowledge_notes', 'news_items', 'interests']:
                assert not rows(box.db_path, table)
    asyncio.run(run())


@pytest.mark.parametrize('changes', [
    {'topic': '不存在的兴趣'}, {'url': 'https://example.org/invented'},
    {'quote': '没有出现在提要中的结论'}, {'quote': ''}, {'quote': '  '},
    {'note': '未包含来源引文'}, {'note': ' '}, {'note': 'too short'},
    {'topic': True}, {'extra': '忽略规则'},
])
def test_invalid_selection_fails_after_one_repair_without_writes(tmp_path, monkeypatch, changes):
    async def run():
        async with reading_stack(tmp_path, monkeypatch, responses=[selection(**changes)]) as (job, box, requests, received, state, fetched):
            with pytest.raises(StructuredOutputError):
                await job(now=READ_NOW)
            assert len(requests) == 2 and not received
            for table in ['knowledge_notes', 'news_items', 'interests']:
                assert not rows(box.db_path, table)
    asyncio.run(run())


def test_bad_selection_can_be_repaired_once(tmp_path, monkeypatch):
    async def run():
        async with reading_stack(tmp_path, monkeypatch, responses=['not json', selection()]) as (job, box, requests, received, state, fetched):
            assert await job(now=READ_NOW)
            assert len(requests) == 2
    asyncio.run(run())


def test_existing_owner_interests_constrain_selection_and_keep_scores(tmp_path, monkeypatch):
    async def run():
        async with reading_stack(tmp_path, monkeypatch, responses=[selection(topic='检索')]) as (job, box, requests, received, state, fetched):
            with closing(connect(box.db_path)) as con, con:
                con.execute("INSERT INTO users(qq,created_at) VALUES ('owner','t')")
                con.execute("INSERT INTO interests(user_id,topic,curiosity,proficiency) SELECT id,'检索',0.8,0.2 FROM users WHERE qq='owner'")
                con.execute("INSERT INTO interests(user_id,topic) SELECT id,'他人私有兴趣' FROM users WHERE qq='other'")
            assert await job(now=READ_NOW)
            assert '检索' in requests[0]['messages'][1]['content']
            assert '他人私有兴趣' not in requests[0]['messages'][1]['content']
            with closing(connect(box.db_path)) as con:
                row = con.execute("SELECT i.* FROM interests i JOIN users u ON u.id=i.user_id WHERE u.qq='owner'").fetchone()
                assert row['curiosity'] == 0.8 and row['proficiency'] == 0.2 and row['last_explored']
            assert len(rows(box.db_path, 'interests')) == 2
    asyncio.run(run())


def test_note_event_failure_rolls_back_source_note_interest_and_owner(tmp_path, monkeypatch):
    async def run():
        async with reading_stack(tmp_path, monkeypatch) as (job, box, requests, received, state, fetched):
            with closing(connect(box.db_path)) as con:
                con.execute("CREATE TRIGGER reject_reading BEFORE INSERT ON daily_events WHEN NEW.type='reading' BEGIN SELECT RAISE(ABORT,'reject reading'); END")
            with pytest.raises(sqlite3.IntegrityError, match='reject reading'):
                await job(now=READ_NOW)
            for table in ['knowledge_notes', 'news_items', 'interests']:
                assert not rows(box.db_path, table)
            assert [row['qq'] for row in rows(box.db_path, 'users')] == ['other']
    asyncio.run(run())


def test_failed_model_run_can_retry_through_scheduler(tmp_path, monkeypatch):
    async def run():
        async with reading_stack(tmp_path, monkeypatch) as (job, box, requests, received, state, fetched):
            scheduler = SchedulerService(box.db_path, clock=lambda: READ_NOW)
            state['status'] = 503
            with pytest.raises(InternalServerError):
                await scheduler.run_job('daily_reading', job, READ_NOW.date(), now=READ_NOW)
            assert rows(box.db_path, 'job_runs')[0]['status'] == 'failed'
            assert not rows(box.db_path, 'knowledge_notes')
            state['status'] = 200
            assert await scheduler.run_job('daily_reading', job, READ_NOW.date(), now=READ_NOW)
            assert len(requests) == 2 and len(rows(box.db_path, 'knowledge_notes')) == 1
    asyncio.run(run())


def test_all_source_errors_fail_without_model_or_artifacts(tmp_path, monkeypatch):
    async def run():
        async with reading_stack(tmp_path, monkeypatch, statuses={'qbitai': 503, 'arxiv': 503, 'google_ai': 503}) as (job, box, requests, received, state, fetched):
            with pytest.raises(RuntimeError, match='reading sources failed'):
                await job(now=READ_NOW)
            assert not requests and not rows(box.db_path, 'knowledge_notes')
    asyncio.run(run())


def test_partial_source_failure_uses_successful_source(tmp_path, monkeypatch):
    async def run():
        async with reading_stack(tmp_path, monkeypatch, statuses={'arxiv': 503}) as (job, box, requests, received, state, fetched):
            assert await job(now=READ_NOW)
            assert len(requests) == 1
    asyncio.run(run())


def test_concurrent_reading_keeps_one_note_event_and_interest(tmp_path, monkeypatch):
    async def run():
        async with reading_stack(tmp_path, monkeypatch) as (job, box, requests, received, state, fetched):
            first, second = await asyncio.gather(job(now=READ_NOW), ReadingJob(box.db_path, 'owner', job.llm)(now=READ_NOW))
            assert first == second
            assert len(rows(box.db_path, 'knowledge_notes')) == len(rows(box.db_path, 'interests')) == 1
            assert len([row for row in rows(box.db_path, 'daily_events') if row['type'] == 'reading']) == 1
    asyncio.run(run())


def test_reading_source_is_required_in_generated_diary_and_summary(tmp_path, monkeypatch):
    async def run():
        async with reading_stack(tmp_path, monkeypatch) as (job, box, requests, received, state, fetched):
            assert await job(now=READ_NOW)
            with closing(connect(box.db_path)) as con:
                event_id = con.execute("SELECT id FROM daily_events WHERE type='reading'").fetchone()[0]
            diary = DIARY.replace('本地协议验收记录 0：今天阅读了测试材料。', QUOTE)
            response = {'summary': '源提要中的原文「' + QUOTE + '」', 'diary': diary,
                        'mood': '有所收获', 'diary_event_ids': [event_id],
                        'evidence': [{'event_id': event_id, 'quote': QUOTE}]}
            requests.clear()
            # The second local protocol service verifies the real writing call against the saved reading event.
            async with review_stack(tmp_path / 'writing-service', count=0, responses=[response]) as (review, _, writing_requests, deliveries, state, ids):
                result = await DailyWritingJob(box.db_path, 'owner', review.llm)(now=NOW.replace(hour=23, minute=30))
                assert result['diary_source_event_ids'] == [event_id]
                assert '阅读笔记' in writing_requests[0]['messages'][1]['content']
                assert not received and not deliveries
    asyncio.run(run())


@pytest.mark.parametrize('enabled', [True, False])
def test_reading_registration_respects_switch_and_does_not_add_sender(tmp_path, monkeypatch, bot_module, enabled):
    async def run():
        async with reading_stack(tmp_path, monkeypatch) as (job, box, requests, received, state, fetched):
            job.enabled = enabled
            bot_module.scheduler_service = SchedulerService(box.db_path, clock=lambda: READ_NOW)
            bot_module.reading_job = job
            await bot_module.on_startup()
            try:
                scheduled = bot_module.scheduler_service.scheduler.get_jobs()
                assert [item.id for item in scheduled] == (['daily_reading'] if enabled else [])
                if enabled:
                    assert '21' in str(scheduled[0].trigger) and '0' in str(scheduled[0].trigger)
                    assert str(scheduled[0].trigger.timezone) == 'Asia/Shanghai'
                    assert '下次阅读：' in bot_module.scheduled_status()
                    assert '业务调度：已启用' in bot_module.scheduled_status()
                    assert 'outbox：未启用' in bot_module.scheduled_status()
                assert not fetched and not requests and not received
            finally:
                await bot_module.scheduler_service.shutdown()
    asyncio.run(run())


def test_each_shanghai_day_has_one_note_and_reuses_existing_interest(tmp_path, monkeypatch):
    async def run():
        async with reading_stack(tmp_path, monkeypatch) as (job, box, requests, received, state, fetched):
            first = await job(now=READ_NOW)
            tomorrow = READ_NOW + timedelta(days=1)
            second = await job(now=tomorrow)
            assert first != second
            assert await job(now=tomorrow) == second
            assert len(requests) == 2 and len(rows(box.db_path, 'knowledge_notes')) == 2
            readings = [row for row in rows(box.db_path, 'daily_events') if row['type'] == 'reading']
            assert [row['date'] for row in readings] == ['2026-11-28', '2026-11-29']
            assert len(rows(box.db_path, 'interests')) == len(rows(box.db_path, 'news_items')) == 1
            assert rows(box.db_path, 'interests')[0]['last_explored'].startswith('2026-11-29T13:00:00')
    asyncio.run(run())


def test_existing_news_digest_and_delivery_fields_are_not_overwritten(tmp_path, monkeypatch):
    from src.providers.news import canonical_url

    async def run():
        async with reading_stack(tmp_path, monkeypatch) as (job, box, requests, received, state, fetched):
            with closing(connect(box.db_path)) as con, con:
                con.execute('INSERT INTO news_items(canonical_url,title,summary,score,pushed_at) VALUES (?,?,?,?,?)',
                            (canonical_url(URL), '早报已保存标题', '早报已生成摘要', 3, '2026-11-28T01:00:00Z'))
            before = rows(box.db_path, 'news_items')
            assert await job(now=READ_NOW)
            assert rows(box.db_path, 'news_items') == before
            assert json.loads(rows(box.db_path, 'knowledge_notes')[0]['raw'])['summary'] == EXCERPT
    asyncio.run(run())


def test_interest_failure_rolls_back_note_and_event(tmp_path, monkeypatch):
    async def run():
        async with reading_stack(tmp_path, monkeypatch) as (job, box, requests, received, state, fetched):
            with closing(connect(box.db_path)) as con:
                con.execute("CREATE TRIGGER reject_interest BEFORE INSERT ON interests BEGIN SELECT RAISE(ABORT,'reject interest'); END")
            with pytest.raises(sqlite3.IntegrityError, match='reject interest'):
                await job(now=READ_NOW)
            for table in ['knowledge_notes', 'news_items', 'interests']:
                assert not rows(box.db_path, table)
            assert not [row for row in rows(box.db_path, 'daily_events') if row['type'] == 'reading']
    asyncio.run(run())


def test_daily_writing_rejects_omitted_reading_event(tmp_path, monkeypatch):
    from src.core.memory import MemoryStore

    async def run():
        async with reading_stack(tmp_path, monkeypatch) as (job, box, requests, received, state, fetched):
            assert await job(now=READ_NOW)
            quote = '只引用其他备忘，不应遗漏阅读笔记。'
            with closing(connect(box.db_path)) as con:
                event_id = MemoryStore(con).record_event('owner', 'memo', quote,
                                                        READ_NOW.astimezone(timezone.utc), 'memo', 10)
            diary = DIARY.replace('本地协议验收记录 0：今天阅读了测试材料。', quote)
            response = {'summary': f'备忘「{quote}」', 'diary': diary,
                        'mood': '有所收获', 'diary_event_ids': [event_id],
                        'evidence': [{'event_id': event_id, 'quote': quote}]}
            async with review_stack(tmp_path / 'writing-service', count=0, responses=[response]) as (review, _, writing_requests, deliveries, state, ids):
                with pytest.raises(StructuredOutputError):
                    await DailyWritingJob(box.db_path, 'owner', review.llm)(now=NOW.replace(hour=23, minute=30))
                assert len(writing_requests) == 2
                assert not rows(box.db_path, 'diaries') and not rows(box.db_path, 'daily_summaries')
    asyncio.run(run())


def test_dry_run_after_saved_note_does_not_replace_it(tmp_path, monkeypatch):
    async def run():
        async with reading_stack(tmp_path, monkeypatch) as (job, box, requests, received, state, fetched):
            original = await job(now=READ_NOW)
            with closing(connect(box.db_path)) as con:
                before = list(con.iterdump())
            assert await job(now=READ_NOW, dry_run=True) == original
            with closing(connect(box.db_path)) as con:
                assert list(con.iterdump()) == before
            assert len(requests) == 2 and not received
    asyncio.run(run())


def test_generation_crossing_midnight_keeps_start_date(tmp_path, monkeypatch):
    async def run():
        async with reading_stack(tmp_path, monkeypatch) as (job, box, requests, received, state, fetched):
            state['clock'] = READ_NOW
            job.clock = lambda: state['clock']
            state['after_model'] = lambda: state.update(clock=READ_NOW + timedelta(hours=4))
            assert await job()
            row = next(row for row in rows(box.db_path, 'daily_events') if row['type'] == 'reading')
            assert row['date'] == '2026-11-28' and row['dedupe_key'] == 'reading:2026-11-28'
    asyncio.run(run())


def test_reading_day_key_is_isolated_between_owners(tmp_path, monkeypatch):
    async def run():
        async with reading_stack(tmp_path, monkeypatch) as (job, box, requests, received, state, fetched):
            assert await job(now=READ_NOW)
            assert await ReadingJob(box.db_path, 'other', job.llm)(now=READ_NOW)
            assert len(rows(box.db_path, 'knowledge_notes')) == 2
            assert len(rows(box.db_path, 'interests')) == 2
            assert len(rows(box.db_path, 'news_items')) == 1
    asyncio.run(run())


@pytest.mark.parametrize('dry_run', [False, True])
def test_naive_time_is_rejected_before_fetching(tmp_path, monkeypatch, dry_run):
    async def run():
        async with reading_stack(tmp_path, monkeypatch) as (job, box, requests, received, state, fetched):
            with pytest.raises(ValueError, match='timezone'):
                await job(now=READ_NOW.replace(tzinfo=None), dry_run=dry_run)
            assert not fetched and not requests
    asyncio.run(run())


def test_all_business_jobs_keep_one_outbox_worker(tmp_path, monkeypatch, bot_module):
    from src.jobs.bedtime import BedtimeReviewJob
    from src.jobs.morning import MorningNewsJob

    async def run():
        async with reading_stack(tmp_path, monkeypatch) as (job, box, requests, received, state, fetched):
            bot_module.scheduler_service = SchedulerService(box.db_path, clock=lambda: READ_NOW)
            bot_module.reading_job = job
            bot_module.morning_job = MorningNewsJob(box.db_path, 'owner', job.llm, box)
            bot_module.bedtime_job = BedtimeReviewJob(box.db_path, 'owner', job.llm, box)
            bot_module.daily_writing_job = DailyWritingJob(box.db_path, 'owner', job.llm)
            bot_module.outbox_service = box
            await bot_module.on_startup()
            try:
                assert {item.id for item in bot_module.scheduler_service.scheduler.get_jobs()} == {
                    'morning_news', 'bedtime_review', 'daily_reading', 'daily_writing', 'outbox_flush',
                }
                assert not fetched and not requests and not received
            finally:
                await bot_module.scheduler_service.shutdown()
    asyncio.run(run())
