import asyncio
from contextlib import closing
from datetime import datetime, timezone
from pathlib import Path
import sqlite3

from src.core.metrics import utc_text
from src.core.outbox import count_reading_shares
from src.core.reading_share import compose_reading_share, find_shareable_note


class ReadingShareJob:
    def __init__(self, db_path, owner_id, llm, outbox, *, enabled=False, clock=None):
        self.db_path = Path(db_path)
        self.owner_id = str(owner_id)
        self.llm = llm
        self.outbox = outbox
        self.enabled = enabled
        self.clock = clock if clock is not None else lambda: datetime.now(timezone.utc)

    def _weekly_cap_reached(self, now):
        cap = self.outbox.policy.reading_share_weekly_cap
        if cap == 0:
            return True
        with closing(sqlite3.connect(self.db_path.resolve().as_uri() + '?mode=ro', uri=True)) as con:
            owner = con.execute('SELECT id FROM users WHERE qq=?', (self.owner_id,)).fetchone()
            return owner is not None and count_reading_shares(con, owner[0], now) >= cap

    async def __call__(self, *, now=None, dry_run=False) -> str:
        if not self.enabled:
            return ''
        current = now if now is not None else self.clock()
        utc_text(current)
        if await asyncio.to_thread(self._weekly_cap_reached, current):
            return ''
        note = await asyncio.to_thread(find_shareable_note, self.db_path, self.owner_id, current)
        if note is None:
            return ''
        share = await compose_reading_share(note, self.llm)
        text = f"{share.message}\n{note['url']}"
        if not dry_run:
            await asyncio.to_thread(self.outbox.enqueue, self.owner_id, 'reading_share',
                                    {'text': text, 'note_id': note['id']}, current, str(note['id']))
            await self.outbox.flush(now=now if now is not None else self.clock())
        return text
