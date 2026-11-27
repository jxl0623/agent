import asyncio
from contextlib import closing
from datetime import date, datetime, timezone
import json
from pathlib import Path

from src.core.dreams import DREAM_LABEL, Dream, validate_dream, write_dream
from src.core.events import EventStore
from src.core.metrics import SHANGHAI, utc_text
from src.providers.llm import JsonLLMProvider
from src.storage.db import connect


class DreamJob:
    def __init__(self, db_path: Path | str, owner_id: str, llm: JsonLLMProvider, *, clock=None):
        self.db_path = Path(db_path)
        self.owner_id = str(owner_id).strip()
        if not self.owner_id:
            raise ValueError('owner_id must be nonempty')
        self.llm = llm
        self.clock = clock if clock is not None else lambda: datetime.now(timezone.utc)

    def _existing(self, con, day: date) -> dict | None:
        row = con.execute(
            'SELECT d.content,d.source_event_ids FROM dreams d JOIN users u ON u.id=d.user_id '
            'WHERE u.qq=? AND d.date=?', (self.owner_id, day.isoformat()),
        ).fetchone()
        if row is None:
            return None
        return {'content': row['content'],
                'source_event_ids': json.loads(row['source_event_ids']) if row['source_event_ids'] is not None else None}

    def _events(self, con, day: date, current: datetime) -> list[dict]:
        return [dict(row) for row in EventStore(con).for_date(self.owner_id, day)
                if row['ts'] is not None and datetime.fromisoformat(row['ts']) <= current]

    def _load(self, day: date, current: datetime, dry_run: bool):
        with closing(connect(self.db_path)) as con:
            con.execute('BEGIN')
            existing = None if dry_run else self._existing(con, day)
            return existing, [] if existing is not None else self._events(con, day, current)

    def _save(self, day: date, current: datetime, dream: Dream) -> dict:
        with closing(connect(self.db_path)) as con, con:
            con.execute('BEGIN IMMEDIATE')
            existing = self._existing(con, day)
            if existing is not None:
                return existing
            validate_dream(dream, self._events(con, day, current))
            uid = con.execute('SELECT id FROM users WHERE qq=?', (self.owner_id,)).fetchone()[0]
            con.execute(
                'INSERT INTO dreams(user_id,date,content,source_event_ids) VALUES (?,?,?,?)',
                (uid, day.isoformat(), f'{DREAM_LABEL}\n{dream.content}',
                 json.dumps([item.event_id for item in dream.evidence])),
            )
            return self._existing(con, day)

    async def __call__(self, *, now: datetime | None = None, dry_run: bool = False,
                       run_date: date | None = None) -> dict | None:
        current = now if now is not None else self.clock()
        utc_text(current)
        day = run_date if run_date is not None else current.astimezone(SHANGHAI).date()
        if type(day) is not date or day > current.astimezone(SHANGHAI).date():
            raise ValueError('run_date must be today or a past calendar date')
        existing, events = await asyncio.to_thread(self._load, day, current, dry_run)
        if existing is not None:
            return existing
        if not events:
            return None
        dream = await write_dream(events, self.llm)
        if dry_run:
            return {'content': f'{DREAM_LABEL}\n{dream.content}',
                    'source_event_ids': [item.event_id for item in dream.evidence]}
        return await asyncio.to_thread(self._save, day, current, dream)
