import ast
import asyncio
from datetime import datetime, time
from pathlib import Path
from unittest.mock import AsyncMock

import pytest
from test_bot_handlers import bot_module

from src.config import Config
from src.core.metrics import SHANGHAI
from src.core.outbox import OutboxPolicy
from src.core.scheduler import SchedulerService


NAMES = ('READING_SHARE_ENABLED', 'READING_SHARE_WEEKLY_CAP', 'READING_SHARE_TIME')
NOW = datetime(2026, 12, 24, 20, tzinfo=SHANGHAI)


@pytest.fixture(autouse=True)
def clear_share_env(monkeypatch):
    for name in NAMES:
        monkeypatch.delenv(name, raising=False)


def test_default_and_custom_config(monkeypatch):
    config = Config()
    assert (config.reading_share_enabled, config.reading_share_weekly_cap, config.reading_share_time) == (False, 2, time(20))
    assert config.outbox.reading_share_weekly_cap == 2
    for name, value in zip(NAMES, ('true', '7', '18:35')):
        monkeypatch.setenv(name, value)
    config = Config()
    assert (config.reading_share_enabled, config.reading_share_weekly_cap, config.reading_share_time) == (True, 7, time(18, 35))
    assert config.outbox.reading_share_weekly_cap == 7


@pytest.mark.parametrize('name,value', [
    ('READING_SHARE_ENABLED', 'invalid'), ('READING_SHARE_ENABLED', ''),
    *[('READING_SHARE_WEEKLY_CAP', value) for value in ('bad', '-1', '8', 'true', 'False', '2.5', '')],
    *[('READING_SHARE_TIME', value) for value in ('8:00', '20:0', '24:00', '20:60', '20:00:00', ' 20:00', '20:00\n')],
])
def test_invalid_config_fails_fast(monkeypatch, name, value):
    monkeypatch.setenv(name, value)
    with pytest.raises(ValueError):
        Config()


@pytest.mark.parametrize('cap', [True, False, -1, 8, '2', None, 2.5])
def test_policy_rejects_invalid_or_bool_cap(cap):
    with pytest.raises(ValueError, match='reading_share_weekly_cap'):
        OutboxPolicy(reading_share_weekly_cap=cap)


def test_config_rejects_nonstring_bool_cap(monkeypatch):
    import src.config as module
    getenv = module.os.getenv
    monkeypatch.setattr(module.os, 'getenv', lambda key, default=None: True if key == NAMES[1] else getenv(key, default))
    with pytest.raises(ValueError):
        Config()


@pytest.mark.parametrize('cap', [0, 1, 2, 7])
def test_policy_accepts_cap_boundaries(cap):
    assert OutboxPolicy(reading_share_weekly_cap=cap).reading_share_weekly_cap == cap


@pytest.mark.parametrize('enabled', [False, True])
def test_bot_registers_only_enabled_share_and_its_flush(bot_module, monkeypatch, enabled):
    async def run():
        scheduler = SchedulerService(bot_module.scheduler_service.db_path, clock=lambda: NOW)
        start = []
        monkeypatch.setattr(scheduler, 'start', lambda bot: start.append(True))
        monkeypatch.setattr(bot_module, 'scheduler_service', scheduler)
        for name in ('morning_job', 'bedtime_job', 'reading_job', 'daily_writing_job', 'dream_job', 'backup_job',
                     'self_sync_job', 'self_profile_service'):
            monkeypatch.setattr(bot_module, name, None)
        task = AsyncMock()
        monkeypatch.setattr(bot_module, 'reading_share_job', task)
        monkeypatch.setattr(bot_module, 'outbox_service', type('Box', (), {'flush': AsyncMock()})())
        monkeypatch.setattr(bot_module.config, 'reading_share_enabled', enabled)
        monkeypatch.setattr(bot_module.config, 'reading_share_time', time(18, 35))
        await bot_module.on_startup()
        jobs = {job.id: job for job in scheduler.scheduler.get_jobs()}
        assert set(jobs) == ({'reading_share', 'outbox_flush'} if enabled else set())
        assert start == [True]
        task.assert_not_awaited()
        scheduler.scheduler.start(paused=True)
        if enabled:
            cron = jobs['reading_share'].trigger
            fields = {field.name: str(field) for field in cron.fields}
            assert (fields['hour'], fields['minute']) == ('18', '35') and str(cron.timezone) == 'Asia/Shanghai'
            assert jobs['outbox_flush'].trigger.interval.total_seconds() == 30
            jobs['reading_share'].modify(next_run_time=NOW)
            status = bot_module.scheduled_status()
            assert '业务调度：已启用' in status and 'outbox：已启用' in status
            assert '下次阅读分享：2026-12-24 20:00:00（Asia/Shanghai）' in status
            await jobs['reading_share'].func()
            task.assert_awaited_once()
        else:
            assert bot_module.scheduled_status() == '业务调度：未启用\noutbox：未启用'
        scheduler.scheduler.shutdown(wait=False)
    asyncio.run(run())


def test_main_constructs_share_job_with_enable_flag():
    tree = ast.parse((Path(__file__).resolve().parents[2] / 'bot_main.py').read_text(encoding='utf-8'))
    call = next(node for node in ast.walk(tree) if isinstance(node, ast.Call)
                and isinstance(node.func, ast.Name) and node.func.id == 'ReadingShareJob')
    captured = []
    config = type('Config', (), {'owner_qq': 'owner', 'reading_share_enabled': False})()
    eval(compile(ast.Expression(body=call), '<reading-share-wiring>', 'eval'), {
        'ReadingShareJob': lambda *args, **kwargs: captured.append((args, kwargs)),
        'DEFAULT_DB': 'temporary-placeholder', 'config': config, 'json_llm': 'fake-llm', 'outbox_service': 'fake-outbox',
    })
    assert captured == [(('temporary-placeholder', 'owner', 'fake-llm', 'fake-outbox'), {'enabled': False})]
