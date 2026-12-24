import asyncio
from contextlib import closing
from datetime import datetime, timedelta, timezone
import json
from pathlib import Path

from src.core.events import EventStore
from src.core.metrics import SHANGHAI, utc_text
from src.core.reading import DEFAULT_TOPICS, ReadingNote, select_reading
from src.providers.llm import JsonLLMProvider
from src.providers.reading_sources import fetch_reading
from src.storage.db import connect


class ReadingJob:
    def __init__(self, db_path: Path | str, owner_id: str, llm: JsonLLMProvider,
                 *, enabled: bool = True, clock=None):
        self.db_path = Path(db_path)
        self.owner_id = str(owner_id).strip()
        if not self.owner_id:
            raise ValueError('owner_id must be nonempty')
        self.llm = llm
        self.enabled = enabled
        self.clock = clock if clock is not None else lambda: datetime.now(timezone.utc)

    def _existing(self, con, day: str) -> str | None:
        row = con.execute(
            'SELECT e.content FROM daily_events e JOIN users u ON u.id=e.user_id '
            'WHERE u.qq=? AND e.dedupe_key=?', (self.owner_id, f'reading:{day}'),
        ).fetchone()
        return row['content'] if row is not None else None

    def _load(self, day: str, dry_run: bool):
        with closing(connect(self.db_path)) as con:
            con.execute('BEGIN')
            existing = None if dry_run else self._existing(con, day)
            if existing is not None:
                return existing, []
            topics = list(dict.fromkeys(row['topic'] for row in con.execute(
                'SELECT i.topic FROM interests i JOIN users u ON u.id=i.user_id '
                "WHERE u.qq=? AND i.topic IS NOT NULL AND trim(i.topic)<>'' "
                'ORDER BY i.curiosity DESC,i.last_explored,i.id', (self.owner_id,),
            )))
            topics.extend(topic for topic in DEFAULT_TOPICS if topic not in topics)
            return None, topics or list(DEFAULT_TOPICS)

    def _save(self, current: datetime, candidate: dict, note: ReadingNote, text: str) -> str:
        day = current.astimezone(SHANGHAI).date().isoformat()
        timestamp = utc_text(current)
        with closing(connect(self.db_path)) as con, con:
            con.execute('BEGIN IMMEDIATE')
            existing = self._existing(con, day)
            if existing is not None:
                return existing
            con.execute('INSERT INTO users(qq,created_at) VALUES (?,?) ON CONFLICT(qq) DO NOTHING',
                        (self.owner_id, timestamp))
            uid = con.execute('SELECT id FROM users WHERE qq=?', (self.owner_id,)).fetchone()[0]
            con.execute(
                'INSERT INTO news_items(source,source_key,kind,url,canonical_url,title_key,title,summary,'
                'published_at,fetched_at,raw_id) VALUES (?,?,?,?,?,?,?,?,?,?,?) '
                'ON CONFLICT(canonical_url) DO NOTHING',
                tuple(candidate[key] for key in ('source', 'source_key', 'kind', 'url', 'canonical_url',
                      'title_key', 'title', 'summary', 'published_at', 'fetched_at', 'raw_id')),
            )
            news_id = con.execute('SELECT id FROM news_items WHERE canonical_url=?',
                                  (candidate['canonical_url'],)).fetchone()[0]
            cursor = con.execute(
                'INSERT INTO knowledge_notes(user_id,topic,raw,summary,created_at,source_type,source_id) '
                "VALUES (?,?,?,?,?,'news',?)",
                (uid, note.topic, json.dumps(candidate, ensure_ascii=False), note.note, timestamp, news_id),
            )
            EventStore(con).record_event(self.owner_id, 'reading', text, current.astimezone(timezone.utc),
                                         'knowledge', cursor.lastrowid, dedupe_key=f'reading:{day}')
            interest = con.execute('SELECT id FROM interests WHERE user_id=? AND topic=? ORDER BY id LIMIT 1',
                                   (uid, note.topic)).fetchone()
            if interest is None:
                con.execute('INSERT INTO interests(user_id,topic,last_explored) VALUES (?,?,?)',
                            (uid, note.topic, timestamp))
            else:
                con.execute('UPDATE interests SET last_explored=? WHERE id=?', (timestamp, interest['id']))
            return text

    async def __call__(self, *, now: datetime | None = None, dry_run: bool = False) -> str:
        if not self.enabled:
            return ''
        current = now if now is not None else self.clock()
        utc_text(current)
        day = current.astimezone(SHANGHAI).date().isoformat()
        existing, topics = await asyncio.to_thread(self._load, day, dry_run)
        if existing is not None:
            return existing
        fetched = await fetch_reading(now=current)
        if fetched.stats and len(fetched.errors) == len(fetched.stats):
            raise RuntimeError('all reading sources failed')
        candidates = []
        for item in fetched.items:
            if not item['summary'].strip() or item['published_at'] is None:
                continue
            published = datetime.fromisoformat(item['published_at'])
            hours = 72 if item['kind'] == 'paper' else 48
            if current - timedelta(hours=hours) <= published <= current:
                candidates.append(item)
        if not candidates:
            return ''
        note = await select_reading(candidates, topics, self.llm)
        candidate = next(item for item in candidates if item['url'] == note.url)
        text = (f"{day} 阅读笔记（仅据 RSS/Atom 提要，未抓取全文）\n兴趣：{note.topic}"
                f"\n标题：{candidate['title']}\n来源：{candidate['source']}\n链接：{note.url}\n{note.note}")
        if dry_run:
            return text
        return await asyncio.to_thread(self._save, current, candidate, note, text)
