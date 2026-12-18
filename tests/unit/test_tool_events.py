from contextlib import closing
from dataclasses import replace
from datetime import datetime, timezone

import pytest
from pydantic import BaseModel

from src.core import tool_events
from src.core.tool_events import ToolEventRecorder
from src.storage.db import connect, migrate
from src.tools import ToolContext
from src.tools.memo_create import MemoCreateArgs
from src.tools.reminder_create import ReminderCreateArgs


class EmptyArgs(BaseModel):
    pass


NOW = datetime(2026, 12, 17, 16, 30, tzinfo=timezone.utc)
CONTEXT = ToolContext("fictional-owner", True, NOW)
EMPTY_NEWS = "没有找到符合条件的新闻，可以稍后再试或使用 /news 触发抓取。"


@pytest.fixture
def db_path(tmp_path):
    path = tmp_path / "events.db"
    with closing(connect(path)) as con:
        migrate(con)
    return path


def rows(path):
    with closing(connect(path)) as con:
        return con.execute("SELECT * FROM daily_events ORDER BY id").fetchall()


@pytest.mark.parametrize("name,args,result,content", [
    ("memo_create", MemoCreateArgs(content="整理书架"), "备忘已记录，id=1。", "记录备忘：整理书架"),
    ("reminder_create", ReminderCreateArgs(content="浇花", due_at=NOW), "提醒已创建，id=1。",
     "设置提醒：浇花（2026-12-18 00:30）"),
    ("summarize_url", EmptyArgs(), "标题：虚构文章\n摘要：虚构内容", "总结链接：标题：虚构文章\n摘要：虚构内容"),
    ("get_news", EmptyArgs(), "news:1 虚构新闻", "查询新闻：news:1 虚构新闻"),
])
def test_success_event_and_audit_dedup(db_path, name, args, result, content):
    recorder = ToolEventRecorder(db_path)
    event_id = recorder.record(42, name, args, result, CONTEXT)
    assert recorder.record(42, name, args, result, CONTEXT) == event_id
    row, = rows(db_path)
    assert row["id"] == event_id
    assert row["type"] == "tool"
    assert row["source_type"] == "tool_call"
    assert row["source_id"] == 42
    assert row["dedupe_key"] == "tool_call:42"
    assert row["importance"] == 0.5
    assert datetime.fromisoformat(row["ts"]) == NOW
    assert row["date"] == "2026-12-18"
    assert row["content"] == content


@pytest.mark.parametrize("name,result", [
    ("search_memory", "记忆"), ("search_knowledge", "知识"),
    ("memo_create", "备忘预览：将创建一条备忘。"),
    ("reminder_create", "提醒未创建：内容或时间无效。"),
    ("summarize_url", "无法总结这个链接（blocked_url）。"),
    ("get_news", EMPTY_NEWS), ("get_news", ""), ("summarize_url", "  "),
    ("unknown", "成功"),
])
def test_skipped_events_never_write(db_path, name, result):
    assert ToolEventRecorder(db_path).record(1, name, EmptyArgs(), result, CONTEXT) is None
    assert rows(db_path) == []
    with closing(connect(db_path)) as con:
        assert con.execute("SELECT count(*) FROM users").fetchone()[0] == 0


@pytest.mark.parametrize("name", ["memo_create", "reminder_create", "summarize_url", "get_news"])
def test_dry_run_never_writes(db_path, name):
    assert ToolEventRecorder(db_path).record(
        1, name, EmptyArgs(), "备忘已记录", replace(CONTEXT, dry_run=True),
    ) is None
    assert rows(db_path) == []


def test_total_content_length_is_500(db_path):
    ToolEventRecorder(db_path).record(1, "get_news", EmptyArgs(), "例" * 600, CONTEXT)
    content = rows(db_path)[0]["content"]
    assert len(content) == 500
    assert content.startswith("查询新闻：") and content.endswith("…[已截断]")


def test_aware_non_utc_converted_and_naive_rejected(db_path):
    from src.core.metrics import SHANGHAI
    recorder = ToolEventRecorder(db_path)
    assert recorder.record(1, "get_news", EmptyArgs(), "示例", replace(CONTEXT, now=NOW.astimezone(SHANGHAI)))
    assert recorder.record(2, "get_news", EmptyArgs(), "示例", replace(CONTEXT, now=NOW.replace(tzinfo=None))) is None
    assert len(rows(db_path)) == 1
    assert datetime.fromisoformat(rows(db_path)[0]["ts"]) == NOW


def test_write_failure_isolated_and_log_redacted(db_path, monkeypatch):
    logged = []
    secret = "fictional-secret-in-url-and-content"

    def fail(_path):
        raise RuntimeError(secret)

    monkeypatch.setattr(tool_events, "connect", fail)
    monkeypatch.setattr(tool_events.logger, "warning", lambda template, *args: logged.append(template.format(*args)))
    assert ToolEventRecorder(db_path).record(1, "get_news", EmptyArgs(), secret, CONTEXT) is None
    assert logged == ["[工具事件失败] error_type=RuntimeError"]
    assert rows(db_path) == []
