import asyncio
import re
from dataclasses import dataclass
from datetime import datetime, timezone
from html import unescape
from html.parser import HTMLParser
from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit

import aiohttp
import feedparser


USER_AGENT = (
    'Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 '
    '(KHTML, like Gecko) Chrome/140.0 Safari/537.36'
)


@dataclass(frozen=True)
class Source:
    key: str
    name: str
    kind: str
    url: str
    timeout: float = 20.0
    topics: tuple[str, ...] = ()


SOURCES = (
    Source('qbitai', '量子位', 'chinese_media', 'https://www.qbitai.com/feed'),
    Source(
        'arxiv', 'arXiv cs.AI', 'paper',
        'https://export.arxiv.org/api/query?search_query=cat:cs.AI'
        '&sortBy=submittedDate&sortOrder=descending&max_results=10',
    ),
    Source('google_ai', 'Google AI Blog', 'company_blog', 'https://blog.google/technology/ai/rss/'),
)


@dataclass(frozen=True)
class NewsFetchResult:
    items: list[dict]
    stats: dict[str, dict]
    errors: dict[str, str]


TRACKING_PARAMS = {
    'spm', 'from', 'source', 'ref', 'fbclid', 'gclid', 'yclid', 'share',
    'share_source', 'mc_cid', 'mc_eid',
}


class _TextParser(HTMLParser):
    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.parts = []

    def handle_data(self, data: str) -> None:
        self.parts.append(data)


def clean_text(value: str) -> str:
    parser = _TextParser()
    parser.feed(unescape(value))
    parser.close()
    return ' '.join(' '.join(parser.parts).split())


def canonical_url(url: str) -> str:
    parts = urlsplit(url.strip())
    host = parts.netloc.lower().removeprefix('www.')
    path = parts.path.rstrip('/') or '/'
    if parts.hostname in {'arxiv.org', 'www.arxiv.org', 'export.arxiv.org'}:
        path = re.sub(r'^(/abs/\d{4}\.\d{4,5})v\d+$', r'\1', path)
    query = [
        (key, value) for key, value in parse_qsl(parts.query, keep_blank_values=True)
        if key.lower() not in TRACKING_PARAMS and not key.lower().startswith('utm_')
    ]
    return urlunsplit((parts.scheme.lower(), host, path, urlencode(sorted(query)), ''))


def title_key(title: str) -> str:
    return re.sub(r'[\W_]+', '', clean_text(title).lower())


def dedup(items: list[dict]) -> list[dict]:
    seen_urls = set()
    seen_titles = set()
    result = []
    for item in sorted(items, key=lambda entry: entry['published_at'] or '', reverse=True):
        url = item['canonical_url']
        title = item['title_key']
        if url in seen_urls or (title and title in seen_titles):
            continue
        seen_urls.add(url)
        if title:
            seen_titles.add(title)
        result.append(item)
    return result


def _parse(body: bytes, source: Source, fetched_at: str) -> tuple[list[dict], int]:
    feed = feedparser.parse(body)
    if not feed.version or (feed.bozo and not feed.entries):
        raise ValueError('invalid RSS/Atom feed')
    items = []
    for entry in feed.entries:
        title = clean_text(entry.get('title', ''))
        url = entry.get('link', '').strip()
        if not title or not url:
            continue
        published = entry.get('published_parsed') or entry.get('updated_parsed')
        published_at = (
            datetime(*published[:6], tzinfo=timezone.utc).isoformat().replace('+00:00', 'Z')
            if published else None
        )
        items.append({
            'source': source.name,
            'source_key': source.key,
            'kind': source.kind,
            'topics': list(source.topics),
            'title': title,
            'url': url,
            'canonical_url': canonical_url(url),
            'title_key': title_key(title),
            'summary': clean_text(entry.get('summary', '')),
            'published_at': published_at,
            'fetched_at': fetched_at,
            'raw_id': entry.get('id') or url,
        })
    return items, len(feed.entries)


async def _fetch_source(
    session: aiohttp.ClientSession, source: Source, fetched_at: str,
) -> tuple[list[dict], int]:
    async with session.get(source.url, timeout=aiohttp.ClientTimeout(total=source.timeout)) as response:
        response.raise_for_status()
        body = await response.read()
    return _parse(body, source, fetched_at)


async def fetch_all(now: datetime | None = None, *, sources=None) -> NewsFetchResult:
    now = now if now is not None else datetime.now(timezone.utc)
    if now.tzinfo is None or now.utcoffset() is None:
        raise ValueError('now must include a timezone')
    sources = tuple(SOURCES if sources is None else sources)
    fetched_at = now.astimezone(timezone.utc).isoformat().replace('+00:00', 'Z')
    async with aiohttp.ClientSession(headers={'User-Agent': USER_AGENT}) as session:
        results = await asyncio.gather(
            *(_fetch_source(session, source, fetched_at) for source in sources),
            return_exceptions=True,
        )
    items = []
    stats = {}
    errors = {}
    for source, result in zip(sources, results):
        if isinstance(result, BaseException):
            # Only source/network failures are isolated; programming errors and cancellation propagate.
            if not isinstance(result, (aiohttp.ClientError, TimeoutError, ValueError)):
                raise result
            errors[source.key] = f'{type(result).__name__}: {result}'
            stats[source.key] = {'status': 'error', 'fetched': 0, 'items': 0}
        else:
            source_items, fetched = result
            items.extend(source_items)
            stats[source.key] = {'status': 'ok', 'fetched': fetched, 'items': len(source_items)}
    return NewsFetchResult(items=dedup(items), stats=stats, errors=errors)
