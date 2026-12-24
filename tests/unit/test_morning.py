import asyncio
from contextlib import asynccontextmanager, closing
from datetime import datetime, timedelta, timezone
import json
import socket

import aiohttp
from aiohttp import web
from openai import AsyncOpenAI
import pytest
from test_bot_handlers import bot_module

from src.core.metrics import SHANGHAI
from src.core.outbox import OutboxService
from src.core.scheduler import SchedulerService
from src.jobs.morning import MORNING_WINDOW, MorningNewsJob
from src.providers.llm import JsonLLMProvider
from src.providers import news
from src.storage.db import connect, migrate


NOW = datetime(2026, 11, 25, 8, tzinfo=SHANGHAI)


@asynccontextmanager
async def morning_stack(tmp_path, monkeypatch, *, model_status=200, send_statuses=(), count=3):
    received, requests = [], []
    state = {'model_status': model_status, 'count': count, 'published': NOW - timedelta(hours=1)}
    titles = ['本地协议验收：模型研究', '本地协议验收：智能体研究', '本地协议验收：应用研究']
    links = [f'https://example.org/local-news/{index}?utm_source=rss' for index in range(3)]
    summaries = ['本地协议验收用的中文摘要，介绍候选条目的研究主题；这些内容不作为真实新闻验收证据。'] * 3

    async def feed(request):
        published = state['published'].astimezone(timezone.utc).strftime('%a, %d %b %Y %H:%M:%S GMT')
        items = ''.join(
            f'<item><title>{titles[i]}</title><link>{links[i]}</link><description>本地 HTTP 协议测试条目。</description>'
            f'<pubDate>{published}</pubDate><guid>item-{i}</guid></item>' for i in range(state['count'])
        )
        return web.Response(text=f'<rss version="2.0"><channel><title>协议验收源</title>{items}</channel></rss>',
                            content_type='application/xml')

    async def model(request):
        requests.append(await request.json())
        if state['model_status'] != 200:
            return web.json_response({'error': {'message': 'local service unavailable'}}, status=state['model_status'])
        output = {'items': [{'title': titles[i], 'summary': summaries[i], 'why': '供本地端到端协议验收使用。',
                             'source': '协议验收源', 'url': links[i]} for i in range(3)]}
        return web.json_response({'id': 'local-completion', 'object': 'chat.completion', 'created': 0,
                                 'model': 'local-model', 'choices': [{'index': 0, 'message': {
                                     'role': 'assistant', 'content': json.dumps(output, ensure_ascii=False)},
                                     'finish_reason': 'stop'}]})

    async def send(request):
        received.append(await request.json())
        status = send_statuses[min(len(received) - 1, len(send_statuses) - 1)] if send_statuses else 200
        return web.Response(status=status)

    app = web.Application()
    app.router.add_get('/rss', feed)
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
    monkeypatch.setattr(news, 'SOURCES', (news.Source('local', '协议验收源', 'chinese_media', base + '/rss'),))
    path = tmp_path / 'morning.db'
    with closing(connect(path)) as con:
        migrate(con)
    client = AsyncOpenAI(api_key='local-test', base_url=base + '/v1', timeout=2, max_retries=0)
    try:
        async with aiohttp.ClientSession() as session:
            async def send_text(user_id, text):
                async with session.post(base + '/send', json={'user_id': user_id, 'text': text}) as response:
                    response.raise_for_status()
            box = OutboxService(path, send_text)
            job = MorningNewsJob(path, 'owner', JsonLLMProvider(client, 'local-model'), box)
            yield job, box, received, requests, state
    finally:
        await client.close()
        await runner.cleanup()


def rows(path, table):
    with closing(connect(path)) as con:
        return [dict(row) for row in con.execute(f'SELECT * FROM {table} ORDER BY rowid')]


def test_two_injected_days_produce_three_linked_items_and_restart_dedup(tmp_path, monkeypatch):
    async def run():
        async with morning_stack(tmp_path, monkeypatch) as (job, box, received, requests, state):
            for now in [NOW, NOW + timedelta(days=1)]:
                scheduler = SchedulerService(box.db_path, clock=lambda: now)
                assert await scheduler.run_job('morning_news', job, now.date(), now=now, window=MORNING_WINDOW)
                restarted = SchedulerService(box.db_path, clock=lambda: now)
                assert not await restarted.run_job('morning_news', job, now.date(), now=now, window=MORNING_WINDOW)
                assert await job(now=now)
            assert len(received) == 2
            assert len(requests) == 2
            for delivery in received:
                assert delivery['user_id'] == 'owner'
                assert delivery['text'].count('https://example.org/local-news/') == 3
                assert '推荐理由' in delivery['text']
            recorded = rows(box.db_path, 'daily_events')
            assert len(recorded) == 6
            assert {row['date'] for row in recorded} == {'2026-11-25', '2026-11-26'}
            assert all(row['source_type'] == 'news' for row in recorded)
            saved = rows(box.db_path, 'news_items')
            assert len(saved) == 3
            assert all('本地协议验收用的中文摘要' in item['summary'] for item in saved)
            assert all(item['pushed_at'] is not None for item in saved)
            assert all('utm_source' not in item['canonical_url'] for item in saved)
            assert [row['idem_key'] for row in rows(box.db_path, 'outbox')] == ['2026-11-25', '2026-11-26']
            assert all(row['status'] == 'sent' for row in rows(box.db_path, 'outbox'))
            assert [row['proactive_sent'] for row in rows(box.db_path, 'daily_metrics')] == [1, 1]

    asyncio.run(run())


def test_dry_run_returns_preview_without_any_sql_writes_or_sends(tmp_path, monkeypatch):
    async def run():
        async with morning_stack(tmp_path, monkeypatch) as (job, box, received, requests, state):
            with closing(connect(box.db_path)) as con:
                before = list(con.iterdump())
            text = await job(now=NOW, dry_run=True)
            assert text.count('https://example.org/local-news/') == 3
            with closing(connect(box.db_path)) as con:
                assert list(con.iterdump()) == before
            assert not received
            assert len(requests) == 1

    asyncio.run(run())


@pytest.mark.parametrize('mode', ['model_unavailable', 'insufficient', 'stale', 'future'])
def test_expected_source_or_model_failure_sends_honest_fallback_once(tmp_path, monkeypatch, mode):
    async def run():
        async with morning_stack(tmp_path, monkeypatch) as (job, box, received, requests, state):
            if mode == 'model_unavailable':
                state['model_status'] = 503
            elif mode == 'insufficient':
                state['count'] = 2
            elif mode == 'stale':
                state['published'] = NOW - timedelta(hours=49)
            else:
                state['published'] = NOW + timedelta(hours=1)
            text = await job(now=NOW)
            assert '暂' in text
            assert 'https://' not in text
            assert await job(now=NOW) == text
            assert len(received) == 1
            assert len(requests) == (mode == 'model_unavailable')
            assert rows(box.db_path, 'news_items') == []
            assert rows(box.db_path, 'daily_events') == []
            assert rows(box.db_path, 'outbox')[0]['status'] == 'sent'

    asyncio.run(run())


def test_send_failure_retry_reuses_saved_payload_without_regenerating(tmp_path, monkeypatch):
    async def run():
        async with morning_stack(tmp_path, monkeypatch, send_statuses=[503, 200]) as (job, box, received, requests, state):
            scheduler = SchedulerService(box.db_path, clock=lambda: NOW)
            with pytest.raises(aiohttp.ClientResponseError):
                await scheduler.run_job('morning_news', job, NOW.date(), now=NOW, window=MORNING_WINDOW)
            assert rows(box.db_path, 'job_runs')[0]['status'] == 'failed'
            assert all(row['pushed_at'] is None for row in rows(box.db_path, 'news_items'))
            assert rows(box.db_path, 'daily_events') == []
            assert await scheduler.run_job('morning_news', job, NOW.date(), now=NOW, window=MORNING_WINDOW)
            assert len(requests) == 1
            assert len(received) == 2
            assert received[0] == received[1]
            assert rows(box.db_path, 'outbox')[0]['attempts'] == 2
            assert rows(box.db_path, 'daily_metrics')[0]['proactive_sent'] == 1
            assert all(row['pushed_at'] is not None for row in rows(box.db_path, 'news_items'))
            assert len(rows(box.db_path, 'daily_events')) == 3

    asyncio.run(run())


@pytest.mark.parametrize('now', [NOW - timedelta(microseconds=1), NOW + timedelta(minutes=90, microseconds=1)])
def test_job_outside_window_does_not_fetch_send_or_write(tmp_path, monkeypatch, now):
    async def run():
        async with morning_stack(tmp_path, monkeypatch) as (job, box, received, requests, state):
            assert await job(now=now) == ''
            assert rows(box.db_path, 'news_items') == []
            assert rows(box.db_path, 'daily_events') == []
            assert rows(box.db_path, 'outbox') == []
            assert not received and not requests

    asyncio.run(run())


def test_clock_is_rechecked_after_generation_to_prevent_late_delivery(tmp_path, monkeypatch):
    async def run():
        async with morning_stack(tmp_path, monkeypatch) as (job, box, received, requests, state):
            times = iter([NOW, NOW + timedelta(minutes=90, microseconds=1)])
            job.clock = lambda: next(times)
            await job()
            assert not received
            assert rows(box.db_path, 'outbox')[0]['status'] == 'missed'
            assert all(row['pushed_at'] is None for row in rows(box.db_path, 'news_items'))
            assert rows(box.db_path, 'daily_events') == []

    asyncio.run(run())


@pytest.mark.parametrize('command', ['/news', '/simulate morning', '/simulate morning --dry-run'])
def test_news_command_runs_real_pipeline_and_deduplicates_inbound(tmp_path, monkeypatch, bot_module, command):
    async def run():
        from src.core.news_commands import NewsCommands
        from test_bot_handlers import event

        async with morning_stack(tmp_path, monkeypatch) as (job, box, received, requests, state):
            monkeypatch.setattr(bot_module.config, 'owner_qq', 'owner')
            bot_module.conversation_service.db_path = box.db_path
            bot_module.conversation_service.clock = lambda: NOW
            job.clock = lambda: NOW
            bot_module.news_commands = NewsCommands(SchedulerService(box.db_path, clock=lambda: NOW), job,
                                                    clock=lambda: NOW)
            incoming = event('owner', command, 'news-command')
            await bot_module.on_private(incoming)
            await bot_module.on_private(incoming)
            assert len(requests) == 1
            assert len(received) == (0 if command.endswith('--dry-run') else 1)
            incoming.api.send_private_plain_text.assert_not_awaited()
            messages = rows(box.db_path, 'messages')
            assert len(messages) == len(received)
            assert all(item['role'] == 'assistant' and item['channel'] == 'outbox' for item in messages)
            if messages:
                assert messages[0]['content'] == json.loads(rows(box.db_path, 'outbox')[0]['payload'])['text']
            assert rows(box.db_path, 'daily_metrics')[0]['commands'] == 1
            if command.endswith('--dry-run'):
                assert rows(box.db_path, 'outbox') == []
                assert rows(box.db_path, 'job_runs') == []
                assert rows(box.db_path, 'news_items') == []
                assert rows(box.db_path, 'daily_events') == []
            else:
                assert len(rows(box.db_path, 'daily_events')) == 3

    asyncio.run(run())


@pytest.mark.parametrize('kind', ['non_owner', 'group', 'missing_id'])
def test_news_rejected_entry_never_generates_or_sends(tmp_path, monkeypatch, bot_module, kind):
    async def run():
        from src.core.news_commands import NewsCommands
        from test_bot_handlers import event

        async with morning_stack(tmp_path, monkeypatch) as (job, box, received, requests, state):
            monkeypatch.setattr(bot_module.config, 'owner_qq', 'owner')
            bot_module.news_commands = NewsCommands(SchedulerService(box.db_path), job, clock=lambda: NOW)
            incoming = event('other' if kind == 'non_owner' else 'owner', '/news',
                             '' if kind == 'missing_id' else 'rejected')
            if kind == 'group':
                incoming.group_id = 'group'
                await bot_module.on_group(incoming)
            else:
                await bot_module.on_private(incoming)
            assert not requests and not received
            incoming.api.send_private_plain_text.assert_not_awaited()
            assert rows(box.db_path, 'outbox') == []

    asyncio.run(run())


def test_startup_registers_morning_and_outbox_worker(tmp_path, monkeypatch, bot_module):
    async def run():
        async with morning_stack(tmp_path, monkeypatch) as (job, box, received, requests, state):
            bot_module.scheduler_service = SchedulerService(box.db_path, clock=lambda: NOW)
            bot_module.morning_job = job
            bot_module.outbox_service = box
            await bot_module.on_startup()
            try:
                scheduled = {entry.id: entry for entry in bot_module.scheduler_service.scheduler.get_jobs()}
                assert set(scheduled) == {'morning_news', 'outbox_flush'}
                assert scheduled['morning_news'].max_instances == 1
                assert scheduled['outbox_flush'].max_instances == 1
                assert scheduled['outbox_flush'].trigger.interval == timedelta(seconds=30)
                assert not received and not requests
            finally:
                await bot_module.scheduler_service.shutdown()

    asyncio.run(run())


def test_dry_run_can_preview_outside_delivery_window(tmp_path, monkeypatch):
    async def run():
        from src.core.news_commands import NewsCommands
        late = NOW.replace(hour=20)
        async with morning_stack(tmp_path, monkeypatch) as (job, box, received, requests, state):
            job.clock = lambda: late
            preview = await job(now=late, dry_run=True)
            assert preview.count('https://example.org/local-news/') == 3
            command = NewsCommands(SchedulerService(box.db_path), job, clock=lambda: late)
            assert await command.execute('/simulate morning --dry-run') is None
            assert len(requests) == 2
            assert not received
            for table in ['news_items', 'outbox', 'job_runs', 'daily_metrics']:
                assert rows(box.db_path, table) == []

    asyncio.run(run())


def test_manual_repeat_after_daily_success_does_not_regenerate(tmp_path, monkeypatch):
    async def run():
        from src.core.news_commands import NewsCommands
        async with morning_stack(tmp_path, monkeypatch) as (job, box, received, requests, state):
            job.clock = lambda: NOW
            command = NewsCommands(SchedulerService(box.db_path, clock=lambda: NOW), job, clock=lambda: NOW)
            assert await command.execute('/news') is None
            assert '已' in await command.execute('/news')
            assert len(requests) == len(received) == 1

    asyncio.run(run())


def test_expired_delivery_is_never_sent_by_periodic_worker(tmp_path, monkeypatch):
    async def run():
        async with morning_stack(tmp_path, monkeypatch, send_statuses=[503]) as (job, box, received, requests, state):
            with pytest.raises(aiohttp.ClientResponseError):
                await job(now=NOW)
            assert await box.flush(now=NOW.replace(hour=10)) == 0
            assert rows(box.db_path, 'outbox')[0]['status'] == 'missed'
            assert rows(box.db_path, 'daily_metrics') == []
            assert all(row['pushed_at'] is None for row in rows(box.db_path, 'news_items'))
            assert rows(box.db_path, 'daily_events') == []
            assert len(received) == len(requests) == 1

    asyncio.run(run())


def test_status_reports_runtime_scheduler_and_next_morning(tmp_path, monkeypatch, bot_module):
    async def run():
        from src.core.status import StatusService
        async with morning_stack(tmp_path, monkeypatch) as (job, box, received, requests, state):
            bot_module.scheduler_service = SchedulerService(box.db_path)
            bot_module.morning_job = job
            bot_module.outbox_service = box
            status = StatusService(box.db_path, runtime_status=bot_module.scheduled_status)
            assert '未启用' in status.render('owner')
            await bot_module.on_startup()
            try:
                text = status.render('owner')
                assert '业务调度：已启用' in text
                assert 'outbox：已启用' in text
                assert '下次早报：' in text
                assert 'Asia/Shanghai' in text
                assert not received and not requests
            finally:
                await bot_module.scheduler_service.shutdown()
            assert '未启用' in status.render('owner')

    asyncio.run(run())


def test_dry_run_input_failure_propagates_without_qq_reply(tmp_path, monkeypatch, bot_module):
    async def run():
        from src.core.news_commands import NewsCommands
        from test_bot_handlers import event
        async with morning_stack(tmp_path, monkeypatch) as (job, box, received, requests, state):
            monkeypatch.setattr(bot_module.config, 'owner_qq', 'owner')
            bot_module.conversation_service.db_path = box.db_path
            bot_module.conversation_service.clock = lambda: NOW
            job.clock = lambda: NOW.replace(tzinfo=None)
            bot_module.news_commands = NewsCommands(SchedulerService(box.db_path), job, clock=lambda: NOW)
            incoming = event('owner', '/simulate morning --dry-run', 'invalid-clock')
            with pytest.raises(ValueError, match='timezone'):
                await bot_module.on_private(incoming)
            incoming.api.send_private_plain_text.assert_not_awaited()
            assert not requests and not received

    asyncio.run(run())


def test_proactive_sender_rejects_non_owner_before_using_qq_api(bot_module, monkeypatch):
    monkeypatch.setattr(bot_module.config, 'owner_qq', 'owner')
    with pytest.raises(ValueError, match='owner'):
        asyncio.run(bot_module.send_proactive('other', 'must not send'))


def test_news_event_failure_rolls_back_ack_without_repeating_remote_send(tmp_path, monkeypatch):
    import sqlite3

    async def run():
        async with morning_stack(tmp_path, monkeypatch) as (job, box, received, requests, state):
            with closing(connect(box.db_path)) as con:
                con.execute("CREATE TRIGGER reject_event BEFORE INSERT ON daily_events BEGIN SELECT RAISE(ABORT, 'reject'); END")
            with pytest.raises(sqlite3.IntegrityError, match='reject'):
                await job(now=NOW)
            assert len(received) == 1
            assert rows(box.db_path, 'outbox')[0]['status'] == 'sending'
            assert rows(box.db_path, 'daily_events') == []
            assert rows(box.db_path, 'daily_metrics') == []
            assert all(row['pushed_at'] is None for row in rows(box.db_path, 'news_items'))
            assert await box.flush(now=NOW + timedelta(seconds=30)) == 0
            assert len(received) == 1

    asyncio.run(run())
