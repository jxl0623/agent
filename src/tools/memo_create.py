"""Owner-only memo creation tool."""

from pydantic import BaseModel, ConfigDict, Field, field_validator

from src.core.memos import MemoStore
from src.tools.contracts import ToolContext, ToolResult, ToolSpec


class MemoCreateArgs(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)

    content: str = Field(min_length=1, max_length=500)

    @field_validator("content", mode="before")
    @classmethod
    def normalize_content(cls, value):
        if isinstance(value, str):
            value = value.strip()
            if not value:
                raise ValueError("content must not be empty")
        return value


def build_spec(store: MemoStore) -> ToolSpec:
    async def handler(context: ToolContext, arguments: MemoCreateArgs) -> ToolResult:
        if context.dry_run:
            return ToolResult("备忘预览：将创建一条备忘。")
        memo_id = store.add(context.user_id, arguments.content, context.now)
        return ToolResult(f"备忘已记录，id={memo_id}。")

    return ToolSpec(
        name="memo_create",
        description="创建一条备忘",
        parameters=MemoCreateArgs,
        handler=handler,
        owner_only=True,
    )
