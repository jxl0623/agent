import asyncio
from datetime import datetime, timezone
from pathlib import Path

import pytest
from pydantic import ValidationError

from src.core.web_summary import WebSummary, WebSummaryError, WebSummaryResult
from src.providers.web import WebDocument, WebFetchError
from src.tools import ToolContext, ToolError, ToolRegistry
from src.tools.summarize_url import SummarizeUrlArgs, build_spec

NOW = datetime(2026, 12, 17, tzinfo=timezone.utc)
DOCUMENT = WebDocument(
    final_url="https://example.com/final?token=must-not-appear#part",
    title="安全网页标题",
    text="PRIVATE FULL WEB BODY MUST NOT APPEAR",
)
SUMMARY = WebSummary(
    summary="这是根据安全抓取到的网页正文生成的中文摘要，只保留必要的总结信息。",
    key_points=["第一条要点", "第二条要点"],
)


def run(coro):
    return asyncio.run(coro)


class FakeSummarizer:
    def __init__(self, result=None, error=None):
        self.result = result or WebSummaryResult(DOCUMENT, SUMMARY)
        self.error = error
        self.calls = []

    async def summarize(self, url):
        self.calls.append(url)
        if self.error:
            raise self.error
        return self.result


def call(spec, arguments, *, dry_run=False):
    context = ToolContext("owner", True, NOW, dry_run=dry_run)
    return run(spec.handler(context, arguments))


def test_tool_registers_with_strict_schema_and_owner_gate():
    registry = ToolRegistry()
    registry.register(build_spec(FakeSummarizer()))

    schema = registry.schemas_for_model(is_owner=True)[0]
    assert schema["function"]["name"] == "summarize_url"
    assert schema["function"]["description"] == "抓取网页并生成中文摘要"
    assert schema["function"]["parameters"]["type"] == "object"
    assert schema["function"]["parameters"]["additionalProperties"] is False
    assert registry.get("summarize_url").owner_only is True
    assert registry.schemas_for_model(is_owner=False) == []
    with pytest.raises(ToolError) as error:
        registry.resolve("summarize_url", is_owner=False)
    assert error.value.code == "permission_denied"


def test_arguments_are_strict_bounded_and_forbid_extra_fields():
    assert SummarizeUrlArgs.model_validate({
        "url": " https://example.com/page ",
    }, strict=True).url == "https://example.com/page"

    for value in (
        {"url": ""}, {"url": "   "}, {"url": "x" * 2049}, {"url": 123},
        {"url": "https://example.com", "extra": True}, {},
    ):
        with pytest.raises(ValidationError):
            SummarizeUrlArgs.model_validate(value, strict=True)


def test_success_returns_title_redacted_final_url_summary_and_points_without_body():
    summarizer = FakeSummarizer()
    spec = build_spec(summarizer)
    result = call(spec, SummarizeUrlArgs(url="https://example.com/start?secret=input"))

    assert summarizer.calls == ["https://example.com/start?secret=input"]
    assert "标题：安全网页标题" in result.content
    assert "最终 URL：https://example.com/final" in result.content
    assert "token=" not in result.content
    assert "摘要：" + SUMMARY.summary in result.content
    assert "- 第一条要点" in result.content
    assert "- 第二条要点" in result.content
    assert DOCUMENT.text not in result.content


def test_dry_run_does_not_fetch_or_call_model():
    summarizer = FakeSummarizer()
    result = call(
        build_spec(summarizer),
        SummarizeUrlArgs(url="https://example.com"),
        dry_run=True,
    )

    assert result.content == "链接总结预览：不抓取、不调用模型。"
    assert summarizer.calls == []


@pytest.mark.parametrize("error,code", [
    (WebFetchError("blocked_address"), "blocked_address"),
    (WebFetchError("too_large"), "too_large"),
    (WebSummaryError("invalid_summary"), "invalid_summary"),
    (ValueError("https://example.com?token=secret private body"), "invalid_url"),
])
def test_failures_return_only_safe_error_category(error, code):
    spec = build_spec(FakeSummarizer(error=error))
    result = call(spec, SummarizeUrlArgs(url="https://example.com?token=secret"))

    assert result.content == f"无法总结这个链接（{code}）。"
    assert "token=" not in result.content
    assert "private body" not in result.content


def test_tool_source_has_no_sql_config_bot_or_direct_network_access():
    source = (Path(__file__).parents[2] / "src" / "tools" / "summarize_url.py").read_text(
        encoding="utf-8",
    )
    assert "sqlite3" not in source
    assert "src.config" not in source
    assert "bot_main" not in source
    assert "aiohttp" not in source
    assert "requests" not in source

