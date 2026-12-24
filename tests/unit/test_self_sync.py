import asyncio
from datetime import datetime, timezone
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest

from src.jobs.self_sync import SelfSyncJob


NOW = datetime(2026, 12, 24, 3, 35, tzinfo=timezone.utc)


def test_sync_passes_current_time_and_dry_run_is_noop():
    service = SimpleNamespace(refresh=AsyncMock())
    job = SelfSyncJob(service, clock=lambda: NOW)
    asyncio.run(job())
    service.refresh.assert_awaited_once_with(now=NOW)
    service.refresh.reset_mock()
    asyncio.run(job(now=NOW, dry_run=True))
    service.refresh.assert_not_awaited()


def test_sync_validates_aware_even_for_dry_run():
    service = SimpleNamespace(refresh=AsyncMock())
    with pytest.raises(ValueError):
        asyncio.run(SelfSyncJob(service)(now=NOW.replace(tzinfo=None), dry_run=True))
    service.refresh.assert_not_awaited()


def test_sync_does_not_swallow_refresh_failure():
    service = SimpleNamespace(refresh=AsyncMock(side_effect=RuntimeError('failure')))
    with pytest.raises(RuntimeError):
        asyncio.run(SelfSyncJob(service)(now=NOW))
