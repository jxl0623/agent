from __future__ import annotations

import asyncio
from collections.abc import Callable
from datetime import datetime, timezone
from pathlib import Path

from src.core.backup import create_daily_backup
from src.core.metrics import SHANGHAI, utc_text


class DailyBackupJob:
    def __init__(
        self,
        db_path: Path | str,
        *,
        backup_dir: Path | str | None = None,
        keep_days: int = 7,
        clock: Callable[[], datetime] | None = None,
    ):
        self.db_path = Path(db_path)
        self.backup_dir = Path(backup_dir) if backup_dir is not None else None
        self.keep_days = keep_days
        self.clock = clock if clock is not None else lambda: datetime.now(timezone.utc)

    async def __call__(self, *, now=None, dry_run=False) -> dict:
        current = now if now is not None else self.clock()
        utc_text(current)
        day = current.astimezone(SHANGHAI).date()
        return await asyncio.to_thread(
            create_daily_backup,
            self.db_path,
            day=day,
            backup_dir=self.backup_dir,
            keep_days=self.keep_days,
            dry_run=dry_run,
        )
