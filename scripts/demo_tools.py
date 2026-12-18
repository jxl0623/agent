"""Run fictional tool scenarios against a disposable database, entirely offline."""

import asyncio
from contextlib import closing
from copy import deepcopy
from datetime import datetime, timedelta, timezone
import json
from pathlib import Path
import sys
from tempfile import TemporaryDirectory

if __package__ in {None, ""}:
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from src.core.outbox import OutboxService
from src.core.tooling import build_tool_loop
from src.providers.llm import ToolCall, ToolCompletion
from src.providers.web import RawWebResponse, WebFetcher
from src.storage.db import connect, migrate
from src.tools import ToolContext


NOW = datetime(2026, 12, 17, 12, 0, tzinfo=timezone.utc)


class DemoProvider:
    def __init__(self, completions):
        self.completions = iter(completions)
        self.calls = []

    async def complete(self, messages, tools):
        self.calls.append((deepcopy(messages), deepcopy(tools)))
        response = next(self.completions)
        if isinstance(response, Exception):
            raise response
        return response


class DemoJsonLLM:
    def __init__(self):
        self.prompts = []

    async def json_call(self, task, prompt, schema_model, max_tokens, grounding=None):
        self.prompts.append(prompt)
        return schema_model(
            summary="这是一篇完全虚构的离线示例文章，介绍整理阅读笔记与记录日常计划的方法。",
            key_points=["整理阅读笔记", "记录日常计划"],
        )


async def fake_resolver(host, port):
    return ("93.184.216.34",)


async def fake_fetch(url, addresses, max_bytes):
    return RawWebResponse(200, {"Content-Type": "text/html; charset=utf-8"},
                          "<title>虚构阅读笔记</title><p>整理阅读笔记，记录日常计划。</p>".encode())


async def no_send(user_id, text):
    raise AssertionError("offline demo must not send messages")


def call(name, arguments, call_id="demo-call"):
    return ToolCompletion(None, (ToolCall(call_id, name, json.dumps(arguments, ensure_ascii=False)),))


async def run_demo(db_path):
    outbox = OutboxService(db_path, no_send, clock=lambda: NOW)
    llm = DemoJsonLLM()
    fetcher = WebFetcher(host_resolver=fake_resolver, fetch_once=fake_fetch)
    context = ToolContext("fictional-owner", True, NOW, channel="offline")

    async def scenario(label, completions, *, web=fetcher):
        provider = DemoProvider(completions)
        loop = build_tool_loop(db_path, outbox=outbox, json_llm=llm, provider=provider,
                               clock=lambda: NOW, fetcher=web)
        answer = await loop.run([{"role": "user", "content": "虚构离线演示"}], context)
        print(f"\n[{label}]")
        displayed = set()
        for messages, _ in provider.calls:
            for message in messages:
                if message["role"] == "tool" and message["tool_call_id"] not in displayed:
                    displayed.add(message["tool_call_id"])
                    print("工具返回：", message["content"])
        print("最终回答：", answer)
        return provider, answer

    await scenario("owner 备忘与提醒", [
        ToolCompletion(None, (
            ToolCall("memo", "memo_create", '{"content":"虚构示例：整理书架"}'),
            ToolCall("reminder", "reminder_create", json.dumps({
                "content": "虚构示例：浇花", "due_at": (NOW + timedelta(hours=1)).isoformat(),
            }, ensure_ascii=False)),
        )), ToolCompletion("示例备忘与提醒已创建。", ()),
    ])
    await scenario("安全链接摘要", [
        call("summarize_url", {"url": "https://example.test/article"}),
        ToolCompletion("已完成虚构文章摘要。", ()),
    ])
    await scenario("私网 URL 拦截", [
        call("summarize_url", {"url": "http://127.0.0.1/private"}),
        ToolCompletion("链接被安全策略拦截，未读取。", ()),
    ])

    async def slow_resolver(host, port):
        await asyncio.sleep(0.05)
        return ("93.184.216.34",)

    await scenario("超时安全返回", [
        call("summarize_url", {"url": "https://example.test/slow"}),
        ToolCompletion("链接抓取超时，请稍后再试。", ()),
    ], web=WebFetcher(timeout=0.001, host_resolver=slow_resolver, fetch_once=fake_fetch))

    with closing(connect(db_path)) as con, con:
        for index in range(4):
            con.execute(
                "INSERT INTO news_items(source,title,summary,url,published_at) VALUES (?,?,?,?,?)",
                ("虚构新闻源", f"离线示例新闻 {index + 1}", "这不是实际新闻。",
                 f"https://example.test/news/{index + 1}", NOW.isoformat()),
            )
    await scenario("本地新闻筛选", [call("get_news", {}), ToolCompletion("找到了四条虚构新闻。", ())])
    provider, answer = await scenario("循环上限", [
        call("search_memory", {"query": "示例"}, f"limit-{index}") for index in range(5)
    ])
    assert len(provider.calls) == 5
    assert answer == "工具调用次数太多，我先停一下。"
    with closing(connect(db_path)) as con:
        rows = con.execute("SELECT id,tool,status,error FROM tool_calls ORDER BY id").fetchall()
        print("\n工具调用与 tool_calls 审计：")
        for row in rows:
            print(dict(row))
        print("daily_events 工具动作：")
        for row in con.execute("SELECT type,content,source_type,source_id FROM daily_events WHERE type='tool'"):
            print(dict(row))
        assert [row["status"] for row in rows[-5:]] == ["success"] * 4 + ["limit"]
        assert con.execute("SELECT count(*) FROM daily_events WHERE type='tool'").fetchone()[0] == 4


def main():
    with TemporaryDirectory(prefix="offline-tools-") as temp_dir:
        path = Path(temp_dir) / "demo.db"
        with closing(connect(path)) as con:
            migrate(con)
        asyncio.run(run_demo(path))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
