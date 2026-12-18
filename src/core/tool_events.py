from contextlib import closing
from datetime import timezone
from pathlib import Path

from loguru import logger
from pydantic import BaseModel

from src.core.events import EventStore
from src.core.metrics import SHANGHAI
from src.storage.db import connect
from src.tools import ToolContext


_EMPTY_NEWS = "没有找到符合条件的新闻，可以稍后再试或使用 /news 触发抓取。"
_MARKER = "…[已截断]"


class ToolEventRecorder:
    def __init__(self, db_path: Path | str):
        self.db_path = Path(db_path)

    def record(
        self, audit_id: int, tool_name: str, arguments: BaseModel,
        result: str, context: ToolContext,
    ) -> int | None:
        try:
            if context.dry_run or not result.strip():
                return None
            if tool_name == "memo_create" and result.startswith("备忘已记录"):
                content = f"记录备忘：{arguments.content}"
            elif tool_name == "reminder_create" and result.startswith("提醒已创建"):
                due = arguments.due_at.astimezone(SHANGHAI).strftime("%Y-%m-%d %H:%M")
                content = f"设置提醒：{arguments.content}（{due}）"
            elif tool_name == "summarize_url" and not result.startswith("无法总结这个链接"):
                content = f"总结链接：{result}"
            elif tool_name == "get_news" and result != _EMPTY_NEWS:
                content = f"查询新闻：{result}"
            else:
                return None
            if context.now.utcoffset() is None:
                raise ValueError("occurred_at must be aware")
            if len(content) > 500:
                content = content[:500 - len(_MARKER)] + _MARKER
            with closing(connect(self.db_path)) as con, con:
                return EventStore(con).record_event(
                    context.user_id, "tool", content,
                    context.now.astimezone(timezone.utc), "tool_call", audit_id,
                    importance=0.5, dedupe_key=f"tool_call:{audit_id}",
                )
        except Exception as exc:
            logger.warning("[工具事件失败] error_type={}", type(exc).__name__)
            return None
