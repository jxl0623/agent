import asyncio
from datetime import date
from pathlib import Path

from pydantic import BaseModel, ConfigDict

from src.core.diary_commands import read_diary_record
from src.core.metrics import SHANGHAI
from src.tools.contracts import ToolContext, ToolResult, ToolSpec


class ReadDiaryArgs(BaseModel):
    model_config = ConfigDict(extra='forbid', strict=True)
    date: str | None = None


def build_spec(db_path: Path | str) -> ToolSpec:
    path = Path(db_path)

    def read(user_id: str, day: date) -> str:
        row = read_diary_record(path, user_id, day)
        if row is None:
            return f'{day.isoformat()} 暂无日记记录。'
        content, _, mood = row
        mood_line = f'心情：{mood}\n' if mood else ''
        return f'{day.isoformat()} 日记\n{mood_line}{content}'

    async def handler(context: ToolContext, arguments: ReadDiaryArgs) -> ToolResult:
        today = context.now.astimezone(SHANGHAI).date()
        day = today
        if arguments.date is not None:
            try:
                day = date.fromisoformat(arguments.date)
            except ValueError:
                return ToolResult('日期格式应为 YYYY-MM-DD。')
            if day.isoformat() != arguments.date:
                return ToolResult('日期格式应为 YYYY-MM-DD。')
        if day > today:
            return ToolResult('不能查看未来日期的日记记录。')
        return ToolResult(await asyncio.to_thread(read, context.user_id, day))

    return ToolSpec(
        name='read_diary',
        description='仅在主人当面要求查看某天或今天的日记时使用；日记是私密记录。只读，不生成日记。',
        parameters=ReadDiaryArgs, handler=handler, owner_only=True,
    )
