from datetime import datetime, timezone

from src.core.metrics import utc_text


class SelfSyncJob:
    def __init__(self, service, *, clock=None):
        self.service = service
        self.clock = clock if clock is not None else lambda: datetime.now(timezone.utc)

    async def __call__(self, *, now=None, dry_run=False) -> None:
        current = now if now is not None else self.clock()
        utc_text(current)
        if dry_run:
            return
        await self.service.refresh(now=current)
