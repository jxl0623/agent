"""Owner-only filtering of previously stored news."""

from datetime import timedelta, timezone

from pydantic import BaseModel, ConfigDict, Field, field_validator

from src.core.news_query import NewsQueryService
from src.tools.contracts import ToolContext, ToolResult, ToolSpec

_SHANGHAI = timezone(timedelta(hours=8), "Asia/Shanghai")
_MAX_TEXT = 200
_EMPTY_RESULT = "没有找到符合条件的新闻，可以稍后再试或使用 /news 触发抓取。"


class GetNewsArgs(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)

    topic: str | None = Field(default=None, min_length=1, max_length=100)
    hours: int = Field(default=72, ge=1, le=168)
    limit: int = Field(default=4, ge=3, le=4)

    @field_validator("topic", mode="before")
    @classmethod
    def normalize_topic(cls, value):
        if isinstance(value, str):
            value = value.strip()
            if not value:
                raise ValueError("topic must not be empty")
        return value


def _truncate(value: str) -> str:
    marker = "…[已截断]"
    if len(value) <= _MAX_TEXT:
        return value
    return value[:_MAX_TEXT - len(marker)] + marker


def build_spec(service: NewsQueryService) -> ToolSpec:
    async def handler(context: ToolContext, arguments: GetNewsArgs) -> ToolResult:
        hits = service.get_news(
            arguments.topic,
            arguments.hours,
            arguments.limit,
            context.now,
        )
        if not hits:
            return ToolResult(_EMPTY_RESULT)

        entries = []
        for index, hit in enumerate(hits, start=1):
            entries.append(
                f"{index}. news:{hit.news_id} | 来源：{hit.source or '未知来源'} | "
                f"时间：{hit.published_at.astimezone(_SHANGHAI).isoformat(timespec='seconds')}\n"
                f"标题：{_truncate(hit.title)}\n"
                f"摘要：{_truncate(hit.summary) if hit.summary else '无摘要'}\n"
                f"链接：{hit.url}"
            )
        return ToolResult("\n\n".join(entries))

    return ToolSpec(
        name="get_news",
        description="按主题或时间筛选已收录的新闻",
        parameters=GetNewsArgs,
        handler=handler,
        owner_only=True,
    )
