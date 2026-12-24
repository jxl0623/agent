import asyncio
from contextlib import asynccontextmanager
from datetime import datetime, timedelta, timezone
import socket

import aiohttp
from aiohttp import web
import pytest

from src.core.metrics import utc_text
from src.core.outbox import (
    STALE_SENDING_SECONDS, OutboxPolicy, OutboxService, reminder_key,
)
from src.storage.db import connect, migrate


SHANGHAI = timezone(timedelta(hours=8))
DAY = '2026-11-25'


def at(hour, minute=0, *, day=25):
    return datetime(2026, 11, day, hour, minute, tzinfo=SHANGHAI)


@asynccontextmanager
async def delivery(statuses=(), *, started=None, release=None):
    received = []

    async def handler(request):
        received.append(await request.json())
        if started is not None:
            started.set()
        if release is not None:
            await release.wait()
        status = statuses[min(len(received) - 1, len(statuses) - 1)] if statuses else 200
        return web.Response(status=status, text='local delivery response')

    app = web.Application()
    app.router.add_post('/send', handler)
    runner = web.AppRunner(app)
    await runner.setup()
    sock = socket.socket()
    sock.bind(('127.0.0.1', 0))
    sock.setblocking(False)
    port = sock.getsockname()[1]
    try:
        await web.SockSite(runner, sock).start()
        async with aiohttp.ClientSession() as session:
            async def send(user_id, text):
                async with session.post(f'http://127.0.0.1:{port}/send', json={'user_id': user_id, 'text': text}) as response:
                    response.raise_for_status()
            yield send, received
    finally:
        if release is not None:
            release.set()
        await runner.cleanup()


def service(tmp_path, sender, **kwargs):
    path = tmp_path / 'outbox.db'
    con = connect(path)
    try:
        migrate(con)
    finally:
        con.close()
    return OutboxService(path, sender, **kwargs)


def rows(path, table='outbox'):
    con = connect(path)
    try:
        return [dict(row) for row in con.execute(f'SELECT * FROM {table} ORDER BY rowid')]
    finally:
        con.close()


def remind(box, reminder_id, due):
    return box.enqueue('owner', 'reminder', {'text': '提醒内容', 'reminder_id': reminder_id}, due, reminder_key(reminder_id, due))


@pytest.mark.parametrize('kind,hour', [('morning_news', 8), ('bedtime_review', 22)])
def test_daily_idempotency_survives_restart_and_keeps_first_payload(tmp_path, kind, hour):
    async def run():
        async with delivery() as (send, received):
            box = service(tmp_path, send)
            first = box.enqueue('owner', kind, {'text': 'first'}, at(hour), DAY)
            second = box.enqueue('owner', kind, {'text': 'second'}, at(hour), DAY)
            assert first == second
            assert await box.flush(now=at(hour)) == 1
            restarted = OutboxService(box.db_path, send)
            assert await restarted.flush(now=at(hour)) == 0
            assert restarted.enqueue('owner', kind, {'text': 'third'}, at(hour), DAY) == first
        assert received == [{'user_id': 'owner', 'text': 'first'}]
        assert rows(box.db_path)[0]['status'] == 'sent'
        assert rows(box.db_path)[0]['sending_since'] is None
        assert rows(box.db_path, 'daily_metrics')[0]['proactive_sent'] == 1
        assert rows(box.db_path, 'job_runs') == []

    asyncio.run(run())


def test_reminder_keys_distinguish_ids_and_reschedules_without_social_interval(tmp_path):
    async def run():
        async with delivery() as (send, received):
            box = service(tmp_path, send)
            one = remind(box, 'r1', at(9))
            assert remind(box, 'r1', at(9)) == one
            two = remind(box, 'r2', at(9))
            rescheduled = remind(box, 'r1', at(9, 2))
            assert len({one, two, rescheduled}) == 3
            assert await box.flush(now=at(9, 5)) == 3
        assert len(received) == 3
        assert all(row['status'] == 'sent' for row in rows(box.db_path))
        metrics = rows(box.db_path, 'daily_metrics')
        assert metrics[0]['proactive_sent'] == 0
        assert metrics[0]['bot_messages'] == 3

    asyncio.run(run())


@pytest.mark.parametrize('kind', ['morning_news', 'bedtime_review', 'share', 'proactive_chat'])
def test_quiet_hours_skip_all_social_kinds(tmp_path, kind):
    async def run():
        async with delivery() as (send, received):
            box = service(tmp_path, send)
            key = DAY if kind in {'morning_news', 'bedtime_review'} else 'event-1'
            box.enqueue('owner', kind, {'text': 'quiet'}, at(1), key)
            assert await box.flush(now=at(1)) == 0
        assert received == []
        assert rows(box.db_path)[0]['status'] == 'skipped'

    asyncio.run(run())


def test_social_due_in_quiet_hours_is_not_delivered_late(tmp_path):
    async def run():
        async with delivery() as (send, received):
            box = service(tmp_path, send)
            box.enqueue('owner', 'share', {'text': 'night'}, at(1), 'event-1')
            assert await box.flush(now=at(8)) == 0
        assert not received
        assert rows(box.db_path)[0]['status'] == 'skipped'

    asyncio.run(run())


def test_reminder_quiet_hours_default_allows_delivery(tmp_path):
    async def run():
        async with delivery() as (send, received):
            box = service(tmp_path, send)
            remind(box, 'r1', at(1))
            assert await box.flush(now=at(1)) == 1
        assert len(received) == 1

    asyncio.run(run())


@pytest.mark.parametrize('minute,expected', [(0, 'sent'), (30, 'sent'), (31, 'missed')])
def test_disabled_night_reminder_shifts_due_and_grace_to_eight(tmp_path, minute, expected):
    async def run():
        policy = OutboxPolicy(reminder_allow_quiet_hours=False)
        async with delivery() as (send, received):
            box = service(tmp_path, send, policy=policy)
            first = remind(box, 'r1', at(1))
            assert remind(box, 'r1', at(1)) == first
            assert await box.flush(now=at(7, 59)) == 0
            assert await box.flush(now=at(8, minute)) == (expected == 'sent')
        record = rows(box.db_path)[0]
        assert datetime.fromisoformat(record['due_at']) == at(8)
        assert record['status'] == expected
        assert len(received) == (expected == 'sent')

    asyncio.run(run())


@pytest.mark.parametrize('kind,start,end', [('morning_news', at(8), at(9, 30)), ('bedtime_review', at(22), at(23, 30))])
@pytest.mark.parametrize('position', ['before', 'start', 'end', 'expired'])
def test_daily_window_boundaries(tmp_path, kind, start, end, position):
    async def run():
        times = {'before': start - timedelta(microseconds=1), 'start': start,
                 'end': end, 'expired': end + timedelta(microseconds=1)}
        async with delivery() as (send, received):
            box = service(tmp_path, send)
            box.enqueue('owner', kind, {'text': kind}, start, DAY)
            sent = await box.flush(now=times[position])
        assert sent == (position in {'start', 'end'})
        expected = {'before': 'pending', 'start': 'sent', 'end': 'sent', 'expired': 'missed'}
        assert rows(box.db_path)[0]['status'] == expected[position]
        assert len(received) == sent

    asyncio.run(run())


@pytest.mark.parametrize('cap', [3, 4])
def test_social_daily_cap_and_reminder_separate_budget(tmp_path, cap):
    async def run():
        async with delivery() as (send, received):
            box = service(tmp_path, send, policy=OutboxPolicy(social_daily_cap=cap))
            for index in range(cap + 1):
                due = at(8) + timedelta(minutes=90 * index)
                box.enqueue('owner', 'share', {'text': 'social'}, due, f'event-{index}')
                assert await box.flush(now=due) == (index < cap)
            last = due
            remind(box, 'r1', last)
            assert await box.flush(now=last) == 1
        records = rows(box.db_path)
        assert sum(row['status'] == 'sent' and row['kind'] != 'reminder' for row in records) == cap
        assert records[-2]['status'] == 'skipped'
        assert records[-1]['status'] == 'sent'
        assert rows(box.db_path, 'daily_metrics')[0]['proactive_sent'] == cap
        assert len(received) == cap + 1

    asyncio.run(run())


@pytest.mark.parametrize('offset,expected', [(timedelta(minutes=90), 'sent'), (timedelta(minutes=90, microseconds=-1), 'skipped')])
def test_social_interval_boundary(tmp_path, offset, expected):
    async def run():
        async with delivery() as (send, received):
            box = service(tmp_path, send)
            box.enqueue('owner', 'share', {'text': 'first'}, at(8), 'event-1')
            assert await box.flush(now=at(8)) == 1
            due = at(8) + offset
            box.enqueue('owner', 'proactive_chat', {'text': 'second'}, due, 'event-2')
            assert await box.flush(now=due) == (expected == 'sent')
        assert rows(box.db_path)[1]['status'] == expected

    asyncio.run(run())


def test_reminder_cap_is_independent_of_social_quota(tmp_path):
    async def run():
        async with delivery() as (send, received):
            box = service(tmp_path, send)
            for index in range(21):
                remind(box, f'r{index}', at(9))
            assert await box.flush(now=at(9)) == 20
            box.enqueue('owner', 'share', {'text': 'social'}, at(9), 'event-1')
            assert await box.flush(now=at(9)) == 1
        assert len(received) == 21
        assert rows(box.db_path)[20]['status'] == 'skipped'
        assert rows(box.db_path, 'daily_metrics')[0]['proactive_sent'] == 1

    asyncio.run(run())


def test_failed_delivery_is_persisted_and_stops_after_three_total_attempts(tmp_path):
    async def run():
        async with delivery([503]) as (send, received):
            box = service(tmp_path, send)
            remind(box, 'r1', at(9))
            for attempt in range(1, 4):
                with pytest.raises(aiohttp.ClientResponseError):
                    await box.flush(now=at(9))
                record = rows(box.db_path)[0]
                assert record['status'] == 'failed'
                assert record['attempts'] == attempt
                assert record['last_error'] == 'ClientResponseError'
                assert record['sending_since'] is None
            assert await box.flush(now=at(9)) == 0
            assert await box.flush(now=at(10)) == 0
        assert len(received) == 3
        assert rows(box.db_path)[0]['status'] == 'failed'
        assert rows(box.db_path, 'daily_metrics') == []

    asyncio.run(run())


def test_failed_delivery_recovers_without_counting_failure_as_sent(tmp_path):
    async def run():
        async with delivery([503, 200]) as (send, received):
            box = service(tmp_path, send)
            box.enqueue('owner', 'share', {'text': 'recover'}, at(8), 'event-1')
            with pytest.raises(aiohttp.ClientResponseError):
                await box.flush(now=at(8))
            assert rows(box.db_path, 'daily_metrics') == []
            assert await box.flush(now=at(8)) == 1
            assert await box.flush(now=at(8)) == 0
        record = rows(box.db_path)[0]
        assert record['attempts'] == 2
        assert record['last_error'] is None
        assert record['status'] == 'sent'
        assert rows(box.db_path, 'daily_metrics')[0]['proactive_sent'] == 1

    asyncio.run(run())


def test_failed_delivery_is_missed_if_retry_window_expires(tmp_path):
    async def run():
        async with delivery([503]) as (send, received):
            box = service(tmp_path, send)
            box.enqueue('owner', 'morning_news', {'text': 'news'}, at(9, 30), DAY)
            with pytest.raises(aiohttp.ClientResponseError):
                await box.flush(now=at(9, 30))
            assert await box.flush(now=at(9, 30) + timedelta(microseconds=1)) == 0
        assert len(received) == 1
        assert rows(box.db_path)[0]['status'] == 'missed'
        assert rows(box.db_path)[0]['attempts'] == 1

    asyncio.run(run())


@pytest.mark.parametrize('state', ['sent', 'missed', 'skipped', 'cancelled', 'sending'])
def test_terminal_or_inflight_rows_are_not_sent(tmp_path, state):
    async def run():
        async with delivery() as (send, received):
            box = service(tmp_path, send)
            item_id = remind(box, 'r1', at(9))
            con = connect(box.db_path)
            try:
                with con:
                    con.execute(
                        'UPDATE outbox SET status=?,sending_since=? WHERE id=?',
                        (state, utc_text(at(9)) if state == 'sending' else None, item_id),
                    )
            finally:
                con.close()
            assert await box.flush(now=at(9)) == 0
        assert received == []
        assert rows(box.db_path)[0]['status'] == state
        assert rows(box.db_path, 'job_runs') == []

    asyncio.run(run())


def test_only_sent_rows_consume_quota_and_users_are_isolated(tmp_path):
    async def run():
        async with delivery() as (send, received):
            box = service(tmp_path, send, policy=OutboxPolicy(social_daily_cap=1))
            for index, state in enumerate(['skipped', 'missed', 'cancelled']):
                item_id = box.enqueue('owner', 'share', {'text': state}, at(8), str(index))
                con = connect(box.db_path)
                try:
                    with con:
                        con.execute('UPDATE outbox SET status=? WHERE id=?', (state, item_id))
                finally:
                    con.close()
            box.enqueue('owner', 'share', {'text': 'owner'}, at(8), 'new')
            box.enqueue('other', 'share', {'text': 'other'}, at(8), 'new')
            assert await box.flush(now=at(8)) == 2
        assert {item['user_id'] for item in received} == {'owner', 'other'}
        assert all(item['proactive_sent'] == 1 for item in rows(box.db_path, 'daily_metrics'))

    asyncio.run(run())


def test_shanghai_day_reset_and_cross_midnight_social_interval(tmp_path):
    async def run():
        async with delivery() as (send, received):
            box = service(tmp_path, send, policy=OutboxPolicy(social_daily_cap=1))
            box.enqueue('owner', 'share', {'text': 'yesterday'}, at(23, 59), 'yesterday')
            assert await box.flush(now=at(23, 59)) == 1
            box.enqueue('owner', 'share', {'text': 'today'}, at(8, day=26), 'today')
            assert await box.flush(now=at(8, day=26)) == 1
        assert [row['date'] for row in rows(box.db_path, 'daily_metrics')] == ['2026-11-25', '2026-11-26']
        assert all(row['proactive_sent'] == 1 for row in rows(box.db_path, 'daily_metrics'))

    asyncio.run(run())


def test_dry_run_does_not_send_claim_or_update_metrics(tmp_path):
    async def run():
        async with delivery() as (send, received):
            box = service(tmp_path, send, clock=lambda: at(9))
            remind(box, 'r1', at(9))
            before = rows(box.db_path)
            assert await box.flush(dry_run=True) == 0
            assert rows(box.db_path) == before
            assert rows(box.db_path, 'daily_metrics') == []
            assert not received
            assert await box.flush() == 1

    asyncio.run(run())


def test_concurrent_flushes_claim_one_user_and_recheck_quota(tmp_path):
    async def run():
        started, release = asyncio.Event(), asyncio.Event()
        async with delivery(started=started, release=release) as (send, received):
            box = service(tmp_path, send, policy=OutboxPolicy(social_daily_cap=1))
            box.enqueue('owner', 'share', {'text': 'one'}, at(8), 'one')
            box.enqueue('owner', 'share', {'text': 'two'}, at(8), 'two')
            other = OutboxService(box.db_path, send, policy=box.policy)
            first = asyncio.create_task(box.flush(now=at(8)))
            try:
                await asyncio.wait_for(started.wait(), 2)
                assert await other.flush(now=at(8)) == 0
                assert len(received) == 1
                assert rows(box.db_path)[0]['status'] == 'sending'
                assert rows(box.db_path)[0]['sending_since'] == utc_text(at(8))
                release.set()
                assert await first == 1
            finally:
                release.set()
                await first
        assert len(received) == 1
        assert [row['status'] for row in rows(box.db_path)] == ['sent', 'skipped']
        assert all(row['sending_since'] is None for row in rows(box.db_path))

    asyncio.run(run())


def test_cancelled_flush_preserves_inflight_claim_and_propagates(tmp_path):
    async def run():
        started, release = asyncio.Event(), asyncio.Event()
        async with delivery(started=started, release=release) as (send, received):
            box = service(tmp_path, send)
            remind(box, 'r1', at(9))
            task = asyncio.create_task(box.flush(now=at(9)))
            try:
                await asyncio.wait_for(started.wait(), 2)
                task.cancel()
                with pytest.raises(asyncio.CancelledError):
                    await task
                assert rows(box.db_path)[0]['status'] == 'sending'
                assert rows(box.db_path)[0]['sending_since'] == utc_text(at(9))
                assert await box.flush(now=at(9)) == 0
            finally:
                release.set()
        assert len(received) == 1

    asyncio.run(run())


@pytest.mark.parametrize('kwargs', [
    {'social_daily_cap': 5}, {'social_daily_cap': -1},
    {'reminder_daily_cap': -1}, {'reminder_grace_minutes': 0},
])
def test_invalid_policy_fails_fast(kwargs):
    with pytest.raises(ValueError):
        OutboxPolicy(**kwargs)


def test_bad_keys_payloads_and_naive_times_fail_before_writing(tmp_path):
    async def run():
        async with delivery() as (send, received):
            box = service(tmp_path, send)
            invalid = [
                ('owner', 'unknown', {'text': 'x'}, at(9), 'x'),
                ('owner', 'morning_news', {'text': 'x'}, at(9), '2026-11-24'),
                ('owner', 'reminder', {'text': 'x', 'reminder_id': 'r1'}, at(9), DAY),
                ('owner', 'share', {}, at(9), 'event'),
                ('owner', 'share', {'text': 'x'}, at(9).replace(tzinfo=None), 'event'),
                ('owner', 'share', {'text': 'x'}, at(9), ''),
            ]
            for arguments in invalid:
                with pytest.raises(ValueError):
                    box.enqueue(*arguments)
            with pytest.raises(ValueError):
                await box.flush(now=at(9).replace(tzinfo=None))
        assert rows(box.db_path) == []
        assert received == []

    asyncio.run(run())

@pytest.mark.parametrize('due_hour,expected', [(23, 'missed'), (None, 'pending')])
def test_disabled_night_reminder_never_sends_after_midnight(tmp_path, due_hour, expected):
    async def run():
        async with delivery() as (send, received):
            box = service(tmp_path, send, policy=OutboxPolicy(reminder_allow_quiet_hours=False))
            due = at(23) if due_hour is not None else at(23, 59)
            item_id = remind(box, 'late', due)
            assert await box.flush(now=at(0, 5, day=26)) == 0
            record = rows(box.db_path)[0]
            assert record['status'] == expected
            if expected == 'pending':
                assert datetime.fromisoformat(record['due_at']) == at(8, day=26)
                assert remind(box, 'late', due) == item_id
                assert await box.flush(now=at(8, day=26)) == 1
                assert len(received) == 1
            else:
                assert not received

    asyncio.run(run())


def test_night_policy_is_rechecked_for_previously_enqueued_reminder(tmp_path):
    async def run():
        async with delivery() as (send, received):
            box = service(tmp_path, send)
            remind(box, 'night', at(1))
            restarted = OutboxService(box.db_path, send, policy=OutboxPolicy(reminder_allow_quiet_hours=False))
            assert await restarted.flush(now=at(7, 59)) == 0
            assert datetime.fromisoformat(rows(box.db_path)[0]['due_at']) == at(8)
            assert await restarted.flush(now=at(8)) == 1
        assert len(received) == 1

    asyncio.run(run())


def test_sqlite_writer_contention_does_not_block_event_loop(tmp_path):
    async def run():
        async with delivery() as (send, received):
            box = service(tmp_path, send)
            remind(box, 'r1', at(9))
            blocker = connect(box.db_path)
            blocker.execute('BEGIN IMMEDIATE')
            task = asyncio.create_task(box.flush(now=at(9)))
            try:
                # Only the worker may wait on SQLite; this timer must be able to release it.
                await asyncio.sleep(0.05)
                blocker.rollback()
                assert await task == 1
            finally:
                blocker.close()
                await task
        assert len(received) == 1

    asyncio.run(run())


def linked_reminder(box, due, reminder_id=101):
    key = reminder_key(str(reminder_id), due)
    outbox_id = box.enqueue(
        "owner", "reminder", {"text": "提醒内容", "reminder_id": reminder_id}, due, key
    )
    with connect(box.db_path) as con:
        user_id = con.execute("SELECT id FROM users WHERE qq='owner'").fetchone()[0]
        con.execute(
            "INSERT INTO reminders(id,user_id,content,due_at,idem_key,created_at,updated_at) "
            "VALUES (?,?,?,?,?,?,?)",
            (reminder_id, user_id, "提醒内容", utc_text(due), f"reminder-key-{reminder_id}", utc_text(due), utc_text(due)),
        )
    return reminder_id, outbox_id


@pytest.mark.parametrize("state", ["pending", "failed"])
def test_cancel_changes_only_pending_or_failed_outbox_rows(tmp_path, state):
    async def run():
        async with delivery() as (send, received):
            box = service(tmp_path, send)
            item_id = remind(box, "cancel-key", at(9))
            with connect(box.db_path) as con:
                con.execute(
                    "UPDATE outbox SET status=?,sending_since='legacy' WHERE id=?",
                    (state, item_id),
                )
            assert box.cancel("owner", "reminder", reminder_key("cancel-key", at(9)))
            assert not box.cancel("owner", "reminder", reminder_key("cancel-key", at(9)))
            assert rows(box.db_path)[0]["status"] == "cancelled"
            assert rows(box.db_path)[0]["sending_since"] is None
            assert await box.flush(now=at(9)) == 0
            assert not received

    asyncio.run(run())


@pytest.mark.parametrize("state", ["sending", "sent"])
def test_cancel_refuses_sending_or_sent_outbox_rows(tmp_path, state):
    async def run():
        async with delivery() as (send, received):
            box = service(tmp_path, send)
            item_id = remind(box, "fixed-key", at(9))
            with connect(box.db_path) as con:
                con.execute("UPDATE outbox SET status=? WHERE id=?", (state, item_id))
            assert not box.cancel("owner", "reminder", reminder_key("fixed-key", at(9)))
            assert rows(box.db_path)[0]["status"] == state

    asyncio.run(run())


def test_cancel_unknown_outbox_row_returns_false(tmp_path):
    async def run():
        async with delivery() as (send, received):
            box = service(tmp_path, send)
            assert not box.cancel("owner", "reminder", "missing")

    asyncio.run(run())


def test_linked_reminder_flush_sent_updates_reminder_in_same_clock(tmp_path):
    async def run():
        received = []

        async def send(user_id, text):
            received.append((user_id, text))

        box = service(tmp_path, send)
        due = at(9)
        reminder_id, _ = linked_reminder(box, due)
        assert await box.flush(now=due) == 1
        reminder = rows(box.db_path, "reminders")[0]
        assert reminder["status"] == "sent"
        assert reminder["sent_at"] == utc_text(due)
        assert reminder["updated_at"] == utc_text(due)
        assert rows(box.db_path)[0]["status"] == "sent"
        assert received == [("owner", "提醒内容")]

    asyncio.run(run())


def test_linked_reminder_missed_updates_status_and_timestamp(tmp_path):
    async def run():
        async def send(user_id, text):
            raise AssertionError("expired reminder must not send")

        box = service(tmp_path, send)
        due = at(9)
        reminder_id, _ = linked_reminder(box, due)
        expired = due + timedelta(minutes=31)
        assert await box.flush(now=expired) == 0
        reminder = rows(box.db_path, "reminders")[0]
        assert reminder["status"] == "missed"
        assert reminder["sent_at"] is None
        assert reminder["updated_at"] == utc_text(expired)
        assert rows(box.db_path)[0]["status"] == "missed"

    asyncio.run(run())


def test_linked_reminder_skipped_maps_to_missed(tmp_path):
    async def run():
        async def send(user_id, text):
            raise AssertionError("capped reminder must not send")

        box = service(tmp_path, send, policy=OutboxPolicy(reminder_daily_cap=0))
        due = at(9)
        linked_reminder(box, due)
        assert await box.flush(now=due) == 0
        reminder = rows(box.db_path, "reminders")[0]
        assert reminder["status"] == "missed"
        assert reminder["sent_at"] is None
        assert reminder["updated_at"] == utc_text(due)
        assert rows(box.db_path)[0]["status"] == "skipped"

    asyncio.run(run())


def test_linked_reminder_dry_run_changes_no_status(tmp_path):
    async def run():
        async def send(user_id, text):
            raise AssertionError("dry-run must not send")

        box = service(tmp_path, send)
        linked_reminder(box, at(9))
        outbox_before = rows(box.db_path)
        reminder_before = rows(box.db_path, "reminders")
        assert await box.flush(now=at(9), dry_run=True) == 0
        assert rows(box.db_path) == outbox_before
        assert rows(box.db_path, "reminders") == reminder_before

    asyncio.run(run())


def test_reminder_sync_noops_when_reminder_row_is_missing(tmp_path):
    async def run():
        async def send(user_id, text):
            raise AssertionError("capped reminder must not send")

        box = service(tmp_path, send, policy=OutboxPolicy(reminder_daily_cap=0))
        remind(box, "missing-reminder", at(9))
        assert await box.flush(now=at(9)) == 0
        assert rows(box.db_path)[0]["status"] == "skipped"
        assert rows(box.db_path, "reminders") == []

    asyncio.run(run())


def test_reminder_sync_noops_for_invalid_payload(tmp_path):
    async def run():
        async def send(user_id, text):
            raise AssertionError("capped reminder must not send")

        box = service(tmp_path, send, policy=OutboxPolicy(reminder_daily_cap=0))
        item_id = remind(box, "invalid-payload", at(9))
        with connect(box.db_path) as con:
            con.execute("UPDATE outbox SET payload='not-json' WHERE id=?", (item_id,))
        assert await box.flush(now=at(9)) == 0
        assert rows(box.db_path)[0]["status"] == "skipped"

    asyncio.run(run())
def test_stale_sending_boundary_is_inclusive_at_300_seconds(tmp_path):
    async def send(user_id, text):
        raise AssertionError('stale sending must not be sent')

    box = service(tmp_path, send)
    item_id = remind(box, 'boundary', at(9))
    now = at(9)
    since = now - timedelta(seconds=STALE_SENDING_SECONDS, microseconds=-1)
    with connect(box.db_path) as con:
        con.execute(
            "UPDATE outbox SET status='sending',attempts=1,sending_since=? WHERE id=?",
            (utc_text(since), item_id),
        )

    assert box._recover_stale_sending(now) == 0
    assert rows(box.db_path)[0]['status'] == 'sending'
    exact = since + timedelta(seconds=STALE_SENDING_SECONDS)
    assert box._recover_stale_sending(exact) == 1
    record = rows(box.db_path)[0]
    assert record['status'] == 'failed'
    assert record['attempts'] == 3
    assert record['last_error'] == 'StaleSending'
    assert record['sending_since'] is None


@pytest.mark.parametrize('sending_since', ['', 'not-a-time', '2026-11-25T09:00:00'])
def test_invalid_sending_timestamp_is_recovered_as_stale(tmp_path, sending_since):
    async def run():
        received = []

        async def send(user_id, text):
            received.append((user_id, text))

        box = service(tmp_path, send)
        item_id = remind(box, 'invalid-time', at(9))
        with connect(box.db_path) as con:
            con.execute(
                "UPDATE outbox SET status='sending',attempts=1,sending_since=? WHERE id=?",
                (sending_since, item_id),
            )
        assert await box.flush(now=at(9)) == 0
        record = rows(box.db_path)[0]
        assert (record['status'], record['attempts'], record['last_error']) == (
            'failed', 3, 'StaleSending',
        )
        assert record['sending_since'] is None
        assert not received

    asyncio.run(run())


def test_legacy_null_sending_is_recovered_on_first_non_dry_run_flush(tmp_path):
    async def run():
        received = []

        async def send(user_id, text):
            received.append((user_id, text))

        box = service(tmp_path, send)
        item_id = remind(box, 'legacy-null', at(9))
        with connect(box.db_path) as con:
            con.execute(
                "UPDATE outbox SET status='sending',attempts=1,sending_since=NULL WHERE id=?",
                (item_id,),
            )
        assert await box.flush(now=at(9)) == 0
        record = rows(box.db_path)[0]
        assert record['status'] == 'failed'
        assert record['attempts'] == 3
        assert record['last_error'] == 'StaleSending'
        assert not received

    asyncio.run(run())


def test_stale_reminder_is_missed_terminal_and_unblocks_user_queue(tmp_path):
    async def run():
        received = []

        async def send(user_id, text):
            received.append((user_id, text))

        box = service(tmp_path, send)
        now = at(9, 5)
        _, stale_id = linked_reminder(box, at(9), reminder_id=101)
        linked_reminder(box, at(9), reminder_id=102)
        with connect(box.db_path) as con:
            con.execute(
                "UPDATE outbox SET status='sending',attempts=1,sending_since=? WHERE id=?",
                (utc_text(now - timedelta(seconds=STALE_SENDING_SECONDS)), stale_id),
            )

        assert await box.flush(now=now) == 1
        outbox_rows = rows(box.db_path)
        assert (outbox_rows[0]['status'], outbox_rows[0]['attempts']) == ('failed', 3)
        assert outbox_rows[0]['last_error'] == 'StaleSending'
        assert outbox_rows[0]['sending_since'] is None
        assert outbox_rows[1]['status'] == 'sent'
        reminder_rows = rows(box.db_path, 'reminders')
        assert [row['status'] for row in reminder_rows] == ['missed', 'sent']
        assert len(received) == 1
        assert await box.flush(now=now) == 0
        assert len(received) == 1

    asyncio.run(run())


def test_stale_non_reminder_has_no_sent_side_effects(tmp_path):
    async def run():
        received = []

        async def send(user_id, text):
            received.append((user_id, text))

        box = service(tmp_path, send)
        with connect(box.db_path) as con:
            news_id = con.execute("INSERT INTO news_items(title) VALUES ('虚构新闻')").lastrowid
        item_id = box.enqueue(
            'owner', 'morning_news', {'text': '虚构摘要', 'news_ids': [news_id]}, at(8), DAY
        )
        with connect(box.db_path) as con:
            con.execute(
                "UPDATE outbox SET status='sending',attempts=1,sending_since=? WHERE id=?",
                (utc_text(at(8) - timedelta(seconds=STALE_SENDING_SECONDS)), item_id),
            )

        assert await box.flush(now=at(8)) == 0
        assert rows(box.db_path)[0]['status'] == 'failed'
        assert rows(box.db_path, 'daily_metrics') == []
        assert rows(box.db_path, 'daily_events') == []
        assert rows(box.db_path, 'news_items')[0]['pushed_at'] is None
        assert not received

    asyncio.run(run())


def test_dry_run_does_not_recover_stale_sending(tmp_path):
    async def run():
        async def send(user_id, text):
            raise AssertionError('dry-run must not send')

        box = service(tmp_path, send)
        item_id = remind(box, 'dry-stale', at(9))
        with connect(box.db_path) as con:
            con.execute(
                "UPDATE outbox SET status='sending',attempts=1,sending_since=NULL WHERE id=?",
                (item_id,),
            )
        before = rows(box.db_path)
        assert await box.flush(now=at(9), dry_run=True) == 0
        assert rows(box.db_path) == before

    asyncio.run(run())


def test_only_successful_delivery_enters_searchable_history_once(tmp_path):
    from src.core.conversation import ConversationService
    from src.core.retrieval import SearchService

    async def run():
        async with delivery((500, 200)) as (send, received):
            box = service(tmp_path, send)
            text = '2026-11-25 的睡前回顾：今天吃了烤鱼。'
            box.enqueue('owner', 'bedtime_review', {'text': text}, at(22), DAY)
            assert rows(box.db_path, 'messages') == []
            with pytest.raises(aiohttp.ClientResponseError):
                await box.flush(now=at(22))
            assert rows(box.db_path, 'messages') == []
            assert await box.flush(now=at(22, 1)) == 1
            assert await box.flush(now=at(22, 2)) == 0
            assert len(received) == 2
            saved = rows(box.db_path, 'messages')
            assert len(saved) == 1
            assert saved[0]['role'] == 'assistant'
            assert saved[0]['content'] == text
            assert saved[0]['channel'] == 'outbox'
            history = ConversationService(box.db_path, None, 4)._history('owner', '你记得吗')
            assert any(item['content'] == text for item in history)
            assert SearchService(box.db_path).search_memory('owner', '睡前回顾', 5)[0].content == text
            assert SearchService(box.db_path).search_memory('other', '睡前回顾', 5) == []

    asyncio.run(run())
