from __future__ import annotations

import argparse
import asyncio
import json
import sys
import time
from datetime import datetime
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit

from dotenv import dotenv_values
from openai import AsyncOpenAI
from pydantic import BaseModel, ConfigDict, Field, ValidationError, field_validator


ROOT = Path(__file__).resolve().parents[1]
SINGLE_PROMPT = "请调用 memo_create 记下：明天买牛奶"
MULTI_PROMPT = (
    "请同时创建一条备忘：明天买牛奶；并创建一条提醒："
    "2026-12-03T09:00:00+08:00 提醒我买牛奶。"
)


class MemoArguments(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)

    content: str = Field(min_length=1, max_length=500)

    @field_validator("content")
    @classmethod
    def content_must_not_be_blank(cls, value: str) -> str:
        if not value.strip():
            raise ValueError("content must not be blank")
        return value


class ReminderArguments(MemoArguments):
    due_at: str = Field(json_schema_extra={"format": "date-time"})

    @field_validator("due_at")
    @classmethod
    def due_at_must_be_iso_datetime(cls, value: str) -> str:
        if "T" not in value and "t" not in value:
            raise ValueError("due_at must include a time")
        try:
            datetime.fromisoformat(value.replace("Z", "+00:00"))
        except ValueError as exc:
            raise ValueError("due_at must be an ISO 8601 datetime") from exc
        return value


ARGUMENT_MODELS: dict[str, type[BaseModel]] = {
    "memo_create": MemoArguments,
    "reminder_create": ReminderArguments,
}


def _make_tool(name: str, description: str, model: type[BaseModel]) -> dict[str, Any]:
    return {
        "type": "function",
        "function": {
            "name": name,
            "description": description,
            "parameters": model.model_json_schema(),
        },
    }


TOOLS = [
    _make_tool("memo_create", "创建一条备忘。", MemoArguments),
    _make_tool("reminder_create", "创建一条提醒。", ReminderArguments),
]


class SpikeConfigError(RuntimeError):
    pass


class SpikeResponseError(RuntimeError):
    pass


def _get(value: Any, key: str, default: Any = None) -> Any:
    if isinstance(value, dict):
        return value.get(key, default)
    return getattr(value, key, default)


def _inspect_tool_calls(raw_calls: Any) -> tuple[list[dict[str, Any]], list[str], list[bool], list[str]]:
    valid_calls: list[dict[str, Any]] = []
    names: list[str] = []
    validity: list[bool] = []
    error_types: list[str] = []

    for raw_call in raw_calls or []:
        call_id = _get(raw_call, "id")
        function = _get(raw_call, "function")
        name = _get(function, "name")
        arguments = _get(function, "arguments")
        safe_name = name if isinstance(name, str) and name in ARGUMENT_MODELS else "unknown"
        names.append(safe_name)
        is_valid = isinstance(call_id, str) and bool(call_id.strip()) and _get(raw_call, "type") == "function"
        error_type: str | None = None

        if not is_valid:
            error_type = "MalformedToolCall"
        elif safe_name == "unknown":
            is_valid = False
            error_type = "UnknownTool"
        elif not isinstance(arguments, str):
            is_valid = False
            error_type = "ArgumentsNotJsonText"
        else:
            try:
                parsed = json.loads(arguments)
            except (json.JSONDecodeError, TypeError):
                is_valid = False
                error_type = "InvalidArgumentsJson"
            else:
                if not isinstance(parsed, dict):
                    is_valid = False
                    error_type = "ArgumentsNotObject"
                else:
                    try:
                        ARGUMENT_MODELS[safe_name].model_validate(parsed)
                    except ValidationError:
                        is_valid = False
                        error_type = "ArgumentsValidationError"

        validity.append(is_valid)
        if error_type:
            error_types.append(error_type)
        else:
            valid_calls.append(
                {
                    "id": call_id,
                    "type": "function",
                    "function": {"name": safe_name, "arguments": arguments},
                }
            )

    return valid_calls, names, validity, error_types


def _offline_self_check() -> None:
    memo_schema = MemoArguments.model_json_schema()
    reminder_schema = ReminderArguments.model_json_schema()
    assert memo_schema["required"] == ["content"]
    assert reminder_schema["required"] == ["content", "due_at"]
    assert memo_schema["additionalProperties"] is False
    assert reminder_schema["additionalProperties"] is False
    assert reminder_schema["properties"]["due_at"]["format"] == "date-time"

    valid, _, checks, errors = _inspect_tool_calls(
        [
            {
                "id": "offline-call",
                "type": "function",
                "function": {"name": "memo_create", "arguments": '{"content":"sample"}'},
            }
        ]
    )
    assert len(valid) == 1 and checks == [True] and not errors
    invalid, _, checks, errors = _inspect_tool_calls(
        [
            {
                "id": "offline-invalid",
                "type": "function",
                "function": {"name": "reminder_create", "arguments": '{"content":"x","due_at":"tomorrow"}'},
            }
        ]
    )
    assert not invalid and checks == [False] and errors == ["ArgumentsValidationError"]

    for model, value in (
        (MemoArguments, {"content": " "}),
        (MemoArguments, {"content": "x", "extra": True}),
        (ReminderArguments, {"content": "x", "due_at": "tomorrow"}),
        (ReminderArguments, {"content": "x", "due_at": "2026-12-03"}),
    ):
        try:
            model.model_validate(value)
        except ValidationError:
            continue
        raise AssertionError("invalid arguments unexpectedly passed validation")


def _load_real_config() -> tuple[str, str, str]:
    values = dotenv_values(ROOT / ".env")
    api_key = values.get("OPENAI_API_KEY")
    base_url = values.get("OPENAI_BASE_URL")
    model = values.get("OPENAI_MODEL")
    if not api_key or not base_url or not model:
        raise SpikeConfigError("MissingConfiguration")

    try:
        parsed = urlsplit(base_url)
    except ValueError as exc:
        raise SpikeConfigError("InvalidBaseUrl") from exc
    if (
        parsed.scheme != "https"
        or parsed.hostname != "www.yyapi.cloud"
        or parsed.username
        or parsed.password
        or parsed.query
        or parsed.fragment
    ):
        raise SpikeConfigError("InvalidBaseUrl")
    return api_key, base_url, model


async def _request(
    client: AsyncOpenAI,
    model: str,
    messages: list[dict[str, Any]],
    *,
    tool_choice: str = "auto",
) -> tuple[Any | None, float, str | None]:
    started = time.perf_counter()
    try:
        response = await client.chat.completions.create(
            model=model,
            messages=messages,
            tools=TOOLS,
            tool_choice=tool_choice,
            temperature=0.2,
        )
    except Exception as exc:
        return None, (time.perf_counter() - started) * 1000, type(exc).__name__
    return response, (time.perf_counter() - started) * 1000, None


def _get_message(response: Any) -> tuple[Any, str | None]:
    choices = _get(response, "choices") or []
    if not choices:
        raise SpikeResponseError("EmptyChoices")
    choice = choices[0]
    message = _get(choice, "message")
    if message is None:
        raise SpikeResponseError("MissingMessage")
    finish_reason = _get(choice, "finish_reason")
    allowed = {"stop", "length", "tool_calls", "content_filter"}
    safe_reason = finish_reason if finish_reason in allowed else ("other" if finish_reason else None)
    return message, safe_reason


def _base_summary(model: str | None, trials_total: int = 0) -> dict[str, Any]:
    return {
        "mode": "real",
        "model": model,
        "trials_total": trials_total,
        "request_count": 0,
        "tool_call_successes": 0,
        "valid_tool_calls": 0,
        "multi_tool_supported": False,
        "tool_result_roundtrip": False,
        "latency_ms": {"single_trials": [], "multi_tool": None, "tool_result_roundtrip": None},
        "error_types": {},
        "single_trial_details": [],
    }


async def _run_real() -> dict[str, Any]:
    _offline_self_check()
    try:
        api_key, base_url, model = _load_real_config()
    except SpikeConfigError as exc:
        result = _base_summary(None)
        result["error_types"] = {str(exc): 1}
        return result

    summary = _base_summary(model, trials_total=10)
    try:
        client = AsyncOpenAI(api_key=api_key, base_url=base_url, max_retries=0, timeout=30.0)
    except Exception as exc:
        summary["trials_total"] = 0
        summary["error_types"][type(exc).__name__] = 1
        return summary

    def count_error(error_type: str | None) -> None:
        if error_type:
            errors = summary["error_types"]
            errors[error_type] = errors.get(error_type, 0) + 1

    first_valid_call: dict[str, Any] | None = None
    try:
        for trial_index in range(1, 11):
            response, latency_ms, error_type = await _request(
                client, model, [{"role": "user", "content": SINGLE_PROMPT}]
            )
            summary["request_count"] += 1
            latency = round(latency_ms, 2)
            summary["latency_ms"]["single_trials"].append(latency)
            detail: dict[str, Any] = {
                "trial_index": trial_index,
                "latency_ms": latency,
                "tool_calls_count": 0,
                "names": [],
                "arguments_valid": [],
                "finish_reason": None,
                "error_type": error_type,
            }
            count_error(error_type)
            if response is not None:
                try:
                    message, finish_reason = _get_message(response)
                    raw_calls = _get(message, "tool_calls") or []
                    calls, names, validity, validation_errors = _inspect_tool_calls(raw_calls)
                    detail.update(
                        {
                            "tool_calls_count": len(raw_calls),
                            "names": names,
                            "arguments_valid": validity,
                            "finish_reason": finish_reason,
                        }
                    )
                    for validation_error in validation_errors:
                        count_error(validation_error)
                    summary["valid_tool_calls"] += len(calls)
                    if calls and first_valid_call is None:
                        first_valid_call = calls[0]
                    if calls and len(calls) == len(raw_calls):
                        summary["tool_call_successes"] += 1
                    elif raw_calls:
                        detail["error_type"] = "InvalidToolCalls"
                        count_error("InvalidToolCalls")
                    else:
                        detail["error_type"] = "NoToolCalls"
                        count_error("NoToolCalls")
                except SpikeResponseError as exc:
                    detail["error_type"] = str(exc)
                    count_error(str(exc))
            summary["single_trial_details"].append(detail)

        response, latency_ms, error_type = await _request(
            client, model, [{"role": "user", "content": MULTI_PROMPT}]
        )
        summary["request_count"] += 1
        summary["latency_ms"]["multi_tool"] = round(latency_ms, 2)
        count_error(error_type)
        multi_detail: dict[str, Any] = {
            "latency_ms": round(latency_ms, 2),
            "tool_calls_count": 0,
            "names": [],
            "arguments_valid": [],
            "finish_reason": None,
            "error_type": error_type,
        }
        if response is not None:
            try:
                message, finish_reason = _get_message(response)
                raw_calls = _get(message, "tool_calls") or []
                calls, names, validity, validation_errors = _inspect_tool_calls(raw_calls)
                multi_detail.update(
                    {
                        "tool_calls_count": len(raw_calls),
                        "names": names,
                        "arguments_valid": validity,
                        "finish_reason": finish_reason,
                    }
                )
                for validation_error in validation_errors:
                    count_error(validation_error)
                summary["multi_tool_supported"] = (
                    len(calls) >= 2
                    and len(calls) == len(raw_calls)
                    and {call["function"]["name"] for call in calls}
                    >= {"memo_create", "reminder_create"}
                )
                if not raw_calls:
                    multi_detail["error_type"] = "NoToolCalls"
                    count_error("NoToolCalls")
                elif not summary["multi_tool_supported"]:
                    multi_detail["error_type"] = "InsufficientValidToolCalls"
                    count_error("InsufficientValidToolCalls")
            except SpikeResponseError as exc:
                multi_detail["error_type"] = str(exc)
                count_error(str(exc))
        summary["multi_tool_detail"] = multi_detail

        if first_valid_call is None:
            count_error("NoValidToolCallForRoundtrip")
            summary["tool_result_roundtrip_detail"] = {
                "normal_text_returned": False,
                "error_type": "NoValidToolCallForRoundtrip",
            }
        else:
            messages: list[dict[str, Any]] = [
                {"role": "user", "content": SINGLE_PROMPT},
                {"role": "assistant", "tool_calls": [first_valid_call]},
                {
                    "role": "tool",
                    "tool_call_id": first_valid_call["id"],
                    "content": "Spike 模拟工具执行成功。",
                },
            ]
            roundtrip_latencies: list[float] = []
            roundtrip_detail: dict[str, Any] = {
                "normal_text_returned": False,
                "final_text_chars": 0,
                "finish_reason": None,
                "error_type": None,
            }
            for _ in range(2):
                response, latency_ms, error_type = await _request(client, model, messages)
                summary["request_count"] += 1
                roundtrip_latencies.append(round(latency_ms, 2))
                count_error(error_type)
                if error_type:
                    roundtrip_detail["error_type"] = error_type
                    break
                try:
                    message, finish_reason = _get_message(response)
                except SpikeResponseError as exc:
                    roundtrip_detail["error_type"] = str(exc)
                    count_error(str(exc))
                    break

                text = _get(message, "content")
                if isinstance(text, str) and text.strip():
                    summary["tool_result_roundtrip"] = True
                    roundtrip_detail.update(
                        {
                            "normal_text_returned": True,
                            "final_text_chars": len(text.strip()),
                            "finish_reason": finish_reason,
                        }
                    )
                    break

                raw_calls = _get(message, "tool_calls") or []
                calls, _, _, validation_errors = _inspect_tool_calls(raw_calls)
                for validation_error in validation_errors:
                    count_error(validation_error)
                if not raw_calls:
                    roundtrip_detail["error_type"] = "NoFinalText"
                    count_error("NoFinalText")
                    break
                if len(calls) != len(raw_calls):
                    roundtrip_detail["error_type"] = "InvalidToolCalls"
                    count_error("InvalidToolCalls")
                    break
                messages.append({"role": "assistant", "tool_calls": calls})
                messages.extend(
                    {
                        "role": "tool",
                        "tool_call_id": call["id"],
                        "content": "Spike 模拟工具执行成功。",
                    }
                    for call in calls
                )
            else:
                roundtrip_detail["error_type"] = "ToolRoundtripLimit"
                count_error("ToolRoundtripLimit")

            summary["latency_ms"]["tool_result_roundtrip"] = roundtrip_latencies
            roundtrip_detail["latency_ms"] = roundtrip_latencies
            summary["tool_result_roundtrip_detail"] = roundtrip_detail
    finally:
        await client.close()

    return summary


def main() -> int:
    parser = argparse.ArgumentParser(description="yyapi tool_calls compatibility spike")
    parser.add_argument("--real", action="store_true", help="send bounded requests to yyapi")
    args = parser.parse_args()
    try:
        if args.real:
            result = asyncio.run(_run_real())
        else:
            _offline_self_check()
            result = {
                "mode": "offline",
                "self_check": "passed",
                "trials_total": 0,
                "tool_call_successes": 0,
                "valid_tool_calls": 0,
                "multi_tool_supported": None,
                "tool_result_roundtrip": None,
                "latency_ms": {"single_trials": [], "multi_tool": None, "tool_result_roundtrip": None},
                "error_types": {},
            }
    except Exception as exc:
        result = {
            "mode": "real" if args.real else "offline",
            "self_check": None if args.real else "failed",
            "trials_total": 0,
            "tool_call_successes": 0,
            "valid_tool_calls": 0,
            "multi_tool_supported": False if args.real else None,
            "tool_result_roundtrip": False if args.real else None,
            "latency_ms": {"single_trials": [], "multi_tool": None, "tool_result_roundtrip": None},
            "error_types": {type(exc).__name__: 1},
        }
        print(json.dumps(result, ensure_ascii=False, indent=2))
        return 1

    print(json.dumps(result, ensure_ascii=False, indent=2))
    if result.get("self_check") == "failed":
        return 1
    if args.real and not (
        result.get("trials_total") == 10
        and result.get("tool_call_successes", 0) >= 9
        and result.get("multi_tool_supported") is True
        and result.get("tool_result_roundtrip") is True
    ):
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
