import asyncio
from contextlib import closing
from datetime import datetime, timezone
from pathlib import Path

import pytest
from pydantic import ConfigDict, ValidationError

from src.core.memory import MemoryStore
from src.core.retrieval import SearchService
from src.storage.db import connect, migrate
from src.tools import ToolContext, ToolError, ToolRegistry
from src.tools.search_knowledge import SearchKnowledgeArgs, build_spec as build_knowledge_spec
from src.tools.search_memory import SearchMemoryArgs, build_spec as build_memory_spec

NOW = datetime(2026, 12, 13, 4, 5, tzinfo=timezone.utc)


def make_db(tmp_path: Path) -> Path:
    path = tmp_path / "tool-search.db"
    with closing(connect(path)) as con:
        migrate(con)
        with con:
            MemoryStore(con).add_message(
                "owner", "user", "remember the durable context", NOW,
                channel_message_id="tool-search-message",
            )
            user_id = con.execute("SELECT id FROM users WHERE qq='owner'").fetchone()[0]
            con.execute(
                "INSERT INTO knowledge_notes(user_id,topic,raw,summary,created_at,source_type,source_id) "
                "VALUES (?,?,?,?,?,?,?)",
                (user_id, "agents", "private raw snapshot", "durable knowledge notes", NOW.isoformat(), "news", 9),
            )
    return path


def counts(path):
    with closing(connect(path)) as con:
        tables = [row[0] for row in con.execute(
            "SELECT name FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%'"
        )]
        return {table: con.execute(f"SELECT count(*) FROM {table}").fetchone()[0] for table in tables}


def build_registry(path):
    registry = ToolRegistry()
    service = SearchService(path)
    registry.register(build_memory_spec(service))
    registry.register(build_knowledge_spec(service))
    return registry


def call(registry, name, arguments, *, owner=True, dry_run=False):
    spec = registry.resolve(name, is_owner=owner)
    parsed = registry.parse_arguments(name, arguments, is_owner=owner)
    context = ToolContext("owner", owner, NOW, dry_run=dry_run)
    return asyncio.run(spec.handler(context, parsed))


def test_search_tools_register_with_strict_schemas_and_owner_gate(tmp_path):
    registry = build_registry(make_db(tmp_path))
    schemas = registry.schemas_for_model(is_owner=True)

    assert [item["function"]["name"] for item in schemas] == ["search_memory", "search_knowledge"]
    for item in schemas:
        params = item["function"]["parameters"]
        assert params["type"] == "object"
        assert params["additionalProperties"] is False
        assert registry.get(item["function"]["name"]).owner_only is True
    assert SearchMemoryArgs.model_config == ConfigDict(extra="forbid", strict=True)
    assert SearchKnowledgeArgs.model_config == ConfigDict(extra="forbid", strict=True)
    assert registry.schemas_for_model(is_owner=False) == []
    for name in ("search_memory", "search_knowledge"):
        with pytest.raises(ToolError) as error:
            registry.resolve(name, is_owner=False)
        assert error.value.code == "permission_denied"


def test_memory_tool_formats_source_role_time_and_content(tmp_path):
    registry = build_registry(make_db(tmp_path))

    result = call(registry, "search_memory", '{"query":"durable context"}')

    assert "message:1" in result.content
    assert "role=user" in result.content
    assert "time=2026-12-13T12:05:00+08:00" in result.content
    assert "remember the durable context" in result.content


def test_knowledge_tool_formats_topic_source_and_shanghai_time_without_raw(tmp_path):
    registry = build_registry(make_db(tmp_path))

    result = call(registry, "search_knowledge", {"query": "durable knowledge"})

    assert "knowledge:1" in result.content
    assert "topic=agents" in result.content
    assert "source_type=news" in result.content
    assert "source_id=9" in result.content
    assert "time=2026-12-13T12:05:00+08:00" in result.content
    assert "durable knowledge notes" in result.content
    assert "private raw snapshot" not in result.content


def test_tools_return_safe_empty_result_text(tmp_path):
    registry = build_registry(make_db(tmp_path))

    memory = call(registry, "search_memory", {"query": "no matching memory"})
    knowledge = call(registry, "search_knowledge", {"query": "no matching note"})

    assert memory.content == "没有找到相关记忆。"
    assert knowledge.content == "没有找到相关知识笔记。"


def test_tool_arguments_validate_query_and_limit():
    for model in (SearchMemoryArgs, SearchKnowledgeArgs):
        assert model.model_validate({"query": " topic "}, strict=True).query == "topic"
        assert model.model_validate({"query": "topic"}, strict=True).limit == 5
        for arguments in (
            {"query": ""},
            {"query": "   "},
            {"query": "x" * 201},
            {"query": 123},
            {"query": "topic", "limit": 0},
            {"query": "topic", "limit": 11},
            {"query": "topic", "limit": "5"},
            {"query": "topic", "extra": "field"},
        ):
            with pytest.raises(ValidationError):
                model.model_validate(arguments, strict=True)


def test_dry_run_searches_without_changing_database(tmp_path):
    path = make_db(tmp_path)
    registry = build_registry(path)
    before = counts(path)

    memory = call(registry, "search_memory", {"query": "durable context"}, dry_run=True)
    knowledge = call(registry, "search_knowledge", {"query": "durable knowledge"}, dry_run=True)

    assert "message:1" in memory.content
    assert "knowledge:1" in knowledge.content
    assert counts(path) == before


def test_tool_sources_do_not_import_llm_network_or_bot():
    for name in ("search_memory.py", "search_knowledge.py"):
        source = (Path(__file__).parents[2] / "src" / "tools" / name).read_text(encoding="utf-8")
        assert "src.llm" not in source
        assert "httpx" not in source
        assert "requests" not in source
        assert "bot_main" not in source
