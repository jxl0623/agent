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
        hits = service.search_memory(context.user_id, arguments.query, arguments.limit)
        if not hits:
            return ToolResult("没有找到相关记忆。")
        lines = [
            f"{hit.source} | role={hit.role} | time={_format_time(hit.occurred_at)} | {hit.content}"
            for hit in hits
        ]
        return ToolResult("\n".join(lines))

    return ToolSpec(
        name="search_memory",
        description="检索以前对话记忆",
        parameters=SearchMemoryArgs,
        handler=handler,
        owner_only=True,
    )
