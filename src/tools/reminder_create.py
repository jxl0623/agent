"""Owner-only reminder creation tool; delivery is handled separately."""

from datetime import datetime

from pydantic import BaseModel, ConfigDict, Field, field_validator

from src.core.metrics import utc_text
from src.core.reminders import ReminderService
from src.tools.contracts import ToolContext, ToolResult, ToolSpec


class ReminderCreateArgs(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)

    content: str = Field(min_length=1, max_length=500)
    due_at: datetime

    @field_validator("content", mode="before")
    @classmethod
    def normalize_content(cls, value):
        if isinstance(value, str):
            value = value.strip()
            if not value:
                raise ValueError("content must not be empty")
        return value

    @field_validator("due_at", mode="before")
    @classmethod
    def parse_aware_datetime(cls, value):
        if isinstance(value, str):
            try:
                value = datetime.fromisoformat(
                    value[:-1] + "+00:00" if value.endswith("Z") else value
                )
            except ValueError:
                raise ValueError("due_at must be an ISO datetime") from None
        if isinstance(value, datetime) and (value.tzinfo is None or value.utcoffset() is None):
            raise ValueError("due_at must include a timezone")
        return value


def build_spec(service: ReminderService) -> ToolSpec:
    async def handler(context: ToolContext, arguments: ReminderCreateArgs) -> ToolResult:
        try:
            due_text = utc_text(arguments.due_at)
            if context.dry_run:
                return ToolResult(f"提醒预览：计划时间 {due_text}。")
            reminder_id, _created = service.create(
                context.user_id,
                arguments.content,
                arguments.due_at,
                context.now,
            )
        except ValueError:
            return ToolResult("提醒未创建：内容或时间无效。")
        return ToolResult(f"提醒已创建，id={reminder_id}，时间={due_text}。")

    return ToolSpec(
        name="reminder_create",
        description="创建一条提醒。due_at 使用带时区的 ISO 8601，例如 2026-12-25T15:00:00+08:00；当前北京时间见系统上下文。",
        parameters=ReminderCreateArgs,
        handler=handler,
        owner_only=True,
    )
