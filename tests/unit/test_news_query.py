from contextlib import closing
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest

from src.core.news_query import NewsHit, NewsQueryService
from src.storage.db import connect, migrate

NOW = datetime(2026, 12, 17, 12, tzinfo=timezone.utc)


def make_db(tmp_path: Path) -> Path:
    path = tmp_path / "news-query.db"
    with closing(connect(path)) as con:
        migrate(con)
    return path


def add_news(
    path: Path,
    *,
    source="Source",
    title="Title",
    summary="Summary",
    url="https://example.com/news",
    published_at=NOW,
    score=1.0,
    canonical_url=None,
    title_key=None,
    raw_id=None,
) -> int:
    timestamp = published_at.isoformat() if isinstance(published_at, datetime) else published_at
    with closing(connect(path)) as con, con:
        cursor = con.execute(
            "INSERT INTO news_items(source,title,summary,url,published_at,score,"
            "canonical_url,title_key,raw_id) VALUES (?,?,?,?,?,?,?,?,?)",
            (source, title, summary, url, timestamp, score, canonical_url, title_key, raw_id),
        )
        return int(cursor.lastrowid)


def news_rows(path: Path):
    with closing(connect(path)) as con:
        return [tuple(row) for row in con.execute("SELECT * FROM news_items ORDER BY id")]


def test_service_validates_topic_hours_limit_and_clock(tmp_path):
    service = NewsQueryService(make_db(tmp_path))

    for topic in ("", "   ", "x" * 101, 123, True):
        with pytest.raises(ValueError):
            service.get_news(topic, 72, 4, NOW)
    for hours in (0, 169, "72", True, 1.5):
        with pytest.raises(ValueError):
            service.get_news(None, hours, 4, NOW)
    for limit in (2, 5, "4", True, 3.5):
        with pytest.raises(ValueError):
            service.get_news(None, 72, limit, NOW)
    for clock in (None, "2026-12-17T12:00:00Z"):
        with pytest.raises(ValueError):
            service.get_news(None, 72, 4, clock)


def test_service_strips_topic_and_treats_naive_now_as_utc(tmp_path):
    path = make_db(tmp_path)
    news_id = add_news(path, title="Open source project", published_at=NOW - timedelta(hours=1))
    service = NewsQueryService(path)

    hits = service.get_news("  open source  ", 2, 4, NOW.replace(tzinfo=None))

    assert [hit.news_id for hit in hits] == [news_id]
    assert hits[0].published_at.tzinfo == timezone.utc


def test_topic_matches_title_or_summary_case_insensitively_and_requires_all_words(tmp_path):
    path = make_db(tmp_path)
    both_title = add_news(path, title="OPEN Source release", summary=None)
    split_fields = add_news(path, title="Open project", summary="SOURCE implementation details")
    add_news(path, title="Open project only", summary="unrelated")
    add_news(path, title="Source project only", summary="unrelated")
    service = NewsQueryService(path)

    hits = service.get_news("open source", 72, 4, NOW)

    assert {hit.news_id for hit in hits} == {both_title, split_fields}


def test_topic_splits_fullwidth_whitespace_and_each_word_must_match(tmp_path):
    path = make_db(tmp_path)
    matching = add_news(path, title="开源模型发布", summary="社区版本")
    add_news(path, title="开放模型发布", summary="没有另一个关键词")

    hits = NewsQueryService(path).get_news("开\u3000源", 72, 4, NOW)

    assert [hit.news_id for hit in hits] == [matching]


@pytest.mark.parametrize("topic,matching_title,decoy_title", [
    ("%", "增长 100%", "普通标题"),
    ("_", "名称含_下划线", "名称含X下划线"),
    ("\\", "路径含\\反斜线", "普通路径"),
])
def test_like_wildcards_and_escape_character_match_literally(
    tmp_path, topic, matching_title, decoy_title,
):
    path = make_db(tmp_path)
    matching = add_news(path, title=matching_title)
    add_news(path, title=decoy_title)

    hits = NewsQueryService(path).get_news(topic, 72, 4, NOW)

    assert [hit.news_id for hit in hits] == [matching]


def test_time_window_is_closed_and_excludes_old_future_missing_or_invalid_dates(tmp_path):
    path = make_db(tmp_path)
    at_start = add_news(path, title="at start", published_at=NOW - timedelta(hours=72))
    at_end = add_news(path, title="at end", published_at=NOW)
    add_news(path, title="too old", published_at=NOW - timedelta(hours=72, microseconds=1))
    add_news(path, title="future", published_at=NOW + timedelta(microseconds=1))
    add_news(path, title="missing", published_at=None)
    add_news(path, title="invalid", published_at="not-a-date")

    hits = NewsQueryService(path).get_news(None, 72, 4, NOW)

    assert [hit.news_id for hit in hits] == [at_end, at_start]


def test_sorting_is_published_at_then_score_null_lowest_then_id(tmp_path):
    path = make_db(tmp_path)
    older = add_news(path, title="older", published_at=NOW - timedelta(hours=2), score=99)
    newer = add_news(path, title="newer", published_at=NOW - timedelta(hours=1), score=None)
    low_score = add_news(path, title="low score", published_at=NOW - timedelta(hours=1), score=1)
    high_score_old_id = add_news(path, title="high score old id", published_at=NOW - timedelta(hours=1), score=5)
    high_score_new_id = add_news(path, title="high score new id", published_at=NOW - timedelta(hours=1), score=5)
    service = NewsQueryService(path)

    four = service.get_news(None, 72, 4, NOW)
    three = service.get_news(None, 72, 3, NOW)

    assert [hit.news_id for hit in four] == [high_score_new_id, high_score_old_id, low_score, newer]
    assert [hit.news_id for hit in three] == [high_score_new_id, high_score_old_id, low_score]
    assert older not in [hit.news_id for hit in four]


def test_invalid_titles_and_non_http_links_are_skipped(tmp_path):
    path = make_db(tmp_path)
    valid = add_news(path, title="Valid", url="HTTP://example.com/article")
    add_news(path, title="   ", url="https://example.com/blank")
    for scheme in ("ftp", "javascript", "file"):
        add_news(path, title=f"bad {scheme}", url=f"{scheme}://example.com/item")
    add_news(path, title="relative", url="/relative")
    add_news(path, title="empty url", url="")

    hits = NewsQueryService(path).get_news(None, 72, 4, NOW)

    assert [hit.news_id for hit in hits] == [valid]
    assert hits[0].url == "HTTP://example.com/article"


def test_hits_expose_only_requested_fields_with_utc_time(tmp_path):
    path = make_db(tmp_path)
    news_id = add_news(
        path,
        source="  Example Source  ",
        title="  Example Title  ",
        summary="  Example Summary  ",
        url="https://example.com/item?x=1",
        published_at="2026-12-17T18:30:00+08:00",
        score=2.5,
    )

    hits = NewsQueryService(path).get_news(None, 3, 4, NOW)

    assert hits == [NewsHit(
        news_id=news_id,
        source="Example Source",
        title="Example Title",
        summary="Example Summary",
        url="https://example.com/item?x=1",
        published_at=datetime(2026, 12, 17, 10, 30, tzinfo=timezone.utc),
        score=2.5,
    )]


def test_query_is_read_only(tmp_path):
    path = make_db(tmp_path)
    add_news(path, title="Read only", published_at=NOW - timedelta(hours=1))
    before = news_rows(path)

    NewsQueryService(path).get_news("read", 72, 4, NOW)

    assert news_rows(path) == before


def test_topic_none_returns_news_without_theme_filter_and_empty_match_returns_empty(tmp_path):
    path = make_db(tmp_path)
    first = add_news(path, title="Alpha", summary=None)
    second = add_news(path, title="Beta", summary="Unrelated summary")
    service = NewsQueryService(path)

    assert {hit.news_id for hit in service.get_news(None, 72, 4, NOW)} == {first, second}
    assert service.get_news("not in any fixture", 72, 4, NOW) == []


def test_summary_only_match_and_quoted_query_are_parameterized(tmp_path):
    path = make_db(tmp_path)
    summary_hit = add_news(path, title="Unrelated title", summary="Agent's news")
    add_news(path, title="Ordinary news", summary=None)
    service = NewsQueryService(path)

    assert [hit.news_id for hit in service.get_news("agent's", 72, 4, NOW)] == [summary_hit]
    assert service.get_news("%' OR 1=1 --", 72, 4, NOW) == []


def test_time_normalization_handles_offsets_z_and_naive_dates(tmp_path):
    path = make_db(tmp_path)
    newest = add_news(path, title="newest", published_at="2026-12-17T11:30:00Z")
    offset = add_news(path, title="offset", published_at="2026-12-17T19:00:00+08:00")
    naive = add_news(path, title="naive", published_at="2026-12-17T10:30:00")
    add_news(path, title="future offset", published_at="2026-12-17T21:00:00+08:00")
    clock = datetime(2026, 12, 17, 20, tzinfo=timezone(timedelta(hours=8)))

    hits = NewsQueryService(path).get_news(None, 2, 4, clock)

    assert [hit.news_id for hit in hits] == [newest, offset, naive]
    assert all(hit.published_at.tzinfo == timezone.utc for hit in hits)


def test_null_score_is_lower_than_negative_score_at_same_time(tmp_path):
    path = make_db(tmp_path)
    positive = add_news(path, score=2)
    negative = add_news(path, score=-2)
    unknown = add_news(path, score=None)

    hits = NewsQueryService(path).get_news(None, 1, 4, NOW)

    assert [hit.news_id for hit in hits] == [positive, negative, unknown]


def test_missing_fields_and_unparseable_dates_are_skipped_before_limit(tmp_path):
    path = make_db(tmp_path)
    valid = add_news(path)
    for value in (None, "", " \t "):
        add_news(path, title=value)
        add_news(path, url=value)
        add_news(path, published_at=value)
    for value in ("invalid-date", "2026-02-30T00:00:00Z", "0001-01-01T00:00:00+14:00"):
        add_news(path, published_at=value)

    hits = NewsQueryService(path).get_news(None, 168, 4, NOW)

    assert [hit.news_id for hit in hits] == [valid]


def test_valid_parameter_boundaries_and_trimmed_topic_length(tmp_path):
    path = make_db(tmp_path)
    topic = "题" * 100
    news_id = add_news(path, title=topic)
    service = NewsQueryService(path)

    assert [hit.news_id for hit in service.get_news(" " + topic + " ", 1, 3, NOW)] == [news_id]
    assert [hit.news_id for hit in service.get_news(None, 168, 4, NOW)] == [news_id]


def test_connection_executes_only_select_and_no_write_transaction(tmp_path, monkeypatch):
    from src.core import news_query

    path = make_db(tmp_path)
    add_news(path, title="Read only news")
    statements = []

    def readonly_connect(db_path):
        con = connect(db_path)
        assert not con.in_transaction
        con.execute("PRAGMA query_only=ON")
        con.set_trace_callback(statements.append)
        return con

    monkeypatch.setattr(news_query, "connect", readonly_connect)
    hits = NewsQueryService(path).get_news("read", 72, 4, NOW)

    assert len(hits) == 1
    assert len(statements) == 1
    assert statements[0].startswith("SELECT id, source, title, summary, url, published_at, score ")
