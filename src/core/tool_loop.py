"""Bounded agent loop for provider tool calls."""

import json
from copy import deepcopy
from dataclasses import replace
from collections.abc import Callable
from datetime import datetime, timezone
from typing import Any

from loguru import logger

from src.core.tool_audit import ToolAuditStore
from src.providers.llm import ToolCall, ToolCallingProvider, ToolCompletion
from src.tools import ToolContext, ToolError, ToolResult, ToolRegistry


_LIMIT_MESSAGE = "工具调用次数太多，我先停一下。"
_ERROR_STATUS = {
    "unknown_tool": "unknown_tool",
    "tool_disabled": "disabled",
    "permission_denied": "denied",
    "invalid_arguments": "invalid_args",
}


class ToolLoopError(RuntimeError):
    def __init__(self, code: str):
        self.code = code
        super().__init__(code)


def _arguments_text(arguments: Any) -> str:
    if isinstance(arguments, str):
        return arguments
    try:
        return json.dumps(arguments, ensure_ascii=False, separators=(",", ":"))
    except (TypeError, ValueError):
        return "<invalid>"


def _tool_call_message(call: ToolCall) -> dict[str, Any]:
    return {
        "id": call.id,
        "type": "function",
        "function": {
            "name": call.name,
            "arguments": _arguments_text(call.arguments),
        },
    }


def _tool_error_content(code: str) -> str:
    return f"工具调用失败（{code}）"


class ToolLoop:
    def __init__(
        self,
        registry: ToolRegistry,
        provider: ToolCallingProvider,
        audit: ToolAuditStore,
        *,
        max_rounds: int = 5,
        clock: Callable[[], datetime] | None = None,
        event_recorder=None,
    ):
        if type(max_rounds) is not int or not 1 <= max_rounds <= 5:
            raise ValueError("max_rounds must be between 1 and 5")
        self.registry = registry
        self.provider = provider
        self.audit = audit
        self.max_rounds = max_rounds
        self.event_recorder = event_recorder
        self.clock = clock or (lambda: datetime.now(timezone.utc))

    async def run(
        self,
        messages: list[dict[str, Any]],
        context: ToolContext,
    ) -> str:
        working = deepcopy(messages)
        tool_context = replace(context, now=self.clock())
        for round_index in range(self.max_rounds):
            tools = self.registry.schemas_for_model(is_owner=context.is_owner)
            completion = await self.provider.complete(working, tools)
            if not isinstance(completion, ToolCompletion):
                raise ToolLoopError("invalid_response")
            calls = completion.tool_calls
            if calls:
                if round_index == self.max_rounds - 1:
                    for call in calls:
                        audit_id = self.audit.start(
                            context.user_id,
                            call.name if isinstance(call.name, str) else "unknown",
                            _arguments_text(call.arguments),
                            message_id=None,
                        )
                        self.audit.finish(audit_id, status="limit", error="limit")
                    return _LIMIT_MESSAGE

                working.append({
                    "role": "assistant",
                    "content": completion.content,
                    "tool_calls": [_tool_call_message(call) for call in calls],
                })
                for call in calls:
                    await self._run_call(working, call, tool_context)
                continue

            if completion.content is None or not completion.content.strip():
                raise ToolLoopError("empty_response")
            return completion.content
        raise ToolLoopError("empty_response")

    async def _run_call(
        self,
        working: list[dict[str, Any]],
        call: ToolCall,
        context: ToolContext,
    ) -> None:
        tool_name = call.name if isinstance(call.name, str) else "unknown"
        audit_id = self.audit.start(
            context.user_id,
            tool_name,
            _arguments_text(call.arguments),
            message_id=None,
        )
        try:
            spec = self.registry.resolve(tool_name, is_owner=context.is_owner)
            arguments = self.registry.parse_arguments(
                tool_name,
                call.arguments,
                is_owner=context.is_owner,
            )
        except ToolError as exc:
            status = _ERROR_STATUS.get(exc.code, "error")
            self.audit.finish(audit_id, status=status, error=exc.code)
            working.append({
                "role": "tool",
                "tool_call_id": call.id,
                "content": _tool_error_content(exc.code),
            })
            return

        try:
            output = await spec.handler(context, arguments)
        except Exception as exc:
            error_type = type(exc).__name__
            self.audit.finish(audit_id, status="error", error=error_type)
            working.append({
                "role": "tool",
                "tool_call_id": call.id,
                "content": f"工具执行失败（{error_type}）",
            })
            return

        if not isinstance(output, ToolResult) or not isinstance(output.content, str) or not output.content.strip():
            self.audit.finish(audit_id, status="error", error="invalid_tool_result")
            working.append({
                "role": "tool",
                "tool_call_id": call.id,
                "content": "工具执行失败（invalid_tool_result）",
            })
            return

        self.audit.finish(audit_id, status="success", result=output.content)
        if self.event_recorder is not None:
            try:
                self.event_recorder(audit_id, tool_name, arguments, output.content, context)
            except Exception as exc:
                logger.warning("[工具事件失败] error_type={}", type(exc).__name__)
        working.append({
            "role": "tool",
            "tool_call_id": call.id,
            "content": output.content,
        })
