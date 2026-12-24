import asyncio
from contextlib import closing
from datetime import datetime, time, timezone
import json
from pathlib import Path

from src.core.events import EventStore
from src.core.metrics import SHANGHAI, utc_text
from src.core.outbox import OutboxService
from src.core.review import compose_review_message, select_review_events
from src.core.scheduler import DailyWindow
from src.providers.llm import JsonLLMProvider
from src.storage.db import connect


BEDTIME_WINDOW = DailyWindow(time(22), time(23, 30))


class BedtimeReviewJob:
    def __init__(self, db_path: Path | str, owner_id: str, llm: JsonLLMProvider,
                 outbox: OutboxService, *, clock=None):
        self.db_path = Path(db_path)
        self.owner_id = str(owner_id).strip()
        if not self.owner_id:
            raise ValueError('owner_id must be nonempty')
        self.llm = llm
        self.outbox = outbox
        self.clock = clock if clock is not None else lambda: datetime.now(timezone.utc)

    def _load(self, current: datetime, dry_run: bool):
        day = current.astimezone(SHANGHAI).date()
        with closing(connect(self.db_path)) as con:
            if not dry_run:
                row = con.execute(
                    "SELECT o.payload FROM outbox o JOIN users u ON u.id=o.user_id "
                    "WHERE u.qq=? AND o.kind='bedtime_review' AND o.idem_key=?",
                    (self.owner_id, day.isoformat()),
                ).fetchone()
                if row is not None:
                    return json.loads(row['payload']), []
            events = [dict(row) for row in EventStore(con).for_date(self.owner_id, day)
                      if row['ts'] is not None and datetime.fromisoformat(row['ts']) <= current]
            return None, events

    async def __call__(self, *, now: datetime | None = None, dry_run: bool = False) -> str:
        current = now if now is not None else self.clock()
        utc_text(current)
        day = current.astimezone(SHANGHAI).date()
        if not dry_run and not BEDTIME_WINDOW.contains(current, day):
            return ''
        existing, events = await asyncio.to_thread(self._load, current, dry_run)
        if existing is not None:
            await self.outbox.flush(now=now if now is not None else self.clock())
            return existing['text']
        if len(events) < 2:
            return ''
        selection = await select_review_events(events, self.llm)
        review = await compose_review_message(events, selection, self.llm)
        text = review.message
        if dry_run:
            return text
        payload = {'text': text, 'source_event_ids': selection.highlight_event_ids}
        await asyncio.to_thread(self.outbox.enqueue, self.owner_id, 'bedtime_review', payload,
                                current, day.isoformat())
        await self.outbox.flush(now=now if now is not None else self.clock())
        return text
