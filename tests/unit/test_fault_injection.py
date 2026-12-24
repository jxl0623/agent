import asyncio
from contextlib import closing
from datetime import date, datetime, timedelta, timezone
from unittest.mock import AsyncMock

import pytest
from test_bot_handlers import bot_module, event
from test_daily_writing import DIARY, QUOTE
from test_outbox import linked_reminder

from src.core.memory import MemoryStore
from src.core.metrics import SHANGHAI, utc_text
from src.core.outbox import OutboxPolicy, OutboxService, reminder_key
from src.core.scheduler import SchedulerService
from src.core.startup import StartupCompensator
from src.jobs.daily_writing import DailyWritingJob
from src.jobs.dreams import DreamJob
from src.storage.db import connect, migrate


DAY = date(2026, 11, 28)
DAY_START = datetime(2026, 11, 28, 23, 50, tzinfo=SHANGHAI)
NEXT_START_UTC = datetime(2026, 11, 28, 16, 5, tzinfo=timezone.utc)
DREAM_CONTENT = (
    f'原始记录中的文字是「{QUOTE}」。在这段虚构联想中，文字像纸片排列成一座书架；'
    '这只是 AI 的意象重组，没有发生真实的身体经历。'
)


class ScriptedLLM:
    def __init__(self, event_id, *effects):
        self.event_id = event_id
        self.effects = list(effects)
        self.calls = []

    async def json_call(self, task, prompt, schema_model, max_tokens, grounding=None):
        self.calls.append(schema_model.__name__)
        effect = self.effects.pop(0) if self.effects else None
        if isinstance(effect, BaseException):
            raise effect
        if schema_model.__name__ == 'DailyWriting':
            payload = {
                'summary': f'当天记录原文：「{QUOTE}」。',
                'diary': DIARY,
                'mood': '认真期待', 'diary_event_ids': [self.event_id],
                'evidence': [{'event_id': self.event_id, 'quote': QUOTE}],
            }
        elif schema_model.__name__ == 'Dream':
            payload = {
                'content': DREAM_CONTENT,
                'evidence': [{'event_id': self.event_id, 'quote': QUOTE}],
            }
        else:
            raise AssertionError(f'unexpected schema: {schema_model.__name__}')
        result = schema_model.model_validate(payload)
        if grounding is not None:
            grounding(result)
        return result


class SwitchSender:
    def __init__(self, *, online=False, marker='network-fault-marker'):
        self.online = online
        self.marker = marker
        self.attempts = 0
        self.delivered = []

    async def __call__(self, user_id, text):
        self.attempts += 1
        if not self.online:
            raise ConnectionError(self.marker)
        self.delivered.append((user_id, text))


def table_rows(path, table, order='rowid'):
    with closing(connect(path)) as con:
        return [dict(row) for row in con.execute(f'SELECT * FROM {table} ORDER BY {order}')]


def database_dump(path):
    with closing(connect(path)) as con:
        return '\n'.join(con.iterdump())


def seeded_db(tmp_path, name='fault.db'):
    path = tmp_path / name
    with closing(connect(path)) as con:
        migrate(con)
        event_id = MemoryStore(con).record_event(
            'owner', 'memo', QUOTE,
            datetime(2026, 11, 28, 21, 0, tzinfo=SHANGHAI).astimezone(timezone.utc),
            'memo', 1,
        )
    return path, event_id


def test_network_failure_retries_once_without_duplicate_delivery_or_side_effects(tmp_path):
    async def run():
        path = tmp_path / 'network-retry.db'
        with closing(connect(path)) as con:
            migrate(con)
            with con:
                news_id = con.execute(
                    "INSERT INTO news_items(title,summary) VALUES ('离线故障标题','离线故障摘要')"
                ).lastrowid
            sender = SwitchSender()
        box = OutboxService(path, sender, clock=lambda: DAY_START)
        due = datetime(2026, 11, 28, 8, 0, tzinfo=SHANGHAI)
        box.enqueue(
            'owner', 'morning_news',
            {'text': '离线故障注入早报', 'news_ids': [news_id]},
            due, DAY.isoformat(),
        )

        with pytest.raises(ConnectionError, match='network-fault-marker'):
            await box.flush(now=due)
        record = table_rows(path, 'outbox')[0]
        assert (record['status'], record['attempts'], record['last_error']) == (
            'failed', 1, 'ConnectionError',
        )
        assert record['sending_since'] is None
        assert table_rows(path, 'daily_metrics') == []
        assert table_rows(path, 'daily_events') == []
        assert table_rows(path, 'news_items')[0]['pushed_at'] is None
        assert 'network-fault-marker' not in database_dump(path)

        sender.online = True
        assert await box.flush(now=due) == 1
        record = table_rows(path, 'outbox')[0]
        assert (record['status'], record['attempts'], record['last_error']) == ('sent', 2, None)
        assert sender.attempts == 2
        assert sender.delivered == [('owner', '离线故障注入早报')]
        assert table_rows(path, 'daily_metrics')[0]['proactive_sent'] == 1
        assert len(table_rows(path, 'daily_events')) == 1
        assert table_rows(path, 'news_items')[0]['pushed_at'] is not None
        assert await box.flush(now=due) == 0
        assert len(sender.delivered) == 1

    asyncio.run(run())


def test_three_network_failures_are_terminal_and_never_counted_as_sent(tmp_path):
    async def run():
        path = tmp_path / 'network-terminal.db'
        with closing(connect(path)) as con:
            migrate(con)
        sender = SwitchSender(marker='terminal-network-marker')
        box = OutboxService(path, sender, clock=lambda: DAY_START)
        due = datetime(2026, 11, 28, 9, 0, tzinfo=SHANGHAI)
        box.enqueue(
            'owner', 'reminder', {'text': '离线提醒', 'reminder_id': 'terminal'},
            due, reminder_key('terminal', due),
        )

        for expected_attempts in range(1, 4):
            with pytest.raises(ConnectionError, match='terminal-network-marker'):
                await box.flush(now=due)
            record = table_rows(path, 'outbox')[0]
            assert (record['status'], record['attempts'], record['last_error']) == (
                'failed', expected_attempts, 'ConnectionError',
            )
            assert record['sending_since'] is None
        assert await box.flush(now=due) == 0
        assert sender.attempts == 3
        assert sender.delivered == []
        assert table_rows(path, 'daily_metrics') == []
        assert table_rows(path, 'daily_events') == []
        assert 'terminal-network-marker' not in database_dump(path)

    asyncio.run(run())


def test_internal_network_failure_is_retried_by_startup_without_rerunning_completed_dream(tmp_path):
    async def run():
        path, event_id = seeded_db(tmp_path, 'internal-network.db')
        scheduler = SchedulerService(path, clock=lambda: DAY_START)
        dream_llm = ScriptedLLM(event_id)
        assert await scheduler.run_job(
            'daily_dream', DreamJob(path, 'owner', dream_llm), DAY,
            now=datetime(2026, 11, 28, 23, 45, tzinfo=SHANGHAI),
        )

        marker = 'internal-network-private-marker'
        failed_llm = ScriptedLLM(event_id, ConnectionError(marker))
        with pytest.raises(ConnectionError, match=marker):
            await scheduler.run_job(
                'daily_writing', DailyWritingJob(path, 'owner', failed_llm), DAY,
                now=DAY_START,
            )
        records = {row['job']: row for row in table_rows(path, 'job_runs')}
        assert records['daily_writing']['status'] == 'failed'
        assert records['daily_writing']['error'] == 'ConnectionError'
        assert table_rows(path, 'diaries') == []
        assert table_rows(path, 'daily_summaries') == []
        assert len(table_rows(path, 'dreams')) == 1
        assert marker not in database_dump(path)

        recovered_llm = ScriptedLLM(event_id)
        forbidden_dream_llm = ScriptedLLM(event_id, AssertionError('completed dream reran'))
        result = await StartupCompensator(SchedulerService(path), [
            ('daily_writing', DailyWritingJob(path, 'owner', recovered_llm)),
            ('daily_dream', DreamJob(path, 'owner', forbidden_dream_llm)),
        ]).run(now=NEXT_START_UTC)
        assert result['outcomes'] == {'daily_writing': 'success', 'daily_dream': 'skipped'}
        assert recovered_llm.calls == ['DailyWriting']
        assert forbidden_dream_llm.calls == []
        assert len(table_rows(path, 'diaries')) == 1
        assert len(table_rows(path, 'daily_summaries')) == 1
        assert len(table_rows(path, 'dreams')) == 1
        records = {row['job']: row for row in table_rows(path, 'job_runs')}
        assert records['daily_writing']['status'] == 'success'
        assert records['daily_writing']['error'] is None
        assert len(records) == 2

    asyncio.run(run())


def test_cancelled_send_is_not_retried_and_stale_recovery_unblocks_next_reminder(tmp_path):
    async def run():
        path = tmp_path / 'cancel-timeout.db'
        with closing(connect(path)) as con:
            migrate(con)
        started = asyncio.Event()
        calls = []

        async def sender(user_id, text):
            calls.append((user_id, text))
            if len(calls) == 1:
                started.set()
                await asyncio.Event().wait()

        box = OutboxService(path, sender)
        due = datetime(2026, 11, 28, 9, 0, tzinfo=SHANGHAI)
        _, stale_id = linked_reminder(box, due, reminder_id=801)
        linked_reminder(box, due, reminder_id=802)

        task = asyncio.create_task(box.flush(now=due))
        await asyncio.wait_for(started.wait(), 2)
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task
        stale = table_rows(path, 'outbox')[0]
        assert stale['status'] == 'sending'
        assert stale['attempts'] == 1
        assert stale['sending_since'] == utc_text(due)

        before_threshold = due + timedelta(seconds=299, microseconds=999999)
        assert await box.flush(now=before_threshold) == 0
        assert len(calls) == 1
        assert table_rows(path, 'outbox')[0]['status'] == 'sending'

        threshold = due + timedelta(seconds=300)
        assert await box.flush(now=threshold) == 1
        outbox = table_rows(path, 'outbox')
        assert (outbox[0]['id'], outbox[0]['status'], outbox[0]['attempts']) == (
            stale_id, 'failed', 3,
        )
        assert outbox[0]['last_error'] == 'StaleSending'
        assert outbox[0]['sending_since'] is None
        assert outbox[1]['status'] == 'sent'
        assert [row['status'] for row in table_rows(path, 'reminders')] == ['missed', 'sent']
        assert len(calls) == 2
        assert await box.flush(now=threshold) == 0
        assert len(calls) == 2

    asyncio.run(run())


def test_internal_timeout_retries_to_one_successful_artifact_and_receipt(tmp_path):
    async def run():
        path, event_id = seeded_db(tmp_path, 'internal-timeout.db')
        marker = 'timeout-private-marker'
        timeout_llm = ScriptedLLM(event_id, TimeoutError(marker))
        scheduler = SchedulerService(path)
        with pytest.raises(TimeoutError, match=marker):
            await scheduler.run_job(
                'daily_dream', DreamJob(path, 'owner', timeout_llm), DAY,
                now=datetime(2026, 11, 28, 23, 45, tzinfo=SHANGHAI),
            )
        assert table_rows(path, 'dreams') == []
        record = table_rows(path, 'job_runs')[0]
        assert (record['status'], record['error']) == ('failed', 'TimeoutError')
        assert marker not in database_dump(path)

        recovered_llm = ScriptedLLM(event_id)
        compensator = StartupCompensator(
            SchedulerService(path),
            [('daily_dream', DreamJob(path, 'owner', recovered_llm))],
        )
        first = await compensator.run(now=NEXT_START_UTC)
        second = await compensator.run(now=NEXT_START_UTC)
        assert first['outcomes'] == {'daily_dream': 'success'}
        assert second['outcomes'] == {'daily_dream': 'skipped'}
        assert recovered_llm.calls == ['Dream']
        assert len(table_rows(path, 'dreams')) == 1
        records = table_rows(path, 'job_runs')
        assert len(records) == 1
        assert records[0]['status'] == 'success'
        assert records[0]['error'] is None

    asyncio.run(run())


def test_concurrent_same_job_creates_one_outbox_row_and_one_delivery(tmp_path):
    async def run():
        path = tmp_path / 'duplicate-job.db'
        with closing(connect(path)) as con:
            migrate(con)
        delivered = []
        box = OutboxService(path, lambda user_id, text: _record(delivered, user_id, text))
        started, release = asyncio.Event(), asyncio.Event()
        calls = 0
        due = datetime(2026, 11, 28, 9, 0, tzinfo=SHANGHAI)

        async def job(*, now, dry_run):
            nonlocal calls
            calls += 1
            box.enqueue(
                'owner', 'reminder', {'text': '单次任务提醒', 'reminder_id': 'job'},
                due, reminder_key('job', due),
            )
            started.set()
            await release.wait()
            await box.flush(now=due)

        first_service = SchedulerService(path)
        second_service = SchedulerService(path)
        first = asyncio.create_task(first_service.run_job('duplicate_job', job, DAY, now=due))
        await asyncio.wait_for(started.wait(), 2)
        assert not await second_service.run_job('duplicate_job', job, DAY, now=due)
        release.set()
        assert await first
        assert not await second_service.run_job('duplicate_job', job, DAY, now=due)
        assert calls == 1
        assert delivered == [('owner', '单次任务提醒')]
        assert len(table_rows(path, 'outbox')) == 1
        assert table_rows(path, 'outbox')[0]['status'] == 'sent'
        records = table_rows(path, 'job_runs')
        assert len(records) == 1 and records[0]['status'] == 'success'

    async def _record(target, user_id, text):
        target.append((user_id, text))

    asyncio.run(run())


def test_duplicate_text_and_command_deliveries_have_single_effect(bot_module, monkeypatch):
    async def run():
        monkeypatch.setattr(bot_module.config, 'owner_qq', 'owner')
        now = datetime(2026, 11, 28, 12, 0, tzinfo=SHANGHAI)
        bot_module.conversation_service.clock = lambda: now
        chat = AsyncMock(return_value='离线重复测试回复')
        monkeypatch.setattr(bot_module.llm_client, 'chat_with_context', chat)

        first_text = event('owner', '离线重复测试文本', 'fault-text-id')
        duplicate_text = event('owner', '离线重复测试文本', 'fault-text-id')
        first_command = event('owner', '/help', 'fault-command-id')
        duplicate_command = event('owner', '/help', 'fault-command-id')
        await bot_module.on_private(first_text)
        await bot_module.on_private(duplicate_text)
        await bot_module.on_private(first_command)
        await bot_module.on_private(duplicate_command)

        assert chat.await_count == 1
        first_text.api.send_private_plain_text.assert_awaited_once()
        duplicate_text.api.send_private_plain_text.assert_not_awaited()
        first_command.api.send_private_plain_text.assert_awaited_once()
        duplicate_command.api.send_private_plain_text.assert_not_awaited()
        path = bot_module.conversation_service.db_path
        assert len(table_rows(path, 'messages')) == 2
        assert len(table_rows(path, 'daily_events')) == 1
        metrics = table_rows(path, 'daily_metrics')[0]
        assert (metrics['user_messages'], metrics['bot_messages'], metrics['commands']) == (1, 1, 1)
        with closing(connect(path)) as con:
            receipts = con.execute(
                "SELECT count(*) FROM agent_state WHERE key LIKE 'metrics_command:%'"
            ).fetchone()[0]
        assert receipts == 1

    asyncio.run(run())


def test_cross_midnight_startup_recovers_only_yesterday_and_never_replays_social_messages(tmp_path):
    async def run():
        path, event_id = seeded_db(tmp_path, 'cross-midnight-startup.db')
        llm = ScriptedLLM(event_id)
        scheduler = SchedulerService(path)
        sent = []

        async def sender(user_id, text):
            sent.append((user_id, text))

        box = OutboxService(path, sender)
        morning_due = datetime(2026, 11, 28, 8, 0, tzinfo=SHANGHAI)
        bedtime_due = datetime(2026, 11, 28, 22, 0, tzinfo=SHANGHAI)
        reminder_due = datetime(2026, 11, 29, 0, 0, tzinfo=SHANGHAI)
        box.enqueue('owner', 'morning_news', {'text': '过期早报'}, morning_due, DAY.isoformat())
        box.enqueue('owner', 'bedtime_review', {'text': '过期回顾'}, bedtime_due, DAY.isoformat())
        linked_reminder(box, reminder_due, reminder_id=901)

        jobs = [
            ('daily_writing', DailyWritingJob(path, 'owner', llm)),
            ('daily_dream', DreamJob(path, 'owner', llm)),
        ]
        first = await StartupCompensator(scheduler, jobs).run(now=NEXT_START_UTC)
        assert first == {
            'date': DAY.isoformat(),
            'recovered_running': 0,
            'outcomes': {'daily_writing': 'success', 'daily_dream': 'success'},
        }
        assert [row['status'] for row in table_rows(path, 'outbox')] == [
            'pending', 'pending', 'pending',
        ]
        assert sent == []

        assert await box.flush(now=NEXT_START_UTC) == 1
        assert [row['status'] for row in table_rows(path, 'outbox')] == [
            'missed', 'missed', 'sent',
        ]
        assert [row['status'] for row in table_rows(path, 'reminders')] == ['sent']
        assert sent == [('owner', '提醒内容')]
        metrics = table_rows(path, 'daily_metrics')
        assert len(metrics) == 1
        assert metrics[0]['user_messages'] == 0
        assert metrics[0]['bot_messages'] == 1
        assert metrics[0]['proactive_sent'] == 0
        assert [row['content'] for row in table_rows(path, 'messages')] == ['提醒内容']

        calls_after_first = list(llm.calls)
        second = await StartupCompensator(SchedulerService(path), jobs).run(now=NEXT_START_UTC)
        assert second['outcomes'] == {'daily_writing': 'skipped', 'daily_dream': 'skipped'}
        assert llm.calls == calls_after_first == ['DailyWriting', 'Dream']
        assert await box.flush(now=NEXT_START_UTC) == 0
        assert sent == [('owner', '提醒内容')]
        assert len(table_rows(path, 'diaries')) == 1
        assert len(table_rows(path, 'daily_summaries')) == 1
        assert len(table_rows(path, 'dreams')) == 1
        assert {row['date'] for row in table_rows(path, 'diaries')} == {DAY.isoformat()}
        assert {row['date'] for row in table_rows(path, 'dreams')} == {DAY.isoformat()}
        job_runs = table_rows(path, 'job_runs', 'job,run_date')
        assert {(row['job'], row['run_date']) for row in job_runs} == {
            ('daily_writing', DAY.isoformat()), ('daily_dream', DAY.isoformat()),
        }

    asyncio.run(run())


def test_job_crossing_midnight_keeps_starting_day_for_artifacts_and_receipt(tmp_path):
    async def run():
        path, event_id = seeded_db(tmp_path, 'job-cross-midnight.db')
        before_midnight = datetime(2026, 11, 28, 23, 59, tzinfo=SHANGHAI)
        after_midnight = datetime(2026, 11, 29, 0, 1, tzinfo=SHANGHAI)
        times = iter([before_midnight, after_midnight])
        scheduler = SchedulerService(path, clock=lambda: next(times))
        llm = ScriptedLLM(event_id)
        assert await scheduler.run_job(
            'daily_writing', DailyWritingJob(path, 'owner', llm), DAY
        )
        assert table_rows(path, 'diaries')[0]['date'] == DAY.isoformat()
        assert table_rows(path, 'daily_summaries')[0]['date'] == DAY.isoformat()
        record = table_rows(path, 'job_runs')[0]
        assert record['run_date'] == DAY.isoformat()
        assert record['started_at'] == utc_text(before_midnight)
        assert record['finished_at'] == utc_text(after_midnight)
        assert record['status'] == 'success'

    asyncio.run(run())


def test_concurrent_duplicate_enqueue_and_flush_deliver_once_and_count_once(tmp_path):
    async def run():
        path = tmp_path / 'concurrent-outbox.db'
        with closing(connect(path)) as con:
            migrate(con)
        started, release = asyncio.Event(), asyncio.Event()
        delivered = []

        async def sender(user_id, text):
            delivered.append((user_id, text))
            started.set()
            await release.wait()

        first_box = OutboxService(path, sender)
        second_box = OutboxService(path, sender)
        due = datetime(2026, 11, 28, 8, 0, tzinfo=SHANGHAI)
        ids = await asyncio.gather(
            asyncio.to_thread(first_box.enqueue, 'owner', 'share', {'text': '首次负载'}, due, 'same-key'),
            asyncio.to_thread(second_box.enqueue, 'owner', 'share', {'text': '重复负载'}, due, 'same-key'),
        )
        assert ids[0] == ids[1]
        assert len(table_rows(path, 'outbox')) == 1

        first = asyncio.create_task(first_box.flush(now=due))
        second = asyncio.create_task(second_box.flush(now=due))
        await asyncio.wait_for(started.wait(), 2)
        assert sum(row['status'] == 'sending' for row in table_rows(path, 'outbox')) == 1
        release.set()
        results = await asyncio.gather(first, second)
        assert sorted(results) == [0, 1]
        assert len(delivered) == 1
        assert table_rows(path, 'outbox')[0]['status'] == 'sent'
        assert table_rows(path, 'outbox')[0]['attempts'] == 1
        assert table_rows(path, 'daily_metrics')[0]['proactive_sent'] == 1
        assert await first_box.flush(now=due) == 0
        assert len(delivered) == 1

    asyncio.run(run())


def test_cross_midnight_outbox_skips_social_and_defers_disabled_night_reminder(tmp_path):
    async def run():
        path = tmp_path / 'cross-midnight-outbox.db'
        with closing(connect(path)) as con:
            migrate(con)
        delivered = []

        async def sender(user_id, text):
            delivered.append((user_id, text))

        box = OutboxService(
            path, sender,
            policy=OutboxPolicy(reminder_allow_quiet_hours=False),
        )
        social_due = datetime(2026, 11, 28, 1, 0, tzinfo=SHANGHAI)
        reminder_due = datetime(2026, 11, 29, 1, 0, tzinfo=SHANGHAI)
        box.enqueue('owner', 'share', {'text': '夜间社交消息'}, social_due, 'night-social')
        linked_reminder(box, reminder_due, reminder_id=1001)

        before_eight = datetime(2026, 11, 29, 7, 59, tzinfo=SHANGHAI)
        at_eight = datetime(2026, 11, 29, 8, 0, tzinfo=SHANGHAI)
        assert await box.flush(now=before_eight) == 0
        assert [row['status'] for row in table_rows(path, 'outbox')] == ['skipped', 'pending']
        assert delivered == []
        assert await box.flush(now=at_eight) == 1
        assert [row['status'] for row in table_rows(path, 'outbox')] == ['skipped', 'sent']
        assert [row['status'] for row in table_rows(path, 'reminders')] == ['sent']
        assert delivered == [('owner', '提醒内容')]
        metrics = table_rows(path, 'daily_metrics')
        assert len(metrics) == 1
        assert metrics[0]['user_messages'] == 0
        assert metrics[0]['bot_messages'] == 1
        assert metrics[0]['proactive_sent'] == 0
        assert [row['content'] for row in table_rows(path, 'messages')] == ['提醒内容']
        assert await box.flush(now=at_eight) == 0
        assert len(delivered) == 1

    asyncio.run(run())
