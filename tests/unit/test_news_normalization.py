from copy import deepcopy

import pytest

from src.providers import news


@pytest.mark.parametrize(('url', 'expected'), [
    (' HTTPS://WWW.Example.COM/article/?utm_source=rss&b=2&a=1#section ',
     'https://example.com/article?a=1&b=2'),
    ('https://example.com/?UTM_CAMPAIGN=x&spm=y&ref=z&fbclid=q&gclid=q&keep=&q=AI+news',
     'https://example.com/?keep=&q=AI+news'),
    ('https://www.example.com', 'https://example.com/'),
    ('https://WWW.Example.COM:8443/Article/?page=2&page=1&tag=AI',
     'https://example.com:8443/Article?page=1&page=2&tag=AI'),
    ('https://arxiv.org/abs/2611.12345v2?utm_medium=rss#abs',
     'https://arxiv.org/abs/2611.12345'),
    ('https://export.arxiv.org/abs/0704.0001v12/',
     'https://export.arxiv.org/abs/0704.0001'),
    ('https://example.com/abs/2611.12345v2',
     'https://example.com/abs/2611.12345v2'),
    ('https://arxiv.org/html/2611.12345v2', 'https://arxiv.org/html/2611.12345v2'),
    ('https://example.org/post?reference=1&ref=2&source=feed&from=share&id=007',
     'https://example.org/post?id=007&reference=1'),
])
def test_canonical_url_cleans_tracking_and_preserves_article_identity(url, expected):
    assert news.canonical_url(url) == expected
    assert news.canonical_url(expected) == expected


@pytest.mark.parametrize(('text', 'expected'), [
    ('  <p>AI &amp; 机器人</p>\n<p>新进展</p> ', 'AI & 机器人 新进展'),
    ('&lt;b&gt;人工智能&lt;/b&gt; &quot;新闻&quot;', '人工智能 "新闻"'),
    ('<a title="a > b">AI</a>\t news', 'AI news'),
    ('', ''),
])
def test_clean_text_removes_markup_and_collapses_whitespace(text, expected):
    assert news.clean_text(text) == expected


@pytest.mark.parametrize('title', [
    '《 AI：机器人_新进展！》',
    '<b>ai</b> 机器人新进展',
    ' &lt;b&gt;Ai&lt;/b&gt;：机器人新进展 ',
])
def test_title_fingerprint_handles_case_punctuation_and_chinese(title):
    assert news.title_key(title) == 'ai机器人新进展'


def article(url, title, published_at):
    return {
        'url': url,
        'title': title,
        'canonical_url': news.canonical_url(url),
        'title_key': news.title_key(title),
        'published_at': published_at,
    }


def test_dedup_merges_url_and_title_duplicates_and_keeps_newest():
    latest = article('https://example.org/post?utm_source=new', 'Latest story', '2026-11-25T04:00:00Z')
    older_url = article('https://www.example.org/post/#old', 'Old headline', '2026-11-24T04:00:00Z')
    older_title = article('https://elsewhere.org/copy', '《LATEST STORY!》', '2026-11-23T04:00:00Z')
    distinct = article('https://example.org/other', 'Another story', '2026-11-22T04:00:00Z')
    undated = article('https://example.org/unknown', 'Undated story', None)
    items = [undated, older_url, distinct, older_title, latest]
    original = deepcopy(items)

    assert news.dedup(items) == [latest, distinct, undated]
    assert items == original


def test_dedup_preserves_distinct_articles_with_empty_title_fingerprints():
    first = article('https://example.org/first', '!!!', None)
    second = article('https://example.org/second', '???', None)
    assert news.dedup([first, second]) == [first, second]
    assert news.dedup([]) == []


def test_dedup_is_stable_for_equal_dates_and_ignores_missing_dates_in_duplicates():
    first = article('https://example.org/post', 'First', '2026-11-25T04:00:00Z')
    same_time = article('https://example.org/post?utm_source=second', 'Second', '2026-11-25T04:00:00Z')
    undated = article('https://example.org/post#unknown', 'Unknown', None)
    assert news.dedup([undated, first, same_time]) == [first]
