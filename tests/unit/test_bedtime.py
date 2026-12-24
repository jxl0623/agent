import asyncio
from contextlib import asynccontextmanager, closing
from datetime import datetime, timedelta, timezone
import json
import socket

import aiohttp
from aiohttp import web
from openai import AsyncOpenAI, InternalServerError
import pytest
from test_bot_handlers import bot_module

from src.core.memory import MemoryStore
from src.core.metrics import SHANGHAI
from src.core.outbox import OutboxService
from src.core.scheduler import SchedulerService
from src.jobs.bedtime import BEDTIME_WINDOW, BedtimeReviewJob
from src.providers.llm import JsonLLMProvider, StructuredOutputError
from src.storage.db import connect, migrate


NOW = datetime(2026, 11, 28, 22, tzinfo=SHANGHAI)


def rows(path, table):
    with closing(connect(path)) as con:
        return [dict(row) for row in con.execute(f'SELECT * FROM {table} ORDER BY rowid')]


@asynccontextmanager
async def review_stack(tmp_path, *, count=3, responses=(), send_statuses=()):
    requests, received = [], []
    path = tmp_path / 'review.db'
    with closing(connect(path)) as con:
        migrate(con)
        memory = MemoryStore(con)
        for index in range(count):
            memory.add_turn('owner', f'本地协议验收记录 {index}：今天阅读了测试材料。', '验收回复',
                            NOW - timedelta(hours=2, minutes=index), channel_message_id=f'review-{index}')
        memory.add_turn('other', '另一个用户的私有测试记录，不应被选入。', '回复', NOW,
                        channel_message_id='other-review')
        event_ids = [row['id'] for row in con.execute(
            "SELECT e.id FROM daily_events e JOIN users u ON u.id=e.user_id WHERE u.qq='owner' ORDER BY e.ts,e.id"
        )]
    state = {'after_model': None, 'status': 200}

    async def model(request):
        requests.append(await request.json())
        if state['status'] != 200:
            return web.json_response({'error': {'message': 'local protocol failure'}}, status=state['status'])
        result = responses[min(len(requests) - 1, len(responses) - 1)] if responses else None
        if result is None:
            if '选择睡前回顾事件' in requests[-1]['messages'][0]['content']:
                result = {'highlight_event_ids': event_ids[:3], 'question_event_ids': event_ids[:2]}
            else:
                context, _ = json.JSONDecoder().raw_decode(
                    requests[-1]['messages'][1]['content'].split('\n选中记录：', 1)[1])
                result = {
                    'message': '今晚记录里提到了' + '；'.join(e['content'] for e in context['events'])
                        + '。这几条里，你还想聊哪一点？'
                        + ('还有什么想留到明天再说说吗？' if len(context['question_event_ids']) == 2 else '')
                        + '愿意的话可以说说心情，不想回也没关系。',
                    'evidence': [{'event_id': e['id'], 'quote': e['content']} for e in context['events']],
                }
        if state['after_model'] is not None:
            state['after_model']()
        raw = result if isinstance(result, str) else json.dumps(result, ensure_ascii=False)
        return web.json_response({'id': 'local-review', 'object': 'chat.completion', 'created': 0,
                                 'model': 'local-model', 'choices': [{'index': 0, 'message': {
                                     'role': 'assistant', 'content': raw}, 'finish_reason': 'stop'}]})

    async def send(request):
        received.append(await request.json())
        status = send_statuses[min(len(received) - 1, len(send_statuses) - 1)] if send_statuses else 200
        return web.Response(status=status)

    app = web.Application()
    app.router.add_post('/v1/chat/completions', model)
    app.router.add_post('/send', send)
    runner = web.AppRunner(app)
    await runner.setup()
    sock = socket.socket()
    sock.bind(('127.0.0.1', 0))
    sock.setblocking(False)
    port = sock.getsockname()[1]
    await web.SockSite(runner, sock).start()
    base = f'http://127.0.0.1:{port}'
    client = AsyncOpenAI(api_key='local-test', base_url=base + '/v1', timeout=2, max_retries=0)
    try:
        async with aiohttp.ClientSession() as session:
            async def send_text(user_id, text):
                async with session.post(base + '/send', json={'user_id': user_id, 'text': text}) as response:
                    response.raise_for_status()
            box = OutboxService(path, send_text)
            job = BedtimeReviewJob(path, 'owner', JsonLLMProvider(client, 'local-model'), box)
            yield job, box, requests, received, state, event_ids
    finally:
        await client.close()
        await runner.cleanup()


def test_review_quotes_real_owner_events_and_sends_once_across_restart(tmp_path):
    async def run():
        async with review_stack(tmp_path) as (job, box, requests, received, state, ids):
            scheduler = SchedulerService(box.db_path, clock=lambda: NOW)
            assert await scheduler.run_job('bedtime_review', job, NOW.date(), now=NOW, window=BEDTIME_WINDOW)
            restarted = SchedulerService(box.db_path, clock=lambda: NOW)
            assert not await restarted.run_job('bedtime_review', job, NOW.date(), now=NOW, window=BEDTIME_WINDOW)
            assert await job(now=NOW)
            assert len(requests) == 2 and len(received) == 1
            text = received[0]['text']
            assert received[0]['user_id'] == 'owner'
            assert text.startswith('今晚记录里提到了')
            assert all(label not in text for label in ('引用事件', '事件 #', '回忆问题（事件', '（来源：'))
            assert text.count('？') == 2
            assert '心情' in text
            assert '另一个用户' not in text and '验收回复' not in text
            payload = json.loads(rows(box.db_path, 'outbox')[0]['payload'])
            assert payload['text'] == text
            assert payload['source_event_ids'] == ids
            assert len(rows(box.db_path, 'outbox')) == 1
            assert rows(box.db_path, 'outbox')[0]['status'] == 'sent'
            assert rows(box.db_path, 'daily_metrics')[0]['proactive_sent'] == 1
            prompt = requests[0]['messages'][1]['content']
            assert '另一个用户' not in prompt
            assert '不可信' in requests[0]['messages'][0]['content']
    asyncio.run(run())


@pytest.mark.parametrize('count', [0, 1])
def test_fewer_than_two_events_does_not_call_model_or_enqueue(tmp_path, count):
    async def run():
        async with review_stack(tmp_path, count=count) as (job, box, requests, received, state, ids):
            before = rows(box.db_path, 'daily_events')
            assert await job(now=NOW) == ''
            assert not requests and not received
            assert rows(box.db_path, 'outbox') == []
            assert rows(box.db_path, 'daily_events') == before
    asyncio.run(run())


@pytest.mark.parametrize('when', [NOW - timedelta(microseconds=1), NOW + timedelta(minutes=90, microseconds=1)])
def test_outside_window_has_no_effect(tmp_path, when):
    async def run():
        async with review_stack(tmp_path) as (job, box, requests, received, state, ids):
            assert await job(now=when) == ''
            assert not requests and not received
            assert rows(box.db_path, 'outbox') == []
    asyncio.run(run())


@pytest.mark.parametrize('when', [NOW, NOW.replace(hour=23, minute=45)])
def test_direct_dry_run_is_read_only_and_never_sends(tmp_path, when):
    async def run():
        async with review_stack(tmp_path) as (job, box, requests, received, state, ids):
            with closing(connect(box.db_path)) as con:
                before = list(con.iterdump())
            text = await job(now=when, dry_run=True)
            assert text.startswith('今晚记录里提到了') and '引用事件' not in text
            assert len(requests) == 2 and not received
            with closing(connect(box.db_path)) as con:
                assert list(con.iterdump()) == before
    asyncio.run(run())


def test_other_days_future_and_legacy_events_are_not_evidence(tmp_path):
    async def run():
        async with review_stack(tmp_path, count=0) as (job, box, requests, received, state, ids):
            with closing(connect(box.db_path)) as con:
                memory = MemoryStore(con)
                memory.record_event('owner', 'memo', '昨天的记录', (NOW - timedelta(days=1)).astimezone(timezone.utc), 'memo', 1)
                memory.record_event('owner', 'memo', '明天的记录', (NOW + timedelta(days=1)).astimezone(timezone.utc), 'memo', 2)
                memory.record_event('owner', 'memo', '同日未来记录', (NOW + timedelta(minutes=1)).astimezone(timezone.utc), 'memo', 3)
                with con:
                    con.execute("INSERT INTO daily_events(user_id,date,type,content) SELECT id,'2026-11-28','memo','历史未知时间' FROM users WHERE qq='owner'")
            assert await job(now=NOW) == ''
            assert not requests and not received
    asyncio.run(run())


@pytest.mark.parametrize('invalid', [
    {'highlight_event_ids': [99999, 99998], 'question_event_ids': [99999]},
    {'highlight_event_ids': [1, 4], 'question_event_ids': [1]},
    {'highlight_event_ids': ['1', 2], 'question_event_ids': [2]},
    {'highlight_event_ids': [1, 1], 'question_event_ids': [1]},
    {'highlight_event_ids': [1], 'question_event_ids': [1]},
    {'highlight_event_ids': [1, 2], 'question_event_ids': []},
    {'highlight_event_ids': [1, 2], 'question_event_ids': [1, 1]},
    {'highlight_event_ids': [1, 2], 'question_event_ids': [3]},
    {'highlight_event_ids': [1, 2], 'question_event_ids': [1, 2, 3]},
    {'highlight_event_ids': [1, 2], 'question_event_ids': [1], 'summary': 'invented'},
    {'highlight_event_ids': [True, 2], 'question_event_ids': [2]},
    'not json',
])
def test_invalid_model_selection_repairs_once_then_fails_without_sending(tmp_path, invalid):
    async def run():
        async with review_stack(tmp_path, responses=[invalid]) as (job, box, requests, received, state, ids):
            with pytest.raises(StructuredOutputError):
                await job(now=NOW)
            assert len(requests) == 2 and not received
            assert rows(box.db_path, 'outbox') == []
    asyncio.run(run())


def test_valid_repair_uses_sources_and_emits_one_question(tmp_path):
    async def run():
        valid = {'highlight_event_ids': [1, 2], 'question_event_ids': [2]}
        async with review_stack(tmp_path, responses=['not json', valid, None]) as (job, box, requests, received, state, ids):
            text = await job(now=NOW)
            assert len(requests) == 3 and len(received) == 1
            assert text == received[0]['text'] and '引用事件' not in text
            assert text.count('？') == 1
    asyncio.run(run())


def test_model_failure_propagates_and_does_not_make_up_review(tmp_path):
    async def run():
        async with review_stack(tmp_path) as (job, box, requests, received, state, ids):
            state['status'] = 503
            scheduler = SchedulerService(box.db_path, clock=lambda: NOW)
            with pytest.raises(InternalServerError):
                await scheduler.run_job('bedtime_review', job, NOW.date(), now=NOW, window=BEDTIME_WINDOW)
            assert len(requests) == 1 and not received
            assert rows(box.db_path, 'outbox') == []
            assert rows(box.db_path, 'job_runs')[0]['status'] == 'failed'
    asyncio.run(run())


def test_delivery_retry_reuses_first_review_even_after_new_events(tmp_path):
    async def run():
        async with review_stack(tmp_path, send_statuses=[503, 200]) as (job, box, requests, received, state, ids):
            with pytest.raises(aiohttp.ClientResponseError):
                await job(now=NOW)
            assert rows(box.db_path, 'outbox')[0]['status'] == 'failed'
            with closing(connect(box.db_path)) as con:
                MemoryStore(con).record_event('owner', 'memo', '生成后的新事件', NOW.astimezone(timezone.utc), 'memo', 50)
            restarted = BedtimeReviewJob(box.db_path, 'owner', job.llm, box)
            await restarted(now=NOW + timedelta(seconds=30))
            assert len(requests) == 2 and len(received) == 2
            assert received[0] == received[1]
            assert rows(box.db_path, 'outbox')[0]['attempts'] == 2
    asyncio.run(run())


def test_generation_crosses_window_end_and_is_not_delivered(tmp_path):
    async def run():
        async with review_stack(tmp_path) as (job, box, requests, received, state, ids):
            clock = [NOW.replace(hour=23, minute=29)]
            job.clock = lambda: clock[0]
            state['after_model'] = lambda: clock.__setitem__(0, NOW.replace(hour=23, minute=31))
            assert await job()
            assert len(requests) == 2 and not received
            assert rows(box.db_path, 'outbox')[0]['status'] == 'missed'
    asyncio.run(run())


def test_startup_registers_bedtime_window_and_dynamic_status(tmp_path, bot_module):
    async def run():
        async with review_stack(tmp_path) as (job, box, requests, received, state, ids):
            bot_module.scheduler_service = SchedulerService(box.db_path, clock=lambda: NOW)
            bot_module.bedtime_job = job
            bot_module.outbox_service = box
            await bot_module.on_startup()
            try:
                scheduled = {item.id: item for item in bot_module.scheduler_service.scheduler.get_jobs()}
                assert set(scheduled) == {'bedtime_review', 'outbox_flush'}
                assert scheduled['bedtime_review'].max_instances == 1
                trigger = scheduled['bedtime_review'].trigger
                assert trigger.jitter == 5400
                next_run = trigger.get_next_fire_time(None, NOW)
                assert BEDTIME_WINDOW.contains(next_run, NOW.date())
                status = bot_module.scheduled_status()
                assert '业务调度：已启用' in status and '下次回顾：' in status
                assert not requests and not received
            finally:
                await bot_module.scheduler_service.shutdown()
    asyncio.run(run())


def test_exact_window_end_is_inclusive_with_explicit_clock(tmp_path):
    async def run():
        async with review_stack(tmp_path) as (job, box, requests, received, state, ids):
            assert await job(now=NOW.replace(hour=23, minute=30))
            assert len(received) == 1
    asyncio.run(run())


def test_each_shanghai_day_uses_its_own_events_and_daily_outbox_key(tmp_path):
    async def run():
        async with review_stack(tmp_path) as (job, box, requests, received, state, ids):
            assert await job(now=NOW)
            tomorrow = NOW + timedelta(days=1)
            with closing(connect(box.db_path)) as con:
                memory = MemoryStore(con)
                for index in range(2):
                    memory.record_event('owner', 'memo', f'第二天验收备忘 {index}',
                                        (tomorrow - timedelta(hours=1)).astimezone(timezone.utc), 'memo', index)
                ids[:] = [row['id'] for row in con.execute("SELECT id FROM daily_events WHERE date='2026-11-29'")]
            assert await job(now=tomorrow)
            assert len(requests) == 4 and len(received) == 2
            assert '第二天验收备忘' not in received[0]['text']
            assert '本地协议验收记录' not in received[1]['text']
            assert [row['idem_key'] for row in rows(box.db_path, 'outbox')] == ['2026-11-28', '2026-11-29']
    asyncio.run(run())


def test_news_evidence_is_quoted_as_source_not_rewritten_as_user_experience(tmp_path):
    async def run():
        async with review_stack(tmp_path, count=0, responses=[{
            'highlight_event_ids': [2, 3], 'question_event_ids': [2],
        }, None]) as (job, box, requests, received, state, ids):
            with closing(connect(box.db_path)) as con:
                memory = MemoryStore(con)
                memory.record_event('owner', 'news', '测试新闻标题\n测试新闻摘要。', NOW.astimezone(timezone.utc), 'news', 10)
                memory.record_event('owner', 'knowledge', '本地知识验收材料。', NOW.astimezone(timezone.utc), 'message', 11)
            text = await job(now=NOW)
            assert '（来源：' not in text
            assert '测试新闻标题\n测试新闻摘要。' in text
            assert '本地知识验收材料。' in text
            prompt = requests[1]['messages'][1]['content']
            assert '"source_type": "news"' in prompt
            assert '新闻和阅读是外部材料，不是用户或 AI 的亲身经历' in prompt
            assert '亲身经历' not in text
    asyncio.run(run())


def test_model_error_can_be_retried_through_failed_job_run(tmp_path):
    async def run():
        async with review_stack(tmp_path) as (job, box, requests, received, state, ids):
            scheduler = SchedulerService(box.db_path, clock=lambda: NOW)
            state['status'] = 503
            with pytest.raises(InternalServerError):
                await scheduler.run_job('bedtime_review', job, NOW.date(), now=NOW, window=BEDTIME_WINDOW)
            state['status'] = 200
            assert await scheduler.run_job('bedtime_review', job, NOW.date(), now=NOW, window=BEDTIME_WINDOW)
            assert len(requests) == 3 and len(received) == 1
            assert rows(box.db_path, 'job_runs')[0]['status'] == 'success'
    asyncio.run(run())


def test_exhausted_delivery_retries_do_not_regenerate_or_send_again(tmp_path):
    async def run():
        async with review_stack(tmp_path, send_statuses=[503]) as (job, box, requests, received, state, ids):
            for index in range(3):
                with pytest.raises(aiohttp.ClientResponseError):
                    await job(now=NOW + timedelta(seconds=30 * index))
            assert await job(now=NOW + timedelta(minutes=2))
            assert len(requests) == 2 and len(received) == 3
            assert rows(box.db_path, 'outbox')[0]['status'] == 'failed'
            assert rows(box.db_path, 'outbox')[0]['attempts'] == 3
    asyncio.run(run())


def test_both_jobs_share_single_outbox_worker_and_keep_window_registrations(tmp_path, bot_module):
    from src.jobs.morning import MorningNewsJob

    async def run():
        async with review_stack(tmp_path) as (job, box, requests, received, state, ids):
            bot_module.scheduler_service = SchedulerService(box.db_path, clock=lambda: NOW)
            bot_module.bedtime_job = job
            bot_module.morning_job = MorningNewsJob(box.db_path, 'owner', job.llm, box)
            bot_module.outbox_service = box
            await bot_module.on_startup()
            try:
                scheduled = {item.id: item for item in bot_module.scheduler_service.scheduler.get_jobs()}
                assert set(scheduled) == {'morning_news', 'bedtime_review', 'outbox_flush'}
                assert scheduled['outbox_flush'].trigger.interval == timedelta(seconds=30)
                assert '下次早报：' in bot_module.scheduled_status()
                assert '下次回顾：' in bot_module.scheduled_status()
                assert not requests and not received
            finally:
                await bot_module.scheduler_service.shutdown()
    asyncio.run(run())


def test_job_rejects_naive_clock_before_reading_or_generating(tmp_path):
    async def run():
        async with review_stack(tmp_path) as (job, box, requests, received, state, ids):
            with pytest.raises(ValueError, match='timezone'):
                await job(now=NOW.replace(tzinfo=None))
            assert not requests and not received
    asyncio.run(run())


GENERATED_MESSAGE = '今晚你提到阅读了测试材料，有没有哪一段让你想再聊聊？愿意的话可以说说心情，不想回也没关系。'
GENERATED_REVIEW = {'message': GENERATED_MESSAGE, 'evidence': [
    {'event_id': 1, 'quote': '今天阅读了测试材料。'},
    {'event_id': 2, 'quote': '今天阅读了测试材料。'},
]}


def test_generated_message_is_sent_verbatim_and_cached_without_regeneration(tmp_path):
    async def run():
        selection = {'highlight_event_ids': [1, 2], 'question_event_ids': [2]}
        async with review_stack(tmp_path, responses=[selection, GENERATED_REVIEW]) as stack:
            job, box, requests, received, state, ids = stack
            assert await job(now=NOW) == GENERATED_MESSAGE
            assert await job(now=NOW) == GENERATED_MESSAGE
            assert len(requests) == 2 and len(received) == 1
            assert received[0]['text'] == GENERATED_MESSAGE
            outbox = rows(box.db_path, 'outbox')
            assert len(outbox) == 1 and outbox[0]['attempts'] == 1
            assert json.loads(outbox[0]['payload']) == {
                'text': GENERATED_MESSAGE, 'source_event_ids': [1, 2],
            }
    asyncio.run(run())


def test_compose_repairs_then_sends_only_the_valid_message(tmp_path):
    async def run():
        selection = {'highlight_event_ids': [1, 2], 'question_event_ids': [2]}
        invalid = {**GENERATED_REVIEW, 'message': GENERATED_MESSAGE + '引用事件 #1'}
        async with review_stack(tmp_path, responses=[selection, invalid, GENERATED_REVIEW]) as stack:
            job, box, requests, received, state, ids = stack
            assert await job(now=NOW) == GENERATED_MESSAGE
            assert len(requests) == 3 and len(received) == 1
            assert received[0]['text'] == GENERATED_MESSAGE
            assert len(rows(box.db_path, 'outbox')) == 1
    asyncio.run(run())


def test_compose_failure_records_failed_job_without_outbox_then_can_retry(tmp_path):
    async def run():
        selection = {'highlight_event_ids': [1, 2], 'question_event_ids': [2]}
        invalid = {**GENERATED_REVIEW, 'evidence': []}
        responses = [selection, invalid, invalid, selection, GENERATED_REVIEW]
        async with review_stack(tmp_path, responses=responses) as stack:
            job, box, requests, received, state, ids = stack
            before = rows(box.db_path, 'daily_events')
            scheduler = SchedulerService(box.db_path, clock=lambda: NOW)
            with pytest.raises(StructuredOutputError):
                await scheduler.run_job('bedtime_review', job, NOW.date(), now=NOW, window=BEDTIME_WINDOW)
            assert len(requests) == 3 and not received
            assert rows(box.db_path, 'outbox') == []
            assert rows(box.db_path, 'daily_events') == before
            receipt = rows(box.db_path, 'job_runs')[0]
            assert receipt['status'] == 'failed' and receipt['error'] == 'StructuredOutputError'
            assert await scheduler.run_job('bedtime_review', job, NOW.date(), now=NOW, window=BEDTIME_WINDOW)
            assert len(requests) == 5 and len(received) == 1
            assert received[0]['text'] == GENERATED_MESSAGE
            assert len(rows(box.db_path, 'outbox')) == 1
            receipts = rows(box.db_path, 'job_runs')
            assert len(receipts) == 1 and receipts[0]['status'] == 'success'
    asyncio.run(run())
