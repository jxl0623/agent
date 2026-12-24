import asyncio
from contextlib import closing
from datetime import datetime, time, timezone
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
from test_bot_handlers import bot_module

from src.config import Config
from src.core.metrics import SHANGHAI
from src.core.news_commands import NewsCommands
from src.core.outbox import OutboxPolicy, OutboxService
from src.core.scheduler import DailyWindow, SchedulerService
from src.jobs.morning import MORNING_WINDOW, MorningNewsJob
from src.storage.db import connect, migrate


NAMES = ('DAILY_WRITING_TIME', 'DAILY_DREAM_TIME', 'MORNING_WINDOW_START', 'MORNING_WINDOW_END')
NOW = datetime(2026, 12, 24, 10, 30, tzinfo=SHANGHAI)
WINDOW = DailyWindow(time(10), time(11, 30))


def test_default_times_and_policy_match_existing_behavior(monkeypatch):
    for name in NAMES:
        monkeypatch.delenv(name, raising=False)
    config = Config()
    assert config.daily_writing_time == time(23, 30)
    assert config.daily_dream_time == time(23, 45)
    assert (config.morning_start, config.morning_end) == (MORNING_WINDOW.start, MORNING_WINDOW.end)
    assert (config.outbox.morning_start, config.outbox.morning_end) == (time(8), time(9, 30))


def test_config_custom_times_flow_into_outbox(monkeypatch):
    for name, value in zip(NAMES, ('22:45', '23:00', '10:00', '11:30')):
        monkeypatch.setenv(name, value)
    config = Config()
    assert config.daily_writing_time == time(22, 45) and config.daily_dream_time == time(23)
    assert (config.morning_start, config.morning_end) == (WINDOW.start, WINDOW.end)
    assert config.outbox.morning_start == WINDOW.start and config.outbox.morning_end == WINDOW.end


@pytest.mark.parametrize('start', ['00:00', '07:30', '07:59'])
def test_config_rejects_morning_start_before_eight(monkeypatch, start):
    monkeypatch.setenv('MORNING_WINDOW_START', start)
    monkeypatch.setenv('MORNING_WINDOW_END', '09:30')
    with pytest.raises(ValueError, match='MORNING_WINDOW_START.*08:00'):
        Config()


@pytest.mark.parametrize('start', [time(0), time(7, 30), time(7, 59, 59, 999999)])
def test_outbox_policy_rejects_morning_start_before_eight(start):
    with pytest.raises(ValueError, match='morning_start.*08:00'):
        OutboxPolicy(morning_start=start)


def test_morning_window_accepts_eight_exactly(monkeypatch):
    monkeypatch.setenv('MORNING_WINDOW_START', '08:00')
    monkeypatch.setenv('MORNING_WINDOW_END', '09:30')
    assert Config().morning_start == time(8)
    assert OutboxPolicy(morning_start=time(8)).morning_start == time(8)


@pytest.mark.parametrize('name', NAMES)
@pytest.mark.parametrize('value', ['24:00', '9:5', 'abc', '09:60', ' 09:00', '09:00\n'])
def test_invalid_time_configuration_fails_fast(monkeypatch, name, value):
    monkeypatch.setenv(name, value)
    with pytest.raises(ValueError):
        Config()


@pytest.mark.parametrize('start,end', [('09:30', '09:30'), ('10:00', '09:30')])
def test_invalid_window_order_fails_fast(monkeypatch, start, end):
    monkeypatch.setenv('MORNING_WINDOW_START', start)
    monkeypatch.setenv('MORNING_WINDOW_END', end)
    with pytest.raises(ValueError):
        Config()


@pytest.mark.parametrize('start,end', [
    ('10:00', time(11)), (time(10), None), (time(10), time(10)), (time(11), time(10)),
    (time(10, tzinfo=timezone.utc), time(11)), (time(10), time(11, tzinfo=timezone.utc)),
])
def test_outbox_policy_validates_local_window(start, end):
    with pytest.raises(ValueError):
        OutboxPolicy(morning_start=start, morning_end=end)


@pytest.fixture
def box(tmp_path):
    path = tmp_path / 'window.db'
    with closing(connect(path)) as con:
        migrate(con)
    return OutboxService(path, AsyncMock(), clock=lambda: NOW,
        policy=OutboxPolicy(morning_start=WINDOW.start, morning_end=WINDOW.end))


@pytest.mark.parametrize('clock,status,sends', [
    (time(9, 59), 'pending', 0), (time(10), 'sent', 1),
    (time(11, 29, 59), 'sent', 1), (time(11, 30), 'sent', 1),
    (time(11, 30, 1), 'missed', 0),
])
def test_outbox_uses_custom_window_without_second_hardcoded_cutoff(box, clock, status, sends):
    due = NOW.replace(hour=9, minute=0)
    item = box.enqueue('owner', 'morning_news', {'text': '虚构早报'}, due, due.date().isoformat())
    current = datetime.combine(NOW.date(), clock, SHANGHAI)
    assert asyncio.run(box.flush(now=current)) == sends
    with closing(connect(box.db_path)) as con:
        row = con.execute('SELECT status,attempts FROM outbox WHERE id=?', (item,)).fetchone()
        assert tuple(row) == (status, sends)
        assert con.execute('SELECT COALESCE(SUM(proactive_sent),0) FROM daily_metrics').fetchone()[0] == sends
    assert box.send_text.await_count == sends


@pytest.mark.parametrize('command', ['/news', '/simulate morning'])
def test_news_commands_custom_window_passed_to_scheduler(command):
    job = AsyncMock()
    scheduler = SimpleNamespace(run_job=AsyncMock(return_value=True))
    commands = NewsCommands(scheduler, job, window=WINDOW, clock=lambda: NOW)
    assert asyncio.run(commands.execute(command)) is None
    scheduler.run_job.assert_awaited_once_with('morning_news', job, NOW.date(), window=WINDOW)


@pytest.mark.parametrize('hour,minute', [(9, 59), (11, 31)])
@pytest.mark.parametrize('command', ['/news', '/simulate morning'])
def test_news_commands_cannot_bypass_custom_window(hour, minute, command):
    job = AsyncMock()
    scheduler = SimpleNamespace(run_job=AsyncMock())
    commands = NewsCommands(scheduler, job, window=WINDOW, clock=lambda: NOW.replace(hour=hour, minute=minute))
    assert asyncio.run(commands.execute(command)) == '早报发送窗口为 10:00–11:30（Asia/Shanghai），当前不发送。'
    job.assert_not_awaited()
    scheduler.run_job.assert_not_awaited()


def test_news_custom_window_dry_run_still_previews_without_scheduling():
    job = AsyncMock()
    scheduler = SimpleNamespace(run_job=AsyncMock())
    commands = NewsCommands(scheduler, job, window=WINDOW, clock=lambda: NOW.replace(hour=20))
    assert asyncio.run(commands.execute('/simulate morning --dry-run')) is None
    job.assert_awaited_once_with(dry_run=True)
    scheduler.run_job.assert_not_awaited()


def test_morning_job_and_commands_share_custom_window_end_to_end(box, monkeypatch):
    import src.jobs.morning as module
    fetch = AsyncMock(return_value=SimpleNamespace(items=[]))
    monkeypatch.setattr(module, 'fetch_all', fetch)
    job = MorningNewsJob(box.db_path, 'owner', None, box, window=WINDOW, clock=lambda: NOW)
    async def run():
        assert await job(now=NOW.replace(hour=9)) == ''
        fetch.assert_not_awaited()
        scheduler = SchedulerService(box.db_path, clock=lambda: NOW)
        commands = NewsCommands(scheduler, job, window=WINDOW, clock=lambda: NOW)
        assert await commands.execute('/news') is None
        assert '已处理' in await commands.execute('/news')
    asyncio.run(run())
    fetch.assert_awaited_once()
    box.send_text.assert_awaited_once()
    with closing(connect(box.db_path)) as con:
        assert con.execute("SELECT status FROM outbox").fetchone()[0] == 'sent'
        assert con.execute("SELECT status FROM job_runs").fetchone()[0] == 'success'


def test_startup_cron_and_window_use_config_without_real_start(bot_module, monkeypatch):
    async def run():
        scheduler = SchedulerService(bot_module.conversation_service.db_path, clock=lambda: NOW)
        started = []
        monkeypatch.setattr(scheduler, 'start', lambda bot: started.append(True))
        monkeypatch.setattr(bot_module, 'scheduler_service', scheduler)
        monkeypatch.setattr(bot_module.config, 'daily_writing_time', time(22, 45))
        monkeypatch.setattr(bot_module.config, 'daily_dream_time', time(23))
        monkeypatch.setattr(bot_module, 'morning_window', WINDOW)
        monkeypatch.setattr(bot_module, 'morning_job', AsyncMock())
        monkeypatch.setattr(bot_module, 'daily_writing_job', AsyncMock())
        monkeypatch.setattr(bot_module, 'dream_job', AsyncMock())
        monkeypatch.setattr(bot_module, 'outbox_service', SimpleNamespace(flush=AsyncMock()))
        await bot_module.on_startup()
        assert started == [True]
        jobs = {job.id: job for job in scheduler.scheduler.get_jobs()}
        for name, hour, minute in [('daily_writing', '22', '45'), ('daily_dream', '23', '0'), ('morning_news', '10', '0')]:
            fields = {field.name: str(field) for field in jobs[name].trigger.fields}
            assert (fields['hour'], fields['minute']) == (hour, minute)
            assert str(jobs[name].trigger.timezone) == 'Asia/Shanghai'
        assert jobs['morning_news'].trigger.jitter == 5400
        dispatch = AsyncMock(return_value=True)
        monkeypatch.setattr(scheduler, 'run_job', dispatch)
        assert await jobs['morning_news'].func() is True
        assert dispatch.await_count == 1
        assert dispatch.await_args.args[0] == 'morning_news'
        assert dispatch.await_args.args[2] == NOW.date()
        assert dispatch.await_args.kwargs == {'window': WINDOW}
        assert scheduler.scheduler.running is False
    asyncio.run(run())
