import asyncio
from contextlib import closing
from datetime import timedelta
import socket

import pytest

from scripts import demo_tools
from scripts.demo_tools import DemoJsonLLM, DemoProvider, NOW, call, fake_fetch, fake_resolver, no_send
from src.core.memory import MemoryStore
from src.core.outbox import OutboxService
from src.core.tooling import build_tool_loop, build_tool_registry
from src.providers.llm import ToolCompletion
from src.providers.web import WebFetcher
from src.storage.db import connect, migrate
from src.tools import ToolContext, ToolError


@pytest.fixture
def db_path(tmp_path):
    path = tmp_path / "tooling.db"
    with closing(connect(path)) as con:
        migrate(con)
    return path


def dependencies(path):
    return dict(outbox=OutboxService(path, no_send), json_llm=DemoJsonLLM(),
                fetcher=WebFetcher(host_resolver=fake_resolver, fetch_once=fake_fetch))


def test_registry_fixed_order_owner_and_strict_schema(db_path):
    registry = build_tool_registry(db_path, **dependencies(db_path))
    names = [s["function"]["name"] for s in registry.schemas_for_model(is_owner=True)]
    assert names == ["memo_create", "reminder_create", "search_memory", "search_knowledge", "summarize_url", "get_news", "read_diary"]
    assert registry.schemas_for_model(is_owner=False) == []
    for name in names:
        spec = registry.get(name)
        assert spec.owner_only and spec.enabled
        assert spec.parameters.model_config["strict"] is True
        assert spec.parameters.model_json_schema()["type"] == "object"
        assert spec.parameters.model_json_schema()["additionalProperties"] is False
        with pytest.raises(ToolError) as error:
            registry.resolve(name, is_owner=False)
        assert error.value.code == "permission_denied"


@pytest.mark.parametrize("name,args", [
    ("memo_create", {"content": "虚构备忘"}),
    ("get_news", {}), ("search_memory", {"query": "离线检索"}),
])
def test_factory_runs_real_tools_and_audits_same_db(db_path, name, args):
    with closing(connect(db_path)) as con:
        MemoryStore(con).add_turn("fictional-owner", "离线检索测试", "虚构回答", NOW - timedelta(minutes=1), channel_message_id="seed")
        with con:
            con.execute("INSERT INTO news_items(title,url,published_at) VALUES (?,?,?)",
                        ("虚构新闻", "https://example.test/news", NOW.isoformat()))
    provider = DemoProvider([call(name, args), ToolCompletion("最终回答", ())])
    loop = build_tool_loop(db_path, provider=provider, clock=lambda: NOW, **dependencies(db_path))
    assert loop.max_rounds == 5
    assert loop.audit.db_path == db_path
    assert loop.event_recorder.__self__.db_path == db_path
    assert asyncio.run(loop.run([], ToolContext("fictional-owner", True, NOW))) == "最终回答"
    result = provider.calls[1][0][-1]["content"]
    assert {"memo_create": "备忘已记录", "get_news": "news:", "search_memory": "message:"}[name] in result
    with closing(connect(db_path)) as con:
        row, = con.execute("SELECT tool,status,message_id FROM tool_calls").fetchall()
        assert tuple(row) == (name, "success", None)
        assert con.execute("SELECT count(*) FROM daily_events WHERE type='tool'").fetchone()[0] == (name != "search_memory")


def test_demo_offline_uses_only_temporary_database(monkeypatch, capsys):
    paths = []
    original_connect = connect

    def checked_connect(path=None):
        assert path is not None
        assert "data" not in path.parts
        assert path.name == "demo.db"
        paths.append(path)
        return original_connect(path)

    def no_network(*args, **kwargs):
        raise AssertionError("network forbidden")

    for module_name in ["scripts.demo_tools", "src.core.memos", "src.core.reminders", "src.core.outbox",
                        "src.core.tool_audit", "src.core.tool_events", "src.core.retrieval", "src.core.news_query"]:
        monkeypatch.setattr(f"{module_name}.connect", checked_connect)
    monkeypatch.setattr(socket, "getaddrinfo", no_network)
    monkeypatch.setattr("aiohttp.ClientSession._request", no_network)
    assert demo_tools.main() == 0
    assert paths and all(not p.exists() for p in paths)
    output = capsys.readouterr().out
    for expected in ["备忘已记录", "提醒已创建", "daily_events", "tool_calls", "无法总结这个链接", "timeout", "news:",
                     "工具调用次数太多，我先停一下。"]:
        assert expected in output
