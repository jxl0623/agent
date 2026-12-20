import asyncio
from collections.abc import Callable, Sequence
from datetime import datetime, timedelta, timezone

from src.core.metrics import SHANGHAI, utc_text
from src.core.scheduler import SchedulerService


class StartupCompensator:
    def __init__(
        self,
        scheduler: SchedulerService,
        internal_jobs: Sequence[tuple[str, object]],
        *,
        clock: Callable[[], datetime] | None = None,
    ):
        jobs = []
        seen = set()
        for job_id, job in internal_jobs:
            if not isinstance(job_id, str) or not job_id.strip():
                raise ValueError('job_id must not be empty')
            if job_id in seen:
                raise ValueError('job_id must not be duplicated')
            if not callable(job):
                raise ValueError('job must be callable')
            seen.add(job_id)
            jobs.append((job_id, job))
        selected_clock = clock if clock is not None else getattr(
            scheduler, 'clock', lambda: datetime.now(timezone.utc)
        )
        if not callable(selected_clock):
            raise ValueError('clock must be callable')
        self.scheduler = scheduler
        self.internal_jobs = tuple(jobs)
        self.clock = selected_clock

    async def run(self, *, now: datetime | None = None) -> dict:
        current = now if now is not None else self.clock()
        utc_text(current)
        recovered = await asyncio.to_thread(self.scheduler.recover_stale_runs, current)
        day = current.astimezone(SHANGHAI).date() - timedelta(days=1)
        outcomes = {}
        for job_id, job in self.internal_jobs:
            async def compensated(*, now, dry_run):
                return await job(now=now, dry_run=False, run_date=day)

            try:
                executed = await self.scheduler.run_job(job_id, compensated, day, now=current)
            except Exception:
                outcomes[job_id] = 'failed'
            else:
                outcomes[job_id] = 'success' if executed else 'skipped'
        return {
            'date': day.isoformat(),
            'recovered_running': recovered,
            'outcomes': outcomes,
        }
