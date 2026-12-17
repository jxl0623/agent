import asyncio
from contextlib import closing
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest
from pydantic import ValidationError

from src.core.news_query import NewsQueryService
from src.storage.db import connect, migrate
from src.tools import ToolContext, ToolError, ToolRegistry
from src.tools.get_news import GetNewsArgs, build_spec

NOW = datetime(2026, 12, 17, 12, tzinfo=timezone.utc)
EMPTY_RESULT = "没有找到符合条件的新闻，可以稍后再试或使用 /news 触发抓取。"


def make_db(tmp_path: Path) -> Path:
    path = tmp_path / "tool-news.db"
    with closing(connect(path)) as con:
        migrate(con)
    return path


def add_news(path: Path, **values) -> int:
    defaults = {
        "source": "News Source",
        "title": "Stored news title",
        "summary": "Stored news summary",
        "url": "https://example.com/news?query=kept",
        "published_at": (NOW - timedelta(hours=1)).isoformat(),
        "score": 4.5,
        "canonical_url": "CANONICAL_SECRET",
        "title_key": "TITLE_KEY_SECRET",
        "raw_id": "RAW_ID_SECRET",
    }
    defaults.update(values)
    with closing(connect(path)) as con, con:
        cursor = con.execute(
            "INSERT INTO news_items(source,title,summary,url,published_at,score,"
            "canonical_url,title_key,raw_id) VALUES (?,?,?,?,?,?,?,?,?)",
            tuple(defaults[key] for key in (
                "source", "title", "summary", "url", "published_at", "score",
                "canonical_url", "title_key", "raw_id",
            )),
        )
        return int(cursor.lastrowid)


def database_snapshot(path: Path):
    with closing(connect(path)) as con:
        tables = [row[0] for row in con.execute(
            "SELECT name FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%' "
            "ORDER BY name"
        )]
        return {
            table: sorted((tuple(row) for row in con.execute(
                f'SELECT * FROM "{table}"'
            )), key=repr)
            for table in tables
        }


def registry_for(path: Path) -> ToolRegistry:
    registry = ToolRegistry()
    registry.register(build_spec(NewsQueryService(path)))
    return registry


def call(registry: ToolRegistry, arguments, *, dry_run=False):
    spec = registry.resolve("get_news", is_owner=True)
    parsed = registry.parse_arguments("get_news", arguments, is_owner=True)
    context = ToolContext("owner", True, NOW, dry_run=dry_run)
    return asyncio.run(spec.handler(context, parsed))


def test_tool_registers_with_strict_schema_and_owner_gate(tmp_path):
    registry = registry_for(make_db(tmp_path))
    schema = registry.schemas_for_model(is_owner=True)[0]

    assert schema["function"]["name"] == "get_news"
    assert schema["function"]["description"] == "按主题或时间筛选已收录的新闻"
    assert schema["function"]["parameters"]["type"] == "object"
    assert schema["function"]["parameters"]["additionalProperties"] is False
    assert registry.get("get_news").owner_only is True
    assert registry.get("get_news").enabled is True
    assert registry.schemas_for_model(is_owner=False) == []
    with pytest.raises(ToolError) as error:
        registry.resolve("get_news", is_owner=False)
    assert error.value.code == "permission_denied"


def test_arguments_accept_defaults_and_strip_topic():
    defaults = GetNewsArgs.model_validate({}, strict=True)
    explicit_none = GetNewsArgs.model_validate({"topic": None}, strict=True)
    normalized = GetNewsArgs.model_validate({"topic": "  AI news  "}, strict=True)

    assert defaults == GetNewsArgs(topic=None, hours=72, limit=4)
    assert explicit_none.topic is None
    assert normalized.topic == "AI news"


@pytest.mark.parametrize("arguments", [
    {"topic": ""},
    {"topic": "   "},
    {"topic": "x" * 101},
    {"topic": 3},
    {"hours": 0},
    {"hours": 169},
    {"hours": "72"},
    {"hours": True},
    {"limit": 2},
    {"limit": 5},
    {"limit": "4"},
    {"limit": True},
    {"extra": "forbidden"},
])
def test_arguments_reject_invalid_values(arguments):
    with pytest.raises(ValidationError):
        GetNewsArgs.model_validate(arguments, strict=True)


def test_output_contains_only_allowed_news_fields_with_shanghai_time(tmp_path):
    path = make_db(tmp_path)
    news_id = add_news(path)
    result = call(registry_for(path), {})

    assert f"1. news:{news_id} | 来源：News Source" in result.content
    assert "时间：2026-12-17T19:00:00+08:00" in result.content
    assert "标题：Stored news title" in result.content
    assert "摘要：Stored news summary" in result.content
    assert "链接：https://example.com/news?query=kept" in result.content
    for secret in ("CANONICAL_SECRET", "TITLE_KEY_SECRET", "RAW_ID_SECRET", "4.5"):
        assert secret not in result.content


def test_output_uses_unknown_source_no_summary_and_truncates_title_and_summary(tmp_path):
    path = make_db(tmp_path)
    long_title = "题" * 250
    long_summary = "摘" * 250
    add_news(
        path,
        source=None,
        title=long_title,
        summary=long_summary,
        canonical_url=None,
        title_key=None,
        raw_id=None,
    )
    result = call(registry_for(path), {})
    lines = result.content.splitlines()

    assert "来源：未知来源" in lines[0]
    title_line = next(line for line in lines if line.startswith("标题："))
    summary_line = next(line for line in lines if line.startswith("摘要："))
    assert len(title_line.removeprefix("标题：")) == 200
    assert len(summary_line.removeprefix("摘要：")) == 200
    assert title_line.endswith("…[已截断]")
    assert summary_line.endswith("…[已截断]")

    path_without_summary = make_db(tmp_path / "second")
    add_news(path_without_summary, summary="   ", canonical_url=None)
    no_summary = call(registry_for(path_without_summary), {})
    assert "摘要：无摘要" in no_summary.content


def test_empty_result_uses_fixed_text(tmp_path):
    result = call(registry_for(make_db(tmp_path)), {"topic": "missing"})

    assert result.content == EMPTY_RESULT


def test_limit_controls_output_count(tmp_path):
    path = make_db(tmp_path)
    for index in range(5):
        add_news(
            path,
            title=f"news {index}",
            published_at=(NOW - timedelta(minutes=index)).isoformat(),
            canonical_url=None,
        )
    registry = registry_for(path)

    assert call(registry, {"limit": 3}).content.count(". news:") == 3
    assert call(registry, {"limit": 4}).content.count(". news:") == 4


def test_dry_run_matches_normal_result_and_writes_nothing(tmp_path):
    path = make_db(tmp_path)
    add_news(path)
    registry = registry_for(path)
    before = database_snapshot(path)

    normal = call(registry, {"topic": "stored"})
    dry_run = call(registry, {"topic": "stored"}, dry_run=True)

    assert dry_run == normal
    assert database_snapshot(path) == before


def test_tool_source_has_no_database_network_provider_llm_config_or_bot_access():
    source = (Path(__file__).parents[2] / "src" / "tools" / "get_news.py").read_text(
        encoding="utf-8",
    ).lower()
    for forbidden in (
        "sqlite3", "aiohttp", "httpx", "requests", "src.providers", "src.llm",
        "src.config", "bot_main", "select ", "insert ", "update ", "delete ",
    ):
        assert forbidden not in source


def test_argument_limits_and_json_defaults_through_registry(tmp_path):
    registry = registry_for(make_db(tmp_path))
    defaults = registry.parse_arguments("get_news", "{}", is_owner=True)
    args = GetNewsArgs.model_validate({
        "topic": " " + "题" * 100 + " ", "hours": 168, "limit": 3,
    }, strict=True)

    assert defaults.topic is None
    assert defaults.hours == 72
    assert defaults.limit == 4
    assert len(args.topic) == 100
    for arguments in (None, "[]", '{"hours":"72"}', '{"limit":true}'):
        with pytest.raises(ToolError) as error:
            registry.parse_arguments("get_news", arguments, is_owner=True)
        assert error.value.code == "invalid_arguments"


def test_exact_length_text_and_long_url_are_returned_without_truncating_url(tmp_path):
    path = make_db(tmp_path)
    title = "题" * 200
    summary = "摘" * 200
    url = "https://example.com/" + "path" * 70 + "?a=1&b=2#part"
    add_news(path, title=title, summary=summary, url=url)

    result = call(registry_for(path), {})

    assert "标题：" + title + "\n" in result.content
    assert "摘要：" + summary + "\n" in result.content
    assert "…[已截断]" not in result.content
    assert result.content.endswith("链接：" + url)


def test_handler_uses_context_clock_and_topic_hours_filter(tmp_path):
    path = make_db(tmp_path)
    recent_id = add_news(path, title="Agent recent", canonical_url=None)
    add_news(path, title="Other recent", canonical_url=None)
    add_news(
        path, title="Agent old", published_at=(NOW - timedelta(hours=5)).isoformat(),
        canonical_url=None,
    )
    registry = registry_for(path)
    result = call(registry, {"topic": "agent", "hours": 2})

    assert f"news:{recent_id}" in result.content
    assert result.content.count(". news:") == 1
    spec = registry.resolve("get_news", is_owner=True)
    future_context = ToolContext("owner", True, NOW + timedelta(hours=10))
    expired = asyncio.run(spec.handler(future_context, GetNewsArgs(hours=2)))
    assert expired.content == EMPTY_RESULT
