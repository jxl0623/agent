import asyncio
from contextlib import closing
from datetime import date, datetime, time, timedelta, timezone
import importlib

from apscheduler.schedulers.base import STATE_STOPPED
from apscheduler.triggers.date import DateTrigger
import pytest
from test_bot_handlers import bot_module

from src.core.metrics import SHANGHAI, utc_text
from src.core.scheduler import DailyWindow, SchedulerService
from src.storage.db import connect, migrate


DAY = date(2026, 11, 26)
NOW = datetime(2026, 11, 26, 8, tzinfo=SHANGHAI)


@pytest.fixture
def db_path(tmp_path):
    path = tmp_path / 'scheduler.db'
    with closing(connect(path)) as con:
        migrate(con)
    return path


def runs(path):
    with closing(connect(path)) as con:
        return [dict(row) for row in con.execute('SELECT * FROM job_runs ORDER BY id')]


def test_import_and_construction_do_not_start_scheduler_or_create_database(tmp_path):
    module = importlib.reload(importlib.import_module('src.core.scheduler'))
    path = tmp_path / 'absent.db'
    service = module.SchedulerService(path)
    assert service.scheduler.state == STATE_STOPPED
    assert service.scheduler.get_jobs() == []
    assert not path.exists()


@pytest.mark.parametrize('start,end', [(time(8), time(9, 30)), (time(22), time(23, 30))])
@pytest.mark.parametrize('position,allowed', [('before', False), ('start', True), ('end', True), ('after', False)])
def test_daily_window_inclusive_boundaries(start, end, position, allowed):
    window = DailyWindow(start, end)
    lower = datetime.combine(DAY, start, SHANGHAI)
    upper = datetime.combine(DAY, end, SHANGHAI)
    now = {'before': lower - timedelta(microseconds=1), 'start': lower,
           'end': upper, 'after': upper + timedelta(microseconds=1)}[position]
    assert window.contains(now.astimezone(timezone.utc), DAY) is allowed
    assert window.contains(now, DAY - timedelta(days=1)) is False


@pytest.mark.parametrize('start,end', [(time(8), time(9, 30)), (time(22), time(23, 30))])
def test_cron_jitter_stays_in_daily_window(start, end):
    window = DailyWindow(start, end)
    trigger = window.trigger()
    previous = None
    now = datetime(2026, 11, 26, tzinfo=SHANGHAI)
    for offset in range(7):
        fire = trigger.get_next_fire_time(previous, now)
        assert fire.astimezone(SHANGHAI).date() == DAY + timedelta(days=offset)
        assert window.contains(fire, fire.astimezone(SHANGHAI).date())
        previous, now = fire, fire + timedelta(microseconds=1)


@pytest.mark.parametrize('start,end', [(time(23), time(1)), (time(9), time(9)), (time(8, tzinfo=SHANGHAI), time(9))])
def test_invalid_window_fails_fast(start, end):
    with pytest.raises(ValueError):
        DailyWindow(start, end)


def test_invalid_jitter_and_naive_window_time_fail_fast():
    window = DailyWindow(time(8), time(9, 30))
    for jitter in [-1, 5401]:
        with pytest.raises(ValueError):
            window.trigger(jitter=jitter)
    with pytest.raises(ValueError):
        window.contains(NOW.replace(tzinfo=None), DAY)


def test_success_receipt_survives_restart_and_dry_run_does_not_write(db_path):
    async def run():
        called = []

        async def job(*, now, dry_run):
            called.append((now, dry_run))

        service = SchedulerService(db_path, clock=lambda: NOW)
        assert await service.run_job('morning', job, DAY, dry_run=True)
        assert runs(db_path) == []
        assert called == [(NOW, True)]
        assert await service.run_job('morning', job, DAY)
        restarted = SchedulerService(db_path, clock=lambda: NOW)
        assert not await restarted.run_job('morning', job, DAY)
        assert called == [(NOW, True), (NOW, False)]
        record = runs(db_path)[0]
        assert record['status'] == 'success'
        assert record['run_date'] == DAY.isoformat()
        assert record['started_at'] == record['finished_at']
        assert record['error'] is None

    asyncio.run(run())


@pytest.mark.parametrize(('job_name', 'job_id', 'now'), [
    ('morning_job', 'morning_news', datetime(2026, 11, 26, 8, 15, tzinfo=SHANGHAI)),
    ('bedtime_job', 'bedtime_review', datetime(2026, 11, 26, 22, 15, tzinfo=SHANGHAI)),
])
def test_scheduled_window_jobs_forward_injected_clock(db_path, bot_module, job_name, job_id, now):
    async def run():
        calls = []

        async def job(*, now, dry_run):
            calls.append((now, dry_run))

        class Outbox:
            async def flush(self, **kwargs):
                raise AssertionError('outbox polling must not run in this test')

        bot_module.scheduler_service = SchedulerService(db_path, clock=lambda: now)
        setattr(bot_module, job_name, job)
        bot_module.outbox_service = Outbox()
        await bot_module.on_startup()
        try:
            scheduled = bot_module.scheduler_service.scheduler.get_job(job_id)
            assert await scheduled.func()
            assert calls == [(now, False)]
            expected = utc_text(now)
            assert runs(db_path)[-1]['started_at'] == expected
        finally:
            await bot_module.scheduler_service.shutdown()

    asyncio.run(run())


@pytest.mark.parametrize('offset,status', [(timedelta(microseconds=-1), 'skipped'), (timedelta(), 'success'),
                                           (timedelta(minutes=90), 'success'),
                                           (timedelta(minutes=90, microseconds=1), 'skipped')])
def test_run_job_checks_window_and_never_uses_missed_status(db_path, offset, status):
    async def run():
        called = []

        async def job(*, now, dry_run):
            called.append(now)

        service = SchedulerService(db_path, clock=lambda: NOW + offset)
        allowed = await service.run_job('morning', job, DAY, window=DailyWindow(time(8), time(9, 30)))
        assert allowed is (status == 'success')
        assert runs(db_path)[0]['status'] == status
        assert len(called) == int(allowed)
        assert not await service.run_job('morning', job, DAY)

    asyncio.run(run())


def test_exception_is_persisted_without_private_text_and_propagates(db_path):
    async def run():
        async def job(*, now, dry_run):
            raise ValueError('private content must not be stored')

        service = SchedulerService(db_path, clock=lambda: NOW)
        with pytest.raises(ValueError, match='private content'):
            await service.run_job('failure', job, DAY)
        record = runs(db_path)[0]
        assert record['status'] == 'failed'
        assert record['error'] == 'ValueError'
        assert record['finished_at'] is not None

        completed = []

        async def retry(*, now, dry_run):
            completed.append(now)

        assert await service.run_job('failure', retry, DAY)
        assert len(runs(db_path)) == 1
        assert runs(db_path)[0]['status'] == 'success'
        assert runs(db_path)[0]['error'] is None
        assert completed == [NOW]

    asyncio.run(run())


def test_same_job_claim_is_atomic_across_services(db_path):
    async def run():
        started, release = asyncio.Event(), asyncio.Event()
        called = []

        async def job(*, now, dry_run):
            called.append(now)
            started.set()
            await release.wait()

        first = SchedulerService(db_path, clock=lambda: NOW)
        second = SchedulerService(db_path, clock=lambda: NOW)
        task = asyncio.create_task(first.run_job('same', job, DAY))
        try:
            await asyncio.wait_for(started.wait(), 2)
            assert runs(db_path)[0]['status'] == 'running'
            assert not await second.run_job('same', job, DAY)
            release.set()
            assert await task
        finally:
            release.set()
            await task
        assert called == [NOW]
        assert len(runs(db_path)) == 1

    asyncio.run(run())


def test_other_running_job_does_not_block_claim(db_path):
    async def run():
        with closing(connect(db_path)) as con, con:
            con.execute(
                "INSERT INTO job_runs(job,run_date,status,started_at) VALUES (?,?,"
                "'running',?)",
                ('slow', DAY.isoformat(), utc_text(NOW)),
            )

        called = []

        async def job(*, now, dry_run):
            called.append((now, dry_run))

        service = SchedulerService(db_path, clock=lambda: NOW)
        assert await service.run_job('other', job, DAY)
        records = {row['job']: row for row in runs(db_path)}
        assert records['slow']['status'] == 'running'
        assert records['slow']['finished_at'] is None
        assert records['other']['status'] == 'success'
        assert called == [(NOW, False)]

    asyncio.run(run())


def test_different_jobs_can_run_across_scheduler_instances(db_path):
    async def run():
        started, release = asyncio.Event(), asyncio.Event()
        called = []

        async def slow(*, now, dry_run):
            called.append('slow')
            started.set()
            await release.wait()

        async def other(*, now, dry_run):
            called.append('other')

        first = SchedulerService(db_path, clock=lambda: NOW)
        second = SchedulerService(db_path, clock=lambda: NOW)
        task = asyncio.create_task(first.run_job('slow', slow, DAY))
        try:
            await asyncio.wait_for(started.wait(), 2)
            assert await second.run_job('other', other, DAY)
            assert {row['job']: row['status'] for row in runs(db_path)} == {
                'slow': 'running', 'other': 'success',
            }
            release.set()
            assert await task
        finally:
            release.set()
            await task
        assert called == ['slow', 'other']

    asyncio.run(run())


def test_single_owner_jobs_are_serial(db_path):
    async def run():
        started, release = asyncio.Event(), asyncio.Event()
        order = []

        async def first(*, now, dry_run):
            order.append('first-start')
            started.set()
            await release.wait()
            order.append('first-end')

        async def second(*, now, dry_run):
            order.append('second')

        service = SchedulerService(db_path, clock=lambda: NOW)
        one = asyncio.create_task(service.run_job('one', first, DAY))
        try:
            await asyncio.wait_for(started.wait(), 2)
            two = asyncio.create_task(service.run_job('two', second, DAY))
            await asyncio.sleep(0)
            assert order == ['first-start']
            release.set()
            assert await one
            assert await two
        finally:
            release.set()
            await one
        assert order == ['first-start', 'first-end', 'second']

    asyncio.run(run())


def test_cancellation_marks_failed_and_propagates(db_path):
    async def run():
        started = asyncio.Event()

        async def job(*, now, dry_run):
            started.set()
            await asyncio.Event().wait()

        service = SchedulerService(db_path, clock=lambda: NOW)
        task = asyncio.create_task(service.run_job('cancel', job, DAY))
        await asyncio.wait_for(started.wait(), 2)
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task
        assert runs(db_path)[0]['status'] == 'failed'
        assert runs(db_path)[0]['error'] == 'CancelledError'

    asyncio.run(run())


def test_actual_scheduler_fires_on_same_loop_with_injected_business_clock(db_path):
    async def run():
        from ncatbot.app import BotClient

        bot = BotClient(adapters=[], hot_reload=False)
        service = SchedulerService(db_path, clock=lambda: NOW)
        completed = asyncio.Event()
        calls = []

        async def job(*, now, dry_run):
            calls.append((now, dry_run, asyncio.get_running_loop()))

        def finished(event):
            completed.set()

        from apscheduler.events import EVENT_JOB_EXECUTED
        service.scheduler.add_listener(finished, EVENT_JOB_EXECUTED)
        scheduled = service.add_job('probe', DateTrigger(run_date=datetime.now(timezone.utc)), job,
                                    window=DailyWindow(time(8), time(9, 30)))
        service.start(bot)
        try:
            assert scheduled.max_instances == 1
            assert scheduled.coalesce is True
            assert scheduled.misfire_grace_time == 30
            await asyncio.wait_for(completed.wait(), 3)
            assert calls == [(NOW, False, asyncio.get_running_loop())]
            assert runs(db_path)[0]['status'] == 'success'
        finally:
            await service.shutdown()
        assert service.scheduler.state == STATE_STOPPED

    asyncio.run(run())


def test_naive_clock_and_bad_job_id_fail_before_receipt(db_path):
    async def run():
        async def job(*, now, dry_run):
            pytest.fail('invalid input must not invoke job')

        service = SchedulerService(db_path, clock=lambda: NOW.replace(tzinfo=None))
        with pytest.raises(ValueError):
            await service.run_job('naive', job, DAY)
        service = SchedulerService(db_path, clock=lambda: NOW)
        with pytest.raises(ValueError):
            await service.run_job('', job, DAY)
        with pytest.raises(ValueError):
            service.add_job('parallel', 'interval', job, seconds=1, max_instances=2)
        assert runs(db_path) == []

    asyncio.run(run())


def test_queued_job_rechecks_window_after_waiting_for_owner(db_path):
    async def run():
        current = [NOW]
        started, release = asyncio.Event(), asyncio.Event()
        calls = []

        async def busy(*, now, dry_run):
            started.set()
            await release.wait()

        async def morning(*, now, dry_run):
            calls.append(now)

        service = SchedulerService(db_path, clock=lambda: current[0])
        first = asyncio.create_task(service.run_job('busy', busy, DAY))
        try:
            await asyncio.wait_for(started.wait(), 2)
            queued = asyncio.create_task(service.run_job('morning', morning, DAY,
                                                       window=DailyWindow(time(8), time(9, 30))))
            await asyncio.sleep(0)
            current[0] = NOW + timedelta(minutes=90, microseconds=1)
            release.set()
            assert await first
            assert not await queued
        finally:
            release.set()
            await first
        assert calls == []
        assert [row['status'] for row in runs(db_path)] == ['success', 'skipped']

    asyncio.run(run())


def test_actual_scheduler_prevents_overlapping_instances_and_closes_running_job(db_path):
    async def run():
        from apscheduler.events import EVENT_JOB_MAX_INSTANCES
        from ncatbot.app import BotClient

        service = SchedulerService(db_path, clock=lambda: NOW)
        bot = BotClient(adapters=[], hot_reload=False)
        started, overlap, cancelled = asyncio.Event(), asyncio.Event(), asyncio.Event()
        calls = []

        async def job(*, now, dry_run):
            calls.append(now)
            started.set()
            try:
                await asyncio.Event().wait()
            finally:
                cancelled.set()

        def on_overlap(event):
            overlap.set()

        service.scheduler.add_listener(on_overlap, EVENT_JOB_MAX_INSTANCES)
        service.add_job('slow', 'interval', job, seconds=0.02)
        service.start(bot)
        try:
            await asyncio.wait_for(started.wait(), 3)
            await asyncio.wait_for(overlap.wait(), 3)
            assert calls == [NOW]
        finally:
            await asyncio.wait_for(service.shutdown(), 3)
        assert cancelled.is_set()
        assert service.scheduler.state == STATE_STOPPED
        assert runs(db_path)[0]['status'] == 'failed'
        assert runs(db_path)[0]['error'] == 'CancelledError'

    asyncio.run(run())


def test_utc_clock_receipt_uses_shanghai_date_for_scheduled_job(db_path):
    async def run():
        from apscheduler.events import EVENT_JOB_EXECUTED
        from ncatbot.app import BotClient

        service = SchedulerService(db_path, clock=lambda: datetime(2026, 11, 25, 16, tzinfo=timezone.utc))
        done = asyncio.Event()
        called = []

        async def job(*, now, dry_run):
            called.append(now)

        def finished(event):
            done.set()

        service.scheduler.add_listener(finished, EVENT_JOB_EXECUTED)
        service.add_job('midnight', DateTrigger(run_date=datetime.now(timezone.utc)), job)
        service.start(BotClient(adapters=[], hot_reload=False))
        try:
            await asyncio.wait_for(done.wait(), 3)
        finally:
            await service.shutdown()
        assert len(called) == 1
        assert runs(db_path)[0]['run_date'] == '2026-11-26'

    asyncio.run(run())


def test_cancellation_during_sqlite_claim_waits_for_receipt_cleanup(db_path):
    async def run():
        from concurrent.futures import ThreadPoolExecutor

        asyncio.get_running_loop().set_default_executor(ThreadPoolExecutor(max_workers=1))
        entered = asyncio.Event()

        def clock():
            entered.set()
            return NOW

        async def job(*, now, dry_run):
            pytest.fail('cancelled claim must not invoke the job')

        service = SchedulerService(db_path, clock=clock)
        with closing(connect(db_path)) as blocker:
            blocker.execute('BEGIN IMMEDIATE')
            task = asyncio.create_task(service.run_job('cancel-claim', job, DAY))
            await asyncio.wait_for(entered.wait(), 2)
            task.cancel()
            blocker.rollback()
            with pytest.raises(asyncio.CancelledError):
                await task
        await asyncio.to_thread(lambda: None)
        assert runs(db_path)[0]['status'] == 'failed'
        assert runs(db_path)[0]['error'] == 'CancelledError'

    asyncio.run(run())
