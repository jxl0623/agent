import asyncio
from contextlib import closing
from datetime import date, datetime, timedelta

import pytest
from test_bedtime import review_stack, rows
from test_bot_handlers import bot_module
from test_daily_writing import DIARY, QUOTE, writing

from src.core.dreams import DREAM_LABEL
from src.core.metrics import SHANGHAI, utc_text
from src.core.scheduler import STALE_RUNNING_ERROR, SchedulerService
from src.core.startup import StartupCompensator
from src.jobs.daily_writing import DailyWritingJob
from src.jobs.dreams import DreamJob
from src.storage.db import connect, migrate


START = datetime(2026, 11, 29, 0, 5, tzinfo=SHANGHAI)
YESTERDAY = date(2026, 11, 28)
DREAM_CONTENT = (
    f'原始记录中的文字是「{QUOTE}」。在这段虚构联想中，文字像纸片排列成一座书架；'
    '这只是 AI 的意象重组，没有发生真实的身体经历。'
)


def dream():
    return {'content': DREAM_CONTENT, 'evidence': [{'event_id': 1, 'quote': QUOTE}]}


@pytest.fixture
def db_path(tmp_path):
    path = tmp_path / 'startup.db'
    with closing(connect(path)) as con:
        migrate(con)
    return path


def job_runs(path):
    with closing(connect(path)) as con:
        return [dict(row) for row in con.execute('SELECT * FROM job_runs ORDER BY job,run_date')]


def insert_run(path, job, run_date, status, *, error=None):
    with closing(connect(path)) as con, con:
        con.execute(
            'INSERT INTO job_runs(job,run_date,status,started_at,finished_at,error) '
            'VALUES (?,?,?,?,?,?)',
            (job, run_date.isoformat(), status, utc_text(START - timedelta(hours=1)),
             None if status == 'running' else utc_text(START - timedelta(minutes=30)), error),
        )


def test_recover_stale_runs_only_changes_running_and_is_idempotent(db_path):
    for index, status in enumerate(('running', 'success', 'failed', 'skipped')):
        insert_run(db_path, f'job-{index}', YESTERDAY, status, error='Existing' if status == 'failed' else None)

    service = SchedulerService(db_path, clock=lambda: START)
    assert service.recover_stale_runs() == 1
    records = {row['status'] if row['job'] != 'job-0' else 'recovered': row for row in job_runs(db_path)}
    recovered = records['recovered']
    assert recovered['status'] == 'failed'
    assert recovered['finished_at'] == utc_text(START)
    assert recovered['error'] == STALE_RUNNING_ERROR
    assert records['success']['error'] is None
    assert records['failed']['error'] == 'Existing'
    assert records['skipped']['error'] is None
    assert service.recover_stale_runs() == 0


def test_recover_stale_runs_rejects_naive_time_before_writing(db_path):
    insert_run(db_path, 'stale', YESTERDAY, 'running')
    before = job_runs(db_path)
    service = SchedulerService(db_path)
    with pytest.raises(ValueError, match='timezone'):
        service.recover_stale_runs(START.replace(tzinfo=None))
    assert job_runs(db_path) == before


def test_empty_compensation_recovers_running_and_uses_scheduler_clock(db_path):
    insert_run(db_path, 'stale', YESTERDAY, 'running')
    service = SchedulerService(db_path, clock=lambda: START)
    result = asyncio.run(StartupCompensator(service, []).run())
    assert result == {
        'date': YESTERDAY.isoformat(),
        'recovered_running': 1,
        'outcomes': {},
    }


@pytest.mark.parametrize('internal_jobs,clock', [
    ([('', lambda **kwargs: None)], None),
    ([('   ', lambda **kwargs: None)], None),
    ([(1, lambda **kwargs: None)], None),
    ([('same', lambda **kwargs: None), ('same', lambda **kwargs: None)], None),
    ([('job', object())], None),
    ([], object()),
])
def test_constructor_validation_fails_fast(db_path, internal_jobs, clock):
    service = SchedulerService(db_path)
    with pytest.raises(ValueError):
        StartupCompensator(service, internal_jobs, clock=clock)


def test_naive_run_time_fails_before_recovery_or_job_receipt(db_path):
    insert_run(db_path, 'stale', YESTERDAY, 'running')

    async def job(**kwargs):
        raise AssertionError('job must not run')

    service = SchedulerService(db_path)
    before = job_runs(db_path)
    with pytest.raises(ValueError, match='timezone'):
        asyncio.run(StartupCompensator(service, [('internal', job)]).run(
            now=START.replace(tzinfo=None)
        ))
    assert job_runs(db_path) == before


def test_cross_midnight_startup_runs_real_internal_jobs_in_order_without_delivery(tmp_path):
    async def run():
        async with review_stack(tmp_path, responses=[writing(), dream()]) as (
            review, box, requests, received, state, ids
        ):
            service = SchedulerService(box.db_path, clock=lambda: START)
            jobs = [
                ('daily_writing', DailyWritingJob(box.db_path, 'owner', review.llm)),
                ('daily_dream', DreamJob(box.db_path, 'owner', review.llm)),
            ]
            result = await StartupCompensator(service, jobs).run()
            assert result == {
                'date': '2026-11-28',
                'recovered_running': 0,
                'outcomes': {'daily_writing': 'success', 'daily_dream': 'success'},
            }
            assert list(result['outcomes']) == ['daily_writing', 'daily_dream']
            assert rows(box.db_path, 'diaries')[0]['date'] == '2026-11-28'
            assert rows(box.db_path, 'diaries')[0]['content'] == DIARY
            assert rows(box.db_path, 'daily_summaries')[0]['date'] == '2026-11-28'
            saved_dream = rows(box.db_path, 'dreams')[0]
            assert saved_dream['date'] == '2026-11-28'
            assert saved_dream['content'] == f'{DREAM_LABEL}\n{DREAM_CONTENT}'
            assert {(row['job'], row['run_date'], row['status']) for row in job_runs(box.db_path)} == {
                ('daily_writing', '2026-11-28', 'success'),
                ('daily_dream', '2026-11-28', 'success'),
            }
            assert len(requests) == 2
            assert not received and not rows(box.db_path, 'outbox')
            assert sum(row['proactive_sent'] for row in rows(box.db_path, 'daily_metrics')) == 0

    asyncio.run(run())


@pytest.mark.parametrize(('completed', 'expected_calls', 'expected_outcomes'), [
    ({'daily_writing': 'success'}, ['daily_dream'],
     {'daily_writing': 'skipped', 'daily_dream': 'success'}),
    ({'daily_dream': 'success'}, ['daily_writing'],
     {'daily_writing': 'success', 'daily_dream': 'skipped'}),
    ({'daily_writing': 'success', 'daily_dream': 'skipped'}, [],
     {'daily_writing': 'skipped', 'daily_dream': 'skipped'}),
])
def test_partial_or_complete_receipts_only_run_missing_jobs(
    db_path, completed, expected_calls, expected_outcomes
):
    for job_id, status in completed.items():
        insert_run(db_path, job_id, YESTERDAY, status)
    calls = []

    def make_job(job_id):
        async def job(*, now, dry_run, run_date):
            calls.append(job_id)
            assert (now, dry_run, run_date) == (START, False, YESTERDAY)
        return job

    jobs = [(job_id, make_job(job_id)) for job_id in ('daily_writing', 'daily_dream')]
    result = asyncio.run(StartupCompensator(SchedulerService(db_path), jobs).run(now=START))
    assert result['outcomes'] == expected_outcomes
    assert calls == expected_calls


@pytest.mark.parametrize(('initial_status', 'recovered'), [('failed', 0), ('running', 1)])
def test_failed_and_stale_running_receipts_are_retried(db_path, initial_status, recovered):
    insert_run(db_path, 'daily_writing', YESTERDAY, initial_status, error='PreviousFailure')
    calls = []

    async def job(*, now, dry_run, run_date):
        calls.append((now, dry_run, run_date))

    result = asyncio.run(StartupCompensator(
        SchedulerService(db_path), [('daily_writing', job)]
    ).run(now=START))
    assert result['recovered_running'] == recovered
    assert result['outcomes'] == {'daily_writing': 'success'}
    assert calls == [(START, False, YESTERDAY)]
    records = job_runs(db_path)
    assert len(records) == 1 and records[0]['status'] == 'success'
    assert records[0]['error'] is None
    assert all(row['status'] != 'running' for row in records)


def test_compensation_only_creates_yesterday_receipts(db_path):
    calls = []

    async def job(*, now, dry_run, run_date):
        calls.append(run_date)

    result = asyncio.run(StartupCompensator(
        SchedulerService(db_path), [('daily_writing', job)]
    ).run(now=START))
    assert result['date'] == YESTERDAY.isoformat()
    assert calls == [YESTERDAY]
    assert [(row['job'], row['run_date']) for row in job_runs(db_path)] == [
        ('daily_writing', YESTERDAY.isoformat())
    ]
    assert not any(row['run_date'] in {
        (YESTERDAY - timedelta(days=1)).isoformat(), START.date().isoformat()
    } for row in job_runs(db_path))


def test_job_failure_is_isolated_and_error_text_is_not_returned(db_path):
    calls = []

    async def first(*, now, dry_run, run_date):
        calls.append('first')
        raise ValueError('private exception text')

    async def second(*, now, dry_run, run_date):
        calls.append('second')

    result = asyncio.run(StartupCompensator(SchedulerService(db_path), [
        ('daily_writing', first), ('daily_dream', second),
    ]).run(now=START))
    assert result == {
        'date': YESTERDAY.isoformat(),
        'recovered_running': 0,
        'outcomes': {'daily_writing': 'failed', 'daily_dream': 'success'},
    }
    assert 'private exception text' not in repr(result)
    assert calls == ['first', 'second']
    records = {row['job']: row for row in job_runs(db_path)}
    assert records['daily_writing']['status'] == 'failed'
    assert records['daily_writing']['error'] == 'ValueError'
    assert records['daily_dream']['status'] == 'success'


def test_empty_yesterday_marks_internal_jobs_success_without_model_call(tmp_path):
    async def run():
        async with review_stack(tmp_path, count=0, responses=[writing(), dream()]) as (
            review, box, requests, received, state, ids
        ):
            result = await StartupCompensator(SchedulerService(box.db_path), [
                ('daily_writing', DailyWritingJob(box.db_path, 'owner', review.llm)),
                ('daily_dream', DreamJob(box.db_path, 'owner', review.llm)),
            ]).run(now=START)
            assert result['outcomes'] == {
                'daily_writing': 'success', 'daily_dream': 'success'
            }
            assert not requests and not received
            assert not rows(box.db_path, 'diaries')
            assert not rows(box.db_path, 'daily_summaries')
            assert not rows(box.db_path, 'dreams')

    asyncio.run(run())


def test_startup_compensation_does_not_touch_active_message_queues(db_path):
    with closing(connect(db_path)) as con, con:
        uid = con.execute(
            "INSERT INTO users(qq,created_at) VALUES ('owner',?) RETURNING id", (utc_text(START),)
        ).fetchone()[0]
        con.execute(
            "INSERT INTO outbox(user_id,kind,payload,due_at,status,idem_key) "
            "VALUES (?,?,?,?,?,?)",
            (uid, 'morning_news', '{}', utc_text(START - timedelta(days=1)), 'pending', 'morning'),
        )
        con.execute(
            'INSERT INTO reminders(user_id,content,due_at,status,idem_key,created_at,updated_at) '
            'VALUES (?,?,?,?,?,?,?)',
            (uid, 'offline reminder', utc_text(START - timedelta(hours=1)), 'pending',
             'reminder', utc_text(START - timedelta(days=2)), utc_text(START - timedelta(days=2))),
        )
    with closing(connect(db_path)) as con:
        before_outbox = [dict(row) for row in con.execute('SELECT * FROM outbox')]
        before_reminders = [dict(row) for row in con.execute('SELECT * FROM reminders')]

    async def internal(*, now, dry_run, run_date):
        return None

    result = asyncio.run(StartupCompensator(
        SchedulerService(db_path), [('daily_writing', internal), ('daily_dream', internal)]
    ).run(now=START))
    assert result['outcomes'] == {'daily_writing': 'success', 'daily_dream': 'success'}
    with closing(connect(db_path)) as con:
        assert [dict(row) for row in con.execute('SELECT * FROM outbox')] == before_outbox
        assert [dict(row) for row in con.execute('SELECT * FROM reminders')] == before_reminders
        assert con.execute('SELECT count(*) FROM messages').fetchone()[0] == 0
        assert con.execute('SELECT count(*) FROM daily_metrics').fetchone()[0] == 0


def test_bot_startup_awaits_only_internal_compensation_before_scheduler_start(bot_module):
    async def run():
        db_path = bot_module.scheduler_service.db_path
        insert_run(db_path, 'abandoned', YESTERDAY, 'running')
        bot_module.scheduler_service = SchedulerService(db_path, clock=lambda: START)
        order = []

        def internal(name):
            async def job(*, now, dry_run, run_date):
                with closing(connect(db_path)) as con:
                    stale = con.execute(
                        "SELECT status,error FROM job_runs WHERE job='abandoned'"
                    ).fetchone()
                assert tuple(stale) == ('failed', STALE_RUNNING_ERROR)
                assert not bot_module.scheduler_service.scheduler.running
                order.append((name, now, dry_run, run_date))
            return job

        async def active(*args, **kwargs):
            raise AssertionError('active message and reading jobs must not be compensated')

        active.enabled = True

        class Box:
            async def flush(self):
                raise AssertionError('outbox must not flush during startup compensation')

        bot_module.daily_writing_job = internal('daily_writing')
        bot_module.dream_job = internal('daily_dream')
        bot_module.morning_job = active
        bot_module.bedtime_job = active
        bot_module.reading_job = active
        bot_module.outbox_service = Box()
        await bot_module.on_startup()
        try:
            assert bot_module.scheduler_service.scheduler.running
            assert order == [
                ('daily_writing', START, False, YESTERDAY),
                ('daily_dream', START, False, YESTERDAY),
            ]
            records = {row['job']: row for row in job_runs(db_path)}
            assert records['abandoned']['status'] == 'failed'
            assert records['abandoned']['error'] == STALE_RUNNING_ERROR
            assert records['daily_writing']['status'] == 'success'
            assert records['daily_dream']['status'] == 'success'
            assert set(job.id for job in bot_module.scheduler_service.scheduler.get_jobs()) == {
                'morning_news', 'bedtime_review', 'outbox_flush', 'daily_reading',
                'daily_dream', 'daily_writing',
            }
        finally:
            await bot_module.scheduler_service.shutdown()

    asyncio.run(run())
