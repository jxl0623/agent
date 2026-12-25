"""Owner-only memory search tool."""

from datetime import timezone, timedelta

from pydantic import BaseModel, ConfigDict, Field, field_validator

from src.core.retrieval import SearchService
from src.tools.contracts import ToolContext, ToolResult, ToolSpec

_SHANGHAI = timezone(timedelta(hours=8), "Asia/Shanghai")


class SearchMemoryArgs(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)

    query: str = Field(min_length=1, max_length=200)
    limit: int = Field(default=5, ge=1, le=10)

    @field_validator("query", mode="before")
    @classmethod
    def normalize_query(cls, value):
        if isinstance(value, str):
            value = value.strip()
            if not value:
                raise ValueError("query must not be empty")
        return value


def _format_time(value) -> str:
    return value.astimezone(_SHANGHAI).isoformat(timespec="seconds")


def build_spec(service: SearchService) -> ToolSpec:
    async def handler(context: ToolContext, arguments: SearchMemoryArgs) -> ToolResult:
        hits = await service.search_memory_hybrid(context.user_id, arguments.query, arguments.limit, now=context.now)
        if not hits:
            return ToolResult("没有找到相关记忆。")
        lines = [
            f"{hit.source} | " + (f"kind={hit.kind}" if hit.kind else f"role={hit.role}")
            + f" | time={_format_time(hit.occurred_at)} | {hit.content}"
            for hit in hits
        ]
        return ToolResult("\n".join(lines))

    return ToolSpec(
        name="search_memory",
        description="检索以前的对话和长期记忆。查照片或已发送的睡前回顾时，可用日期加来源和主题；照片按当天的识别记录返回候选，请核对描述。",
        parameters=SearchMemoryArgs,
        handler=handler,
        owner_only=True,
    )
