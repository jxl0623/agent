import asyncio
from contextlib import closing
from datetime import date, datetime, time, timezone
import json
from pathlib import Path

from src.core.daily_writing import DailyWriting, write_daily_artifacts
from src.core.events import EventStore
from src.core.metrics import SHANGHAI, utc_text
from src.providers.llm import JsonLLMProvider
from src.storage.db import connect


class DailyWritingJob:
    def __init__(self, db_path: Path | str, owner_id: str, llm: JsonLLMProvider, *,
                 writing_time: time = time(23, 30), clock=None):
        self.db_path = Path(db_path)
        self.owner_id = str(owner_id).strip()
        if not self.owner_id:
            raise ValueError('owner_id must be nonempty')
        if (not isinstance(writing_time, time) or writing_time.tzinfo is not None
                or writing_time.second != 0 or writing_time.microsecond != 0):
            raise ValueError('writing_time must be a local whole-minute time without timezone')
        self.writing_time = writing_time
        self.llm = llm
        self.clock = clock if clock is not None else lambda: datetime.now(timezone.utc)

    def _existing(self, con, day: date):
        summary = con.execute(
            'SELECT s.summary,s.source_event_ids FROM daily_summaries s JOIN users u ON u.id=s.user_id '
            'WHERE u.qq=? AND s.date=?', (self.owner_id, day.isoformat()),
        ).fetchone()
        diary = con.execute(
            'SELECT d.content,d.source_event_ids,d.mood FROM diaries d JOIN users u ON u.id=d.user_id '
            'WHERE u.qq=? AND d.date=?', (self.owner_id, day.isoformat()),
        ).fetchone()
        if summary is None or diary is None:
            return None
        return {'summary': summary['summary'], 'diary': diary['content'], 'mood': diary['mood'],
                'summary_source_event_ids': json.loads(summary['source_event_ids']) if summary['source_event_ids'] is not None else None,
                'diary_source_event_ids': json.loads(diary['source_event_ids']) if diary['source_event_ids'] is not None else None}

    def _load(self, day: date, current: datetime, regenerate: bool):
        with closing(connect(self.db_path)) as con:
            con.execute('BEGIN')
            existing = None if regenerate else self._existing(con, day)
            if existing is not None:
                return existing, []
            return None, [dict(row) for row in EventStore(con).for_date(self.owner_id, day)
                          if row['ts'] is not None and datetime.fromisoformat(row['ts']) <= current]

    def _save(self, day: date, writing: DailyWriting, regenerate: bool):
        sources = json.dumps([item.event_id for item in writing.evidence])
        diary_sources = json.dumps(writing.diary_event_ids)
        with closing(connect(self.db_path)) as con, con:
            con.execute('BEGIN IMMEDIATE')
            uid = con.execute('SELECT id FROM users WHERE qq=?', (self.owner_id,)).fetchone()[0]
            summary_conflict = ('DO UPDATE SET summary=excluded.summary,source_event_ids=excluded.source_event_ids,'
                                'mood=excluded.mood,highlights=NULL') if regenerate else 'DO NOTHING'
            diary_conflict = ('DO UPDATE SET content=excluded.content,source_event_ids=excluded.source_event_ids,'
                              'mood=excluded.mood') if regenerate else 'DO NOTHING'
            con.execute(
                'INSERT INTO daily_summaries(user_id,date,summary,source_event_ids,mood) VALUES (?,?,?,?,?) '
                'ON CONFLICT(user_id,date) ' + summary_conflict,
                (uid, day.isoformat(), writing.summary, sources, writing.mood),
            )
            con.execute(
                'INSERT INTO diaries(user_id,date,content,source_event_ids,mood) VALUES (?,?,?,?,?) '
                'ON CONFLICT(user_id,date) ' + diary_conflict,
                (uid, day.isoformat(), writing.diary, diary_sources, writing.mood),
            )
            return self._existing(con, day)

    async def __call__(self, *, now: datetime | None = None, dry_run: bool = False,
                       run_date: date | None = None, regenerate: bool = False) -> dict | None:
        current = now if now is not None else self.clock()
        utc_text(current)
        local = current.astimezone(SHANGHAI)
        day = run_date if run_date is not None else local.date()
        if type(day) is not date or day > local.date():
            raise ValueError('run_date must be today or a past calendar date')
        if not dry_run and day == local.date() and local.time() < self.writing_time:
            return None
        existing, events = await asyncio.to_thread(self._load, day, current, regenerate or dry_run)
        if existing is not None:
            return existing
        if not events:
            return None
        writing = await write_daily_artifacts(events, self.llm)
        if dry_run:
            sources = [item.event_id for item in writing.evidence]
            return {'summary': writing.summary, 'diary': writing.diary, 'mood': writing.mood,
                    'summary_source_event_ids': sources, 'diary_source_event_ids': writing.diary_event_ids}
        return await asyncio.to_thread(self._save, day, writing, regenerate)
