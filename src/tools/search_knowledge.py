"""Owner-only knowledge note search tool."""

from datetime import timezone, timedelta

from pydantic import BaseModel, ConfigDict, Field, field_validator

from src.core.retrieval import SearchService
from src.tools.contracts import ToolContext, ToolResult, ToolSpec

_SHANGHAI = timezone(timedelta(hours=8), "Asia/Shanghai")


class SearchKnowledgeArgs(BaseModel):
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
    async def handler(context: ToolContext, arguments: SearchKnowledgeArgs) -> ToolResult:
        hits = await service.search_knowledge_hybrid(context.user_id, arguments.query, arguments.limit, now=context.now)
        if not hits:
            return ToolResult("没有找到相关知识笔记。")
        lines = []
        for hit in hits:
            topic = hit.topic or "未分类"
            origin = []
            if hit.source_type is not None:
                origin.append(f"source_type={hit.source_type}")
            if hit.source_id is not None:
                origin.append(f"source_id={hit.source_id}")
            source = " | " + " | ".join(origin) if origin else ""
            lines.append(
                f"{hit.source} | topic={topic}{source} | "
                f"time={_format_time(hit.created_at)} | {hit.content}"
            )
        return ToolResult("\n".join(lines))

    return ToolSpec(
        name="search_knowledge",
        description="检索知识笔记",
        parameters=SearchKnowledgeArgs,
        handler=handler,
        owner_only=True,
    )
