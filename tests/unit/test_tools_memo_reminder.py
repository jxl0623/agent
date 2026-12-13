import asyncio
from datetime import datetime, timezone
from pathlib import Path

import pytest
from pydantic import ConfigDict

from src.core.memos import MemoStore
from src.core.outbox import OutboxService
from src.core.reminders import ReminderService, ReminderStore
from src.storage.db import connect, migrate
from src.tools import ToolContext, ToolError, ToolRegistry
from src.tools.memo_create import MemoCreateArgs, build_spec as build_memo_spec
from src.tools.reminder_create import ReminderCreateArgs, build_spec as build_reminder_spec


NOW = datetime(2026, 12, 5, 2, 0, tzinfo=timezone.utc)


def make_db(tmp_path):
    path = tmp_path / "tool-memo-reminder.db"
    with connect(path) as con:
        migrate(con)
    return path


def counts(path):
    with connect(path) as con:
        return {
            table: con.execute(f"SELECT count(*) FROM {table}").fetchone()[0]
            for table in ("users", "memos", "reminders", "messages", "tool_calls", "daily_events", "outbox")
        }


def build_registry(path):
    async def send_text(user_id, text):
        raise AssertionError("unexpected send")

    registry = ToolRegistry()
    registry.register(build_memo_spec(MemoStore(path)))
    reminder_service = ReminderService(
        ReminderStore(path), OutboxService(path, send_text, clock=lambda: NOW)
    )
    registry.register(build_reminder_spec(reminder_service))
    return registry


def call(registry, name, arguments, *, dry_run=False, owner=True):
    spec = registry.resolve(name, is_owner=owner)
    parsed = registry.parse_arguments(name, arguments, is_owner=owner)
    context = ToolContext("owner", owner, NOW, dry_run=dry_run)
    return asyncio.run(spec.handler(context, parsed))


def test_specs_register_with_strict_closed_object_schemas_and_owner_gate(tmp_path):
    registry = build_registry(make_db(tmp_path))
    schemas = registry.schemas_for_model(is_owner=True)

    assert [schema["function"]["name"] for schema in schemas] == ["memo_create", "reminder_create"]
    for schema in schemas:
        parameters = schema["function"]["parameters"]
        assert parameters["type"] == "object"
        assert parameters["additionalProperties"] is False
        assert registry.get(schema["function"]["name"]).owner_only is True
    assert MemoCreateArgs.model_config == ConfigDict(extra="forbid", strict=True)
    assert ReminderCreateArgs.model_config == ConfigDict(extra="forbid", strict=True)
    assert registry.schemas_for_model(is_owner=False) == []
    for name in ("memo_create", "reminder_create"):
        with pytest.raises(ToolError) as error:
            registry.resolve(name, is_owner=False)
        assert error.value.code == "permission_denied"


def test_memo_tool_creates_memo_and_returns_id(tmp_path):
    path = make_db(tmp_path)
    registry = build_registry(path)

    result = call(registry, "memo_create", '{"content":"  buy milk  "}')

    assert "备忘已记录" in result.content
    assert "id=" in result.content
    assert counts(path)["memos"] == 1
    assert counts(path)["reminders"] == 0


def test_reminder_tool_creates_reminder_and_returns_time(tmp_path):
    path = make_db(tmp_path)
    registry = build_registry(path)
    result = call(
        registry,
        "reminder_create",
        '{"content":"meeting","due_at":"2026-12-05T04:00:00+00:00"}',
    )

    assert "提醒已创建" in result.content
    assert "id=" in result.content
    assert "2026-12-05T04:00:00.000000Z" in result.content
    assert counts(path)["reminders"] == 1
    assert counts(path)["outbox"] == 1


def test_both_tool_dry_runs_return_previews_without_writes(tmp_path):
    path = make_db(tmp_path)
    registry = build_registry(path)

    memo = call(registry, "memo_create", '{"content":"memo"}', dry_run=True)
    reminder = call(
        registry,
        "reminder_create",
        '{"content":"meeting","due_at":"2026-12-05T04:00:00Z"}',
        dry_run=True,
    )

    assert "预览" in memo.content
    assert "预览" in reminder.content
    assert counts(path) == {
        "users": 0,
        "memos": 0,
        "reminders": 0,
        "messages": 0,
        "tool_calls": 0,
        "daily_events": 0,
        "outbox": 0,
    }


@pytest.mark.parametrize(
    ("name", "arguments"),
    [
        ("memo_create", '{"content":"   "}'),
        ("memo_create", '{"content":"' + ("x" * 501) + '"}'),
        ("reminder_create", '{"content":"meeting","due_at":"2026-12-06T12:00:00"}'),
        ("reminder_create", '{"content":"meeting","due_at":"not-a-time"}'),
    ],
)
def test_invalid_tool_arguments_are_rejected_before_store_write(tmp_path, name, arguments):
    path = make_db(tmp_path)
    registry = build_registry(path)

    with pytest.raises(ToolError) as error:
        call(registry, name, arguments)

    assert error.value.code == "invalid_arguments"
    assert counts(path)["memos"] == 0
    assert counts(path)["reminders"] == 0
    assert counts(path)["users"] == 0


def test_past_due_tool_returns_safe_error_without_writing(tmp_path):
    path = make_db(tmp_path)
    registry = build_registry(path)

    result = call(
        registry,
        "reminder_create",
        '{"content":"meeting","due_at":"2026-12-05T01:00:00Z"}',
    )

    assert result.content == "提醒未创建：内容或时间无效。"
    assert counts(path)["reminders"] == 0


def test_tool_files_do_not_import_runtime_config_or_call_outbox(tmp_path):
    for tool_path in (
        Path(__file__).parents[2] / "src" / "tools" / "memo_create.py",
        Path(__file__).parents[2] / "src" / "tools" / "reminder_create.py",
    ):
        source = tool_path.read_text(encoding="utf-8")
        assert "src.config" not in source
        assert "src.core.outbox" not in source
        assert "httpx" not in source
        assert "AsyncOpenAI" not in source


def test_reminder_tool_duplicate_call_enqueues_once(tmp_path):
    path = make_db(tmp_path)
    registry = build_registry(path)
    arguments = '{"content":"meeting","due_at":"2026-12-05T04:00:00Z"}'

    first = call(registry, "reminder_create", arguments)
    second = call(registry, "reminder_create", arguments)

    assert "提醒已创建" in first.content
    assert "提醒已创建" in second.content
    assert counts(path)["reminders"] == 1
    assert counts(path)["outbox"] == 1
