import asyncio
from contextlib import closing
from datetime import datetime, time, timedelta, timezone
import json
from pathlib import Path

from openai import OpenAIError

from src.core.metrics import SHANGHAI, utc_text
from src.core.news import rank_and_summarize
from src.core.outbox import OutboxService
from src.core.scheduler import DailyWindow
from src.providers.llm import JsonLLMProvider, StructuredOutputError
from src.providers.news import fetch_all
from src.storage.db import connect


MORNING_WINDOW = DailyWindow(time(8), time(9, 30))
FALLBACK = '今天的 AI 早报暂时无法生成足够的可靠条目，本次先跳过新闻内容。'


class MorningNewsJob:
    def __init__(self, db_path: Path | str, owner_id: str, llm: JsonLLMProvider,
                 outbox: OutboxService, *, window: DailyWindow = MORNING_WINDOW, clock=None):
        self.db_path = Path(db_path)
        self.owner_id = str(owner_id)
        self.llm = llm
        self.outbox = outbox
        self.window = window
        self.clock = clock if clock is not None else lambda: datetime.now(timezone.utc)

    def _existing(self, run_date: str):
        with closing(connect(self.db_path)) as con:
            row = con.execute(
                "SELECT o.payload FROM outbox o JOIN users u ON u.id=o.user_id "
                "WHERE u.qq=? AND o.kind='morning_news' AND o.idem_key=?",
                (self.owner_id, run_date),
            ).fetchone()
            return json.loads(row['payload']) if row is not None else None

    def _save(self, candidates: list[dict], digest) -> list[int]:
        by_url = {item['url']: item for item in candidates}
        ids = []
        with closing(connect(self.db_path)) as con, con:
            for score, item in enumerate(digest.items):
                original = by_url[item.url]
                con.execute(
                    'INSERT INTO news_items(source,source_key,kind,url,canonical_url,title_key,title,summary,'
                    'published_at,fetched_at,raw_id,score) VALUES (?,?,?,?,?,?,?,?,?,?,?,?) '
                    'ON CONFLICT(canonical_url) DO UPDATE SET source=excluded.source,source_key=excluded.source_key,'
                    'kind=excluded.kind,url=excluded.url,title_key=excluded.title_key,title=excluded.title,'
                    'published_at=excluded.published_at,raw_id=excluded.raw_id,summary=excluded.summary,score=excluded.score,'
                    'fetched_at=excluded.fetched_at',
                    (item.source, original['source_key'], original['kind'], item.url, original['canonical_url'],
                     original['title_key'], item.title, item.summary, original['published_at'],
                     original['fetched_at'], original['raw_id'], len(digest.items) - score),
                )
                ids.append(con.execute('SELECT id FROM news_items WHERE canonical_url=?',
                                       (original['canonical_url'],)).fetchone()[0])
        return ids

    async def __call__(self, *, now: datetime | None = None, dry_run: bool = False) -> str:
        current = now if now is not None else self.clock()
        utc_text(current)
        day = current.astimezone(SHANGHAI).date()
        if not dry_run and not self.window.contains(current, day):
            return ''
        existing = None if dry_run else await asyncio.to_thread(self._existing, day.isoformat())
        if existing is not None:
            await self.outbox.flush(now=now if now is not None else self.clock())
            return existing['text']
        fetched = await fetch_all(now=current)
        candidates = []
        for item in fetched.items:
            if item['published_at'] is None:
                continue
            published = datetime.fromisoformat(item['published_at'])
            hours = 72 if item['kind'] == 'paper' else 48
            if current - timedelta(hours=hours) <= published <= current:
                candidates.append(item)
        digest = None
        if len(candidates) >= 3:
            try:
                digest = await rank_and_summarize(candidates, self.llm)
            except (OpenAIError, StructuredOutputError):
                # M2-6 explicitly requires a short honest notice on upstream failure.
                digest = None
        text = FALLBACK
        if digest is not None:
            blocks = [f'早安，{day} 的 AI 早报：']
            for index, item in enumerate(digest.items, 1):
                blocks.append(f'{index}. {item.title}\n{item.summary}\n推荐理由：{item.why}\n来源：{item.source}\n{item.url}')
            text = '\n\n'.join(blocks)
        if dry_run:
            return text
        ids = await asyncio.to_thread(self._save, candidates, digest) if digest is not None else []
        await asyncio.to_thread(self.outbox.enqueue, self.owner_id, 'morning_news',
                                {'text': text, 'news_ids': ids}, current, day.isoformat())
        await self.outbox.flush(now=now if now is not None else self.clock())
        return text
