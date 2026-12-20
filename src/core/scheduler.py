import asyncio
from collections.abc import Callable
from contextlib import closing
from dataclasses import dataclass
from datetime import date, datetime, time, timezone
from pathlib import Path

from apscheduler.events import EVENT_SCHEDULER_SHUTDOWN
from apscheduler.schedulers.asyncio import AsyncIOScheduler
from apscheduler.triggers.cron import CronTrigger

from src.core.metrics import SHANGHAI, utc_text
from src.jobs.contracts import Job
from src.storage.db import connect


STALE_RUNNING_ERROR = 'StaleRunning'


@dataclass(frozen=True)
class DailyWindow:
    start: time
    end: time

    def __post_init__(self):
        if (self.start.tzinfo is not None or self.end.tzinfo is not None
                or self.start.microsecond or self.end.microsecond or self.start >= self.end):
            raise ValueError('daily window must have whole-second local times with start < end')

    def contains(self, now: datetime, run_date: date) -> bool:
        utc_text(now)
        lower = datetime.combine(run_date, self.start, SHANGHAI)
        upper = datetime.combine(run_date, self.end, SHANGHAI)
        return lower <= now <= upper

    def trigger(self, *, jitter: int | None = None) -> CronTrigger:
        span = int((datetime.combine(date.min, self.end) - datetime.combine(date.min, self.start)).total_seconds())
        jitter = span if jitter is None else jitter
        if not isinstance(jitter, int) or not 0 <= jitter <= span:
            raise ValueError('jitter must be seconds within the daily window')
        return CronTrigger(
            hour=self.start.hour, minute=self.start.minute, second=self.start.second,
            timezone=SHANGHAI, jitter=jitter,
        )


class SchedulerService:
    def __init__(self, db_path: Path | str, *, clock: Callable[[], datetime] | None = None):
        self.db_path = Path(db_path)
        self.clock = clock if clock is not None else lambda: datetime.now(timezone.utc)
        self.scheduler = AsyncIOScheduler(
            timezone=SHANGHAI,
            job_defaults={'coalesce': True, 'max_instances': 1, 'misfire_grace_time': 30},
        )
        self._owner_lock = asyncio.Lock()
        self._tasks: set[asyncio.Task] = set()

    def start(self, bot) -> None:
        asyncio.get_running_loop()
        self.scheduler.start()
        bot.on_close()(self.shutdown)

    async def shutdown(self) -> None:
        if not self.scheduler.running:
            return
        stopped = asyncio.Event()

        def on_stopped(event):
            stopped.set()

        tasks = tuple(self._tasks)
        self.scheduler.add_listener(on_stopped, EVENT_SCHEDULER_SHUTDOWN)
        self.scheduler.shutdown(wait=False)
        await stopped.wait()
        self.scheduler.remove_listener(on_stopped)
        for task in tasks:
            if not task.cancelling():
                task.cancel()
        if tasks:
            await asyncio.gather(*tasks, return_exceptions=True)

    def add_job(self, job_id: str, trigger, func: Job, **kwargs):
        if not job_id.strip():
            raise ValueError('job_id must not be empty')
        if kwargs.get('max_instances', 1) != 1:
            raise ValueError('a job may only have one running instance')
        window = kwargs.pop('window', None)

        async def dispatch():
            now = self.clock()
            utc_text(now)
            run_date = now.astimezone(SHANGHAI).date()
            return await self.run_job(job_id, func, run_date, window=window)

        return self.scheduler.add_job(dispatch, trigger, id=job_id, **kwargs)

    def recover_stale_runs(self, now: datetime | None = None) -> int:
        current = now if now is not None else self.clock()
        finished_at = utc_text(current)
        with closing(connect(self.db_path)) as con, con:
            con.execute('BEGIN IMMEDIATE')
            updated = con.execute(
                "UPDATE job_runs SET status='failed',finished_at=?,error=? WHERE status='running'",
                (finished_at, STALE_RUNNING_ERROR),
            )
            return updated.rowcount

    def _claim(self, job_id: str, run_date: date, now: datetime, allowed: bool) -> bool:
        with closing(connect(self.db_path)) as con, con:
            con.execute('BEGIN IMMEDIATE')
            row = con.execute(
                'SELECT status FROM job_runs WHERE job=? AND run_date=?',
                (job_id, run_date.isoformat()),
            ).fetchone()
            if row is not None and row['status'] != 'failed':
                return False
            # Cross-job serialization relies on the single-process, single-instance owner contract;
            # _owner_lock enforces it within this process.
            con.execute(
                'INSERT INTO job_runs(job,run_date,status,started_at,finished_at,error) VALUES (?,?,?,?,?,NULL) '
                'ON CONFLICT(job,run_date) DO UPDATE SET status=excluded.status,started_at=excluded.started_at,'
                'finished_at=excluded.finished_at,error=NULL',
                (job_id, run_date.isoformat(), 'running' if allowed else 'skipped',
                 utc_text(now), None if allowed else utc_text(now)),
            )
            return allowed

    def _finish(self, job_id: str, run_date: date, now: datetime, error: str | None = None) -> None:
        with closing(connect(self.db_path)) as con, con:
            updated = con.execute(
                "UPDATE job_runs SET status=?,finished_at=?,error=? WHERE job=? AND run_date=? AND status='running'",
                ('failed' if error else 'success', utc_text(now), error, job_id, run_date.isoformat()),
            )
            if updated.rowcount != 1:
                raise RuntimeError('job claim changed before completion')

    async def run_job(
        self, job_id: str, func: Job, run_date: date | str, dry_run: bool = False,
        *, now: datetime | None = None, window: DailyWindow | None = None,
    ) -> bool:
        if not job_id.strip():
            raise ValueError('job_id must not be empty')
        run_date = date.fromisoformat(run_date) if isinstance(run_date, str) else run_date
        if type(run_date) is not date:
            raise ValueError('run_date must be a calendar date')
        async with self._owner_lock:
            current = now if now is not None else self.clock()
            utc_text(current)
            allowed = window is None or window.contains(current, run_date)
            if dry_run:
                if allowed:
                    await func(now=current, dry_run=True)
                return allowed
            task = asyncio.current_task()
            self._tasks.add(task)
            claim = asyncio.create_task(asyncio.to_thread(self._claim, job_id, run_date, current, allowed))
            try:
                try:
                    claimed = await asyncio.shield(claim)
                except asyncio.CancelledError:
                    # Cancelling an await cannot stop a SQLite worker already committing.
                    if await claim:
                        await asyncio.to_thread(self._finish, job_id, run_date, current, 'CancelledError')
                    raise
                if not claimed:
                    return False
                try:
                    await func(now=current, dry_run=False)
                except (Exception, asyncio.CancelledError) as exc:
                    finished = now if now is not None else self.clock()
                    await asyncio.to_thread(self._finish, job_id, run_date, finished, type(exc).__name__)
                    raise
                else:
                    finished = now if now is not None else self.clock()
                    await asyncio.to_thread(self._finish, job_id, run_date, finished)
                    return True
            finally:
                self._tasks.discard(task)
