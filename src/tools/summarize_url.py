"""Owner-only safe web page summarization tool."""

from urllib.parse import urlsplit, urlunsplit

from pydantic import BaseModel, ConfigDict, Field, field_validator

from src.core.web_summary import WebSummarizer, WebSummaryError
from src.providers.web import WebFetchError
from src.tools.contracts import ToolContext, ToolResult, ToolSpec


class SummarizeUrlArgs(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)

    url: str = Field(min_length=1, max_length=2048)

    @field_validator("url", mode="before")
    @classmethod
    def normalize_url(cls, value):
        if isinstance(value, str):
            value = value.strip()
            if not value:
                raise ValueError("url must not be empty")
        return value


def _safe_display_url(url: str) -> str:
    try:
        parsed = urlsplit(url)
        return urlunsplit((parsed.scheme, parsed.netloc, parsed.path, "", ""))
    except ValueError:
        return "（已隐藏）"


def build_spec(summarizer: WebSummarizer) -> ToolSpec:
    async def handler(context: ToolContext, arguments: SummarizeUrlArgs) -> ToolResult:
        if context.dry_run:
            return ToolResult("链接总结预览：不抓取、不调用模型。")
        try:
            result = await summarizer.summarize(arguments.url)
        except WebFetchError as exc:
            return ToolResult(f"无法总结这个链接（{exc.code}）。")
        except WebSummaryError as exc:
            return ToolResult(f"无法总结这个链接（{exc.code}）。")
        except ValueError:
            return ToolResult("无法总结这个链接（invalid_url）。")

        title = result.document.title or "（无标题）"
        points = "\n".join(f"- {point}" for point in result.summary.key_points)
        return ToolResult(
            f"标题：{title}\n"
            f"最终 URL：{_safe_display_url(result.document.final_url)}\n"
            f"摘要：{result.summary.summary}\n"
            f"要点：\n{points}"
        )

    return ToolSpec(
        name="summarize_url",
        description="抓取网页并生成中文摘要",
        parameters=SummarizeUrlArgs,
        handler=handler,
        owner_only=True,
    )
