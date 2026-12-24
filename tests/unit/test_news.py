import asyncio
from contextlib import asynccontextmanager
from dataclasses import replace
from datetime import datetime, timedelta, timezone
import socket

from aiohttp import web
import pytest

from src.providers import news


NOW = datetime(2026, 11, 25, 12, tzinfo=timezone(timedelta(hours=8)))
RSS = b'''<?xml version="1.0" encoding="UTF-8"?>
<rss version="2.0"><channel><title>RSS fixture</title>
<item><title>RSS article</title><link>https://example.org/news?utm_source=rss</link>
<guid>rss-id</guid><description>Feed summary</description>
<pubDate>Wed, 25 Nov 2026 10:30:00 +0800</pubDate></item>
</channel></rss>'''
ATOM = b'''<?xml version="1.0" encoding="UTF-8"?>
<feed xmlns="http://www.w3.org/2005/Atom"><title>Atom fixture</title>
<entry><id>urn:paper:1</id><title>Atom article</title>
<link rel="alternate" href="https://arxiv.org/abs/2611.00001v1"/>
<summary>Paper summary</summary><published>2026-11-24T20:00:00Z</published>
<updated>2026-11-25T00:00:00Z</updated></entry></feed>'''


@asynccontextmanager
async def serve_sources(monkeypatch, handler, timeout=2):
    app = web.Application()
    app.router.add_get('/{key}', handler)
    runner = web.AppRunner(app)
    await runner.setup()
    sock = socket.socket()
    sock.bind(('127.0.0.1', 0))
    sock.setblocking(False)
    port = sock.getsockname()[1]
    site = web.SockSite(runner, sock)
    try:
        await site.start()
        monkeypatch.setattr(news, 'SOURCES', tuple(
            replace(source, url=f'http://127.0.0.1:{port}/{source.key}', timeout=timeout)
            for source in news.SOURCES
        ))
        yield
    finally:
        await runner.cleanup()


def test_fetches_three_sources_concurrently_with_metadata(monkeypatch):
    async def run():
        requests = []
        all_started = asyncio.Event()

        async def handler(request):
            requests.append(request.match_info['key'])
            assert 'Mozilla/' in request.headers['User-Agent']
            if len(requests) == 3:
                all_started.set()
            await asyncio.wait_for(all_started.wait(), 1)
            body = ATOM if request.match_info['key'] == 'arxiv' else RSS
            if request.match_info['key'] == 'google_ai':
                body = body.replace(b'RSS article', b'Google article').replace(b'/news?', b'/google?')
            return web.Response(body=body, content_type='application/xml')

        async with serve_sources(monkeypatch, handler):
            result = await asyncio.wait_for(news.fetch_all(now=NOW), 2)
        assert set(requests) == {'qbitai', 'arxiv', 'google_ai'}
        assert result.errors == {}
        assert len(result.items) == 3
        assert all(stat == {'status': 'ok', 'fetched': 1, 'items': 1}
                   for stat in result.stats.values())
        items = {item['source_key']: item for item in result.items}
        assert items['qbitai']['source'] == '量子位'
        assert items['qbitai']['kind'] == 'chinese_media'
        assert items['qbitai']['url'] == 'https://example.org/news?utm_source=rss'
        assert items['qbitai']['raw_id'] == 'rss-id'
        assert items['qbitai']['published_at'] == '2026-11-25T02:30:00Z'
        assert items['arxiv']['kind'] == 'paper'
        assert items['arxiv']['raw_id'] == 'urn:paper:1'
        assert items['arxiv']['published_at'] == '2026-11-24T20:00:00Z'
        assert items['google_ai']['kind'] == 'company_blog'
        assert all(item['fetched_at'] == '2026-11-25T04:00:00Z' for item in result.items)
        assert items['arxiv']['summary'] == 'Paper summary'
        assert all(item['topics'] == [] for item in result.items)
        assert set(result.stats) == {'qbitai', 'arxiv', 'google_ai'}

    asyncio.run(run())


@pytest.mark.parametrize('failure', ['http', 'parse', 'timeout'])
def test_source_failure_is_reported_without_losing_other_sources(monkeypatch, failure):
    async def run():
        release = asyncio.Event()

        async def handler(request):
            if request.match_info['key'] == 'arxiv':
                if failure == 'http':
                    return web.Response(status=503)
                if failure == 'parse':
                    return web.Response(text='<html>not a feed</html>')
                await release.wait()
            body = RSS
            if request.match_info['key'] == 'google_ai':
                body = body.replace(b'RSS article', b'Google article').replace(b'/news?', b'/google?')
            return web.Response(body=body, content_type='application/xml')

        async with serve_sources(monkeypatch, handler):
            monkeypatch.setattr(news, 'SOURCES', tuple(
                replace(source, timeout=0.05) if source.key == 'arxiv' else source
                for source in news.SOURCES
            ))
            try:
                result = await news.fetch_all(now=NOW)
            finally:
                release.set()
        assert {item['source_key'] for item in result.items} == {'qbitai', 'google_ai'}
        assert set(result.errors) == {'arxiv'}
        assert result.stats['arxiv'] == {'status': 'error', 'fetched': 0, 'items': 0}
        error_type = {'http': 'ClientResponseError', 'parse': 'ValueError', 'timeout': 'TimeoutError'}
        assert result.errors['arxiv'].startswith(error_type[failure] + ':')

    asyncio.run(run())


def test_all_sources_fail_without_creating_news(monkeypatch):
    async def run():
        async def handler(request):
            return web.Response(status=503)

        async with serve_sources(monkeypatch, handler):
            result = await news.fetch_all(now=NOW)
        assert result.items == []
        assert set(result.errors) == {'qbitai', 'arxiv', 'google_ai'}
        assert all(stat['status'] == 'error' for stat in result.stats.values())

    asyncio.run(run())


def test_incomplete_entries_and_missing_dates_are_not_fabricated(monkeypatch):
    async def run():
        body = b'''<rss version="2.0"><channel><title>Entry fixture</title>
        <item><title>Valid</title><link>https://example.org/valid</link></item>
        <item><title>Missing link</title></item>
        <item><link>https://example.org/missing-title</link></item>
        </channel></rss>'''

        async def handler(request):
            return web.Response(body=body, content_type='application/xml')

        async with serve_sources(monkeypatch, handler):
            result = await news.fetch_all(now=NOW)
        assert result.errors == {}
        assert len(result.items) == 1
        assert all(item['published_at'] is None for item in result.items)
        assert all(item['raw_id'] == 'https://example.org/valid' for item in result.items)
        assert all(stat['fetched'] == 3 and stat['items'] == 1 for stat in result.stats.values())

    asyncio.run(run())


def test_empty_feed_is_distinct_from_a_fetch_error(monkeypatch):
    async def run():
        async def handler(request):
            return web.Response(body=b'<rss version="2.0"><channel><title>Empty</title></channel></rss>')

        async with serve_sources(monkeypatch, handler):
            result = await news.fetch_all(now=NOW)
        assert result.items == []
        assert result.errors == {}
        assert all(stat == {'status': 'ok', 'fetched': 0, 'items': 0}
                   for stat in result.stats.values())

    asyncio.run(run())


def test_fetch_all_rejects_naive_clock():
    with pytest.raises(ValueError, match='timezone'):
        asyncio.run(news.fetch_all(now=datetime(2026, 11, 25)))


def test_cancellation_is_propagated(monkeypatch):
    async def run():
        started = asyncio.Event()
        release = asyncio.Event()

        async def handler(request):
            started.set()
            await release.wait()
            return web.Response(body=RSS)

        async with serve_sources(monkeypatch, handler):
            task = asyncio.create_task(news.fetch_all(now=NOW))
            try:
                await asyncio.wait_for(started.wait(), 1)
                task.cancel()
                with pytest.raises(asyncio.CancelledError):
                    await task
            finally:
                release.set()

    asyncio.run(run())


def test_fetch_all_normalizes_and_deduplicates_across_sources(monkeypatch):
    async def run():
        async def handler(request):
            if request.match_info['key'] == 'arxiv':
                return web.Response(body=ATOM, content_type='application/xml')
            body = RSS.replace(b'RSS article', b'&lt;b&gt;RSS article&lt;/b&gt;')
            body = body.replace(b'Feed summary', b'&lt;p&gt;Feed &amp; summary&lt;/p&gt;')
            if request.match_info['key'] == 'google_ai':
                body = body.replace(b'?utm_source=rss', b'/#copy')
                body = body.replace(b'Wed, 25 Nov 2026', b'Tue, 24 Nov 2026')
            return web.Response(body=body, content_type='application/xml')

        async with serve_sources(monkeypatch, handler):
            result = await news.fetch_all(now=NOW)
        assert result.errors == {}
        assert len(result.items) == 2
        assert {item['source_key'] for item in result.items} == {'qbitai', 'arxiv'}
        rss = next(item for item in result.items if item['source_key'] == 'qbitai')
        assert rss['title'] == 'RSS article'
        assert rss['summary'] == 'Feed & summary'
        assert rss['url'] == 'https://example.org/news?utm_source=rss'
        assert rss['canonical_url'] == 'https://example.org/news'
        assert rss['title_key'] == 'rssarticle'
        assert all(stat['items'] == 1 for stat in result.stats.values())

    asyncio.run(run())


def test_source_positional_arguments_remain_compatible():
    source = news.Source('local', 'Local', 'reading', 'https://example.org/feed')
    assert source.timeout == 20.0 and source.topics == ()
    source = news.Source('local', 'Local', 'reading', 'https://example.org/feed', 0.5, ('科普与天文',))
    assert source.timeout == 0.5 and source.topics == ('科普与天文',)


@pytest.mark.parametrize('mode', ['subset', 'empty', 'generator'])
def test_explicit_sources_controls_items_stats_errors_and_skips_defaults(monkeypatch, mode):
    async def run():
        called = []

        async def handler(request):
            called.append(request.match_info['key'])
            return web.Response(body=RSS)

        async with serve_sources(monkeypatch, handler):
            sources = (replace(news.SOURCES[0], topics=('科普与天文',)),)
            if mode == 'empty':
                sources = ()
            elif mode == 'generator':
                sources = iter(sources)
            result = await news.fetch_all(now=NOW, sources=sources)
        assert called == ([] if mode == 'empty' else ['qbitai'])
        assert set(result.stats) == (set() if mode == 'empty' else {'qbitai'})
        assert result.errors == {}
        assert len(result.items) == (0 if mode == 'empty' else 1)
        if result.items:
            assert result.items[0]['topics'] == ['科普与天文']
    asyncio.run(run())
