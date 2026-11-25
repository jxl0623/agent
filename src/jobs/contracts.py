"""Contract for scheduled jobs; scheduling is not implemented yet."""

from datetime import datetime
from typing import Protocol


class Job(Protocol):
    async def __call__(self, *, now: datetime | None = None, dry_run: bool = False) -> None: ...
