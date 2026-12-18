import asyncio
from copy import deepcopy
from datetime import datetime, timezone

import pytest
from pydantic import BaseModel, ConfigDict

from src.core.tool_audit import ToolAuditStore
from src.core.tool_loop import ToolLoop, ToolLoopError
from src.providers.llm import (
    OpenAIToolProvider,
    ToolCall,
    ToolCompletion,
    ToolProviderError,
)
from src.storage.db import connect, migrate
from src.tools import ToolContext, ToolRegistry, ToolResult, ToolSpec


class Args(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    value: int


NOW = datetime(2026, 12, 4, 1, 2, 3, tzinfo=timezone.utc)


def make_db(tmp_path):
    path = tmp_path / "tool-loop.db"
    with connect(path) as con:
        migrate(con)
    return path


def audit_rows(path):
    with connect(path) as con:
        return con.execute(
            "SELECT tool, args, result, status, error, message_id FROM tool_calls ORDER BY id"
        ).fetchall()


class FakeProvider:
    def __init__(self, completions):
        self.completions = list(completions)
        self.calls = []

    async def complete(self, messages, tools):
        self.calls.append((deepcopy(messages), deepcopy(tools)))
        if not self.completions:
            raise AssertionError("provider called more times than expected")
        completion = self.completions.pop(0)
        if isinstance(completion, BaseException):
            raise completion
        return completion


def registry_for(handler, *, owner_only=True, enabled=True):
    registry = ToolRegistry()
    registry.register(ToolSpec("demo", "Demo tool", Args, handler, owner_only, enabled))
    return registry


def context(*, owner=True):
    return ToolContext("owner", owner, NOW)


def run_loop(loop, messages=None, ctx=None):
    return asyncio.run(loop.run(messages or [{"role": "user", "content": "hello"}], ctx or context()))


async def returning_handler(_context, arguments):
    return ToolResult(f"value={arguments.value}")


def test_plain_text_returns_without_executing_tools(tmp_path):
    calls = []

    async def handler(_context, _arguments):
        calls.append(True)
        return ToolResult("should not run")

    provider = FakeProvider([ToolCompletion("直接回答", ())])
    loop = ToolLoop(registry_for(handler), provider, ToolAuditStore(make_db(tmp_path)))

    assert run_loop(loop) == "直接回答"
    assert len(provider.calls) == 1
    assert calls == []
    assert audit_rows(loop.audit.db_path) == []


def test_empty_text_raises_stable_error(tmp_path):
    provider = FakeProvider([ToolCompletion("  ", ())])
    loop = ToolLoop(registry_for(returning_handler), provider, ToolAuditStore(make_db(tmp_path)))

    with pytest.raises(ToolLoopError) as error:
        run_loop(loop)
    assert error.value.code == "empty_response"


def test_single_tool_executes_and_audits_success(tmp_path):
    provider = FakeProvider([
        ToolCompletion(None, (ToolCall("call-1", "demo", '{"value":7}'),)),
        ToolCompletion("最终回答", ()),
    ])
    db_path = make_db(tmp_path)
    loop = ToolLoop(registry_for(returning_handler), provider, ToolAuditStore(db_path))
    original = [{"role": "user", "content": "hello"}]

    assert run_loop(loop, original) == "最终回答"
    assert original == [{"role": "user", "content": "hello"}]
    records = audit_rows(db_path)
    assert [(row[0], row[2], row[3], row[4], row[5]) for row in records] == [
        ("demo", "value=7", "success", None, None),
    ]
    second_messages = provider.calls[1][0]
    assert second_messages[-2]["role"] == "assistant"
    assert second_messages[-2]["tool_calls"][0]["id"] == "call-1"
    assert second_messages[-1] == {
        "role": "tool",
        "tool_call_id": "call-1",
        "content": "value=7",
    }


def test_multiple_tools_execute_in_provider_order_and_keep_ids(tmp_path):
    order = []

    async def handler(_context, arguments):
        order.append(arguments.value)
        return ToolResult(str(arguments.value))

    provider = FakeProvider([
        ToolCompletion(None, (
            ToolCall("first-id", "demo", '{"value":1}'),
            ToolCall("second-id", "demo", '{"value":2}'),
        )),
        ToolCompletion("done", ()),
    ])
    db_path = make_db(tmp_path)
    loop = ToolLoop(registry_for(handler), provider, ToolAuditStore(db_path))

    assert run_loop(loop) == "done"
    assert order == [1, 2]
    assert [row[3] for row in audit_rows(db_path)] == ["success", "success"]
    tool_messages = [message for message in provider.calls[1][0] if message["role"] == "tool"]
    assert [message["tool_call_id"] for message in tool_messages] == ["first-id", "second-id"]
    assert [message["content"] for message in tool_messages] == ["1", "2"]


def test_invalid_arguments_are_audited_and_handler_is_not_called(tmp_path):
    called = []

    async def handler(_context, _arguments):
        called.append(True)
        return ToolResult("bad")

    provider = FakeProvider([
        ToolCompletion(None, (ToolCall("bad-id", "demo", '{"value":"SECRET_123"}'),)),
        ToolCompletion("continued", ()),
    ])
    db_path = make_db(tmp_path)
    loop = ToolLoop(registry_for(handler), provider, ToolAuditStore(db_path))

    assert run_loop(loop) == "continued"
    assert called == []
    record = audit_rows(db_path)[0]
    assert record[3] == "invalid_args"
    assert record[4] == "invalid_arguments"
    assert "SECRET_123" not in provider.calls[1][0][-1]["content"]


@pytest.mark.parametrize(
    ("owner", "enabled", "expected_status", "expected_code"),
    [
        (True, True, "unknown_tool", "unknown_tool"),
        (True, False, "disabled", "tool_disabled"),
        (False, True, "denied", "permission_denied"),
    ],
)
def test_unknown_disabled_and_non_owner_calls_never_execute(
    tmp_path, owner, enabled, expected_status, expected_code,
):
    called = []

    async def handler(_context, _arguments):
        called.append(True)
        return ToolResult("no")

    name = "missing" if expected_status == "unknown_tool" else "demo"
    registry = registry_for(handler, owner_only=True, enabled=enabled)
    provider = FakeProvider([
        ToolCompletion(None, (ToolCall("call", name, '{"value":1}'),)),
        ToolCompletion("continued", ()),
    ])
    db_path = make_db(tmp_path)
    loop = ToolLoop(registry, provider, ToolAuditStore(db_path))

    assert run_loop(loop, ctx=context(owner=owner)) == "continued"
    assert called == []
    record = audit_rows(db_path)[0]
    assert record[3] == expected_status
    assert record[4] == expected_code


def test_handler_exception_is_safe_and_audited_without_body(tmp_path):
    async def handler(_context, _arguments):
        raise RuntimeError("SECRET_HANDLER_BODY")

    provider = FakeProvider([
        ToolCompletion(None, (ToolCall("call", "demo", '{"value":1}'),)),
        ToolCompletion("continued", ()),
    ])
    db_path = make_db(tmp_path)
    loop = ToolLoop(registry_for(handler), provider, ToolAuditStore(db_path))

    assert run_loop(loop) == "continued"
    record = audit_rows(db_path)[0]
    assert record[3:5] == ("error", "RuntimeError")
    safe_message = provider.calls[1][0][-1]["content"]
    assert safe_message == "工具执行失败（RuntimeError）"
    assert "SECRET_HANDLER_BODY" not in safe_message


def test_non_tool_result_is_execution_error(tmp_path):
    async def handler(_context, _arguments):
        return "not a ToolResult"

    provider = FakeProvider([
        ToolCompletion(None, (ToolCall("call", "demo", '{"value":1}'),)),
        ToolCompletion("continued", ()),
    ])
    db_path = make_db(tmp_path)
    loop = ToolLoop(registry_for(handler), provider, ToolAuditStore(db_path))

    assert run_loop(loop) == "continued"
    record = audit_rows(db_path)[0]
    assert record[3:5] == ("error", "invalid_tool_result")


def test_fifth_tool_call_round_is_limited_without_sixth_provider_call(tmp_path):
    call = ToolCall("loop-call", "demo", '{"value":1}')
    provider = FakeProvider([ToolCompletion(None, (call,)) for _ in range(5)])
    executed = []

    async def handler(_context, _arguments):
        executed.append(True)
        return ToolResult("ok")

    db_path = make_db(tmp_path)
    loop = ToolLoop(registry_for(handler), provider, ToolAuditStore(db_path))

    assert run_loop(loop) == "工具调用次数太多，我先停一下。"
    assert len(provider.calls) == 5
    assert len(executed) == 4
    assert [row[3] for row in audit_rows(db_path)] == ["success", "success", "success", "success", "limit"]


def test_provider_error_is_raised_without_retry(tmp_path):
    provider = FakeProvider([ToolProviderError("RuntimeError")])
    loop = ToolLoop(registry_for(returning_handler), provider, ToolAuditStore(make_db(tmp_path)))

    with pytest.raises(ToolProviderError) as error:
        run_loop(loop)
    assert str(error.value) == "RuntimeError"
    assert len(provider.calls) == 1


class _RawFunction:
    def __init__(self, name, arguments):
        self.name = name
        self.arguments = arguments


class _RawCall:
    def __init__(self, call_id, name, arguments):
        self.id = call_id
        self.function = _RawFunction(name, arguments)


class _RawMessage:
    def __init__(self, content, tool_calls=None):
        self.content = content
        self.tool_calls = tool_calls


class _RawChoice:
    def __init__(self, message, finish_reason="tool_calls"):
        self.message = message
        self.finish_reason = finish_reason


class _RawResponse:
    def __init__(self, choice):
        self.choices = [choice]


class _Completions:
    def __init__(self, response=None, error=None):
        self.response = response
        self.error = error
        self.kwargs = None

    async def create(self, **kwargs):
        self.kwargs = kwargs
        if self.error:
            raise self.error
        return self.response


class _Chat:
    def __init__(self, completions):
        self.completions = completions


class _Client:
    def __init__(self, completions):
        self.chat = _Chat(completions)
        self.options = None

    def with_options(self, **kwargs):
        self.options = kwargs
        return self


def test_openai_provider_maps_calls_and_uses_tool_choice_only_when_needed():
    completions = _Completions(_RawResponse(_RawChoice(
        _RawMessage("partial", [_RawCall("id-1", "demo", '{"value":1}')])
    )))
    client = _Client(completions)
    provider = OpenAIToolProvider(client, "model")

    result = asyncio.run(provider.complete([{"role": "user", "content": "hi"}], [{"type": "function"}]))

    assert client.options == {"max_retries": 0, "timeout": 30}
    assert result == ToolCompletion(
        "partial", (ToolCall("id-1", "demo", '{"value":1}'),), "tool_calls"
    )
    assert completions.kwargs["tools"] == [{"type": "function"}]
    assert completions.kwargs["tool_choice"] == "auto"


def test_openai_provider_omits_tools_when_empty_and_sanitizes_errors():
    completions = _Completions(error=RuntimeError("SECRET_PROVIDER_BODY"))
    client = _Client(completions)
    provider = OpenAIToolProvider(client, "model")

    with pytest.raises(ToolProviderError) as error:
        asyncio.run(provider.complete([], []))
    assert str(error.value) == "RuntimeError"
    assert "SECRET_PROVIDER_BODY" not in str(error.value)
    assert "tools" not in completions.kwargs
    assert "tool_choice" not in completions.kwargs


def test_start_failure_prevents_handler_execution(tmp_path):
    called = []

    async def handler(_context, _arguments):
        called.append(True)
        return ToolResult("should not run")

    class FailingAudit:
        def start(self, *args, **kwargs):
            raise RuntimeError("SECRET_AUDIT_BODY")

        def finish(self, *args, **kwargs):
            raise AssertionError("finish must not run")

    provider = FakeProvider([ToolCompletion(None, (ToolCall("call", "demo", '{"value":1}'),))])
    loop = ToolLoop(registry_for(handler), provider, FailingAudit())

    with pytest.raises(RuntimeError):
        run_loop(loop)
    assert called == []


def test_event_recorder_receives_validated_arguments_after_success_audit(tmp_path):
    seen = []
    path = make_db(tmp_path)
    provider = FakeProvider([
        ToolCompletion(None, (ToolCall("one", "demo", '{"value":7}'),)),
        ToolCompletion("最终回答", ()),
    ])

    def record(audit_id, name, arguments, result, ctx):
        with connect(path) as con:
            row = con.execute("SELECT id,status,result FROM tool_calls").fetchone()
        assert tuple(row) == (audit_id, "success", "value=7")
        seen.append((audit_id, name, arguments, result, ctx))

    loop = ToolLoop(registry_for(returning_handler), provider, ToolAuditStore(path),
                    clock=lambda: NOW, event_recorder=record)
    from dataclasses import replace
    assert run_loop(loop, ctx=replace(context(), now=NOW.replace(year=2025))) == "最终回答"
    assert len(seen) == 1
    audit_id, name, arguments, result, ctx = seen[0]
    assert audit_id == 1 and name == "demo"
    assert isinstance(arguments, Args) and arguments.value == 7
    assert result == "value=7" and ctx == context()


@pytest.mark.parametrize("case", ["invalid_args", "denied", "unknown", "disabled", "error",
                                 "invalid_tool_result", "limit", "provider"])
def test_event_recorder_not_called_on_unsuccessful_paths(tmp_path, case):
    from unittest.mock import Mock
    recorder = Mock()

    async def handler(ctx, args):
        if case == "error":
            raise RuntimeError("fictional-sensitive-content")
        if case == "invalid_tool_result":
            return ToolResult("")
        return ToolResult("ok")

    call = ToolCall("one", "missing" if case == "unknown" else "demo",
                    '{"value":"7"}' if case == "invalid_args" else '{"value":7}')
    completions = [ToolCompletion(None, (call,)), ToolCompletion("最终回答", ())]
    if case == "provider":
        completions = [ToolProviderError("RuntimeError")]
    loop = ToolLoop(registry_for(handler, enabled=case != "disabled"), FakeProvider(completions),
                    ToolAuditStore(make_db(tmp_path)), max_rounds=1 if case == "limit" else 5,
                    event_recorder=recorder)
    if case == "provider":
        with pytest.raises(ToolProviderError):
            run_loop(loop)
    else:
        assert run_loop(loop, ctx=context(owner=case != "denied")) == (
            "工具调用次数太多，我先停一下。" if case == "limit" else "最终回答"
        )
    recorder.assert_not_called()


def test_event_recorder_exception_does_not_change_success_result(tmp_path, monkeypatch):
    from src.core import tool_loop as module
    logs = []
    monkeypatch.setattr(module.logger, "warning", lambda template, *args: logs.append(template.format(*args)))

    def fail(*args):
        raise RuntimeError("fictional-sensitive-arguments")

    provider = FakeProvider([ToolCompletion(None, (ToolCall("one", "demo", '{"value":7}'),)),
                             ToolCompletion("最终回答", ())])
    loop = ToolLoop(registry_for(returning_handler), provider, ToolAuditStore(make_db(tmp_path)), event_recorder=fail)
    assert run_loop(loop) == "最终回答"
    assert provider.calls[1][0][-1]["content"] == "value=7"
    assert audit_rows(loop.audit.db_path)[0][3] == "success"
    assert logs == ["[工具事件失败] error_type=RuntimeError"]


def test_event_recorder_not_called_if_success_audit_fails(tmp_path, monkeypatch):
    from unittest.mock import Mock
    from src.core.tool_audit import ToolAuditError
    recorder = Mock()
    provider = FakeProvider([ToolCompletion(None, (ToolCall("one", "demo", '{"value":7}'),))])
    loop = ToolLoop(registry_for(returning_handler), provider, ToolAuditStore(make_db(tmp_path)), event_recorder=recorder)

    def fail(*args, **kwargs):
        raise ToolAuditError("storage_error")

    monkeypatch.setattr(loop.audit, "finish", fail)
    with pytest.raises(ToolAuditError):
        run_loop(loop)
    recorder.assert_not_called()
