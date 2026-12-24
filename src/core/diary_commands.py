import asyncio
from contextlib import closing
from datetime import date, datetime, timezone
import json
from pathlib import Path
import sqlite3

from src.core.metrics import SHANGHAI, utc_text


DIARY_USAGE = '用法：/diary [YYYY-MM-DD]，默认查看上海时间今天的日记。'


def is_diary_command(command: str) -> bool:
    return bool(command.split()) and command.split(maxsplit=1)[0] == '/diary'


def read_diary_record(db_path: Path | str, owner_id: str, day: date) -> tuple | None:
    with closing(sqlite3.connect(Path(db_path).resolve().as_uri() + '?mode=ro', uri=True)) as con:
        return con.execute(
            'SELECT d.content,d.source_event_ids,d.mood FROM diaries d JOIN users u ON u.id=d.user_id '
            'WHERE u.qq=? AND d.date=?', (owner_id, day.isoformat()),
        ).fetchone()


class DiaryCommands:
    def __init__(self, db_path: Path | str, owner_id: str, *, clock=None):
        self.db_path = Path(db_path)
        self.owner_id = str(owner_id).strip()
        if not self.owner_id:
            raise ValueError('owner_id must be nonempty')
        self.clock = clock if clock is not None else lambda: datetime.now(timezone.utc)

    def _read(self, day: date) -> str:
        row = read_diary_record(self.db_path, self.owner_id, day)
        if row is None:
            return f'{day.isoformat()} 暂无日记记录。'
        content, raw_ids, mood = row
        mood_line = f'心情：{mood}\n' if mood else ''
        ids = json.loads(raw_ids) if raw_ids else []
        sources = '、'.join(str(item) for item in ids) if ids else '未记录（历史数据，无法核验）'
        return f'{day.isoformat()} 日记\n{mood_line}{content}\n来源事件：{sources}'

    async def execute(self, command: str) -> str:
        if not is_diary_command(command):
            raise ValueError('unsupported diary command')
        current = self.clock()
        utc_text(current)
        today = current.astimezone(SHANGHAI).date()
        parts = command.split()
        if len(parts) > 2:
            return DIARY_USAGE
        day = today
        if len(parts) == 2:
            try:
                day = date.fromisoformat(parts[1])
            except ValueError:
                return DIARY_USAGE
            if day.isoformat() != parts[1]:
                return DIARY_USAGE
        if day > today:
            return '不能查看未来日期的日记记录。'
        return await asyncio.to_thread(self._read, day)
