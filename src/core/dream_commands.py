import asyncio
from contextlib import closing
from datetime import date, datetime, timezone
import json
from pathlib import Path
import sqlite3

from src.core.dreams import DREAM_LABEL
from src.core.metrics import SHANGHAI, utc_text


DREAM_USAGE = '用法：/dream [YYYY-MM-DD]，默认查看上海时间今天的梦。'


def is_dream_command(command: str) -> bool:
    return bool(command.split()) and command.split(maxsplit=1)[0] == '/dream'


class DreamCommands:
    def __init__(self, db_path: Path | str, owner_id: str, *, clock=None):
        self.db_path = Path(db_path)
        self.owner_id = str(owner_id).strip()
        if not self.owner_id:
            raise ValueError('owner_id must be nonempty')
        self.clock = clock if clock is not None else lambda: datetime.now(timezone.utc)

    def _read(self, day: date) -> str:
        with closing(sqlite3.connect(self.db_path.resolve().as_uri() + '?mode=ro', uri=True)) as con:
            row = con.execute(
                'SELECT d.content,d.source_event_ids FROM dreams d JOIN users u ON u.id=d.user_id '
                'WHERE u.qq=? AND d.date=?', (self.owner_id, day.isoformat()),
            ).fetchone()
        if row is None:
            return f'{day.isoformat()} 暂无梦记录。'
        content, raw_ids = row
        content = content.removeprefix(DREAM_LABEL + '\n')
        sources = '、'.join(str(item) for item in json.loads(raw_ids)) if raw_ids is not None else '未记录（历史数据，无法核验）'
        return f'{day.isoformat()} {DREAM_LABEL}\n{content}\n来源事件：{sources}'

    async def execute(self, command: str) -> str:
        if not is_dream_command(command):
            raise ValueError('unsupported dream command')
        current = self.clock()
        utc_text(current)
        today = current.astimezone(SHANGHAI).date()
        parts = command.split()
        if len(parts) > 2:
            return DREAM_USAGE
        day = today
        if len(parts) == 2:
            try:
                day = date.fromisoformat(parts[1])
            except ValueError:
                return DREAM_USAGE
            if day.isoformat() != parts[1]:
                return DREAM_USAGE
        if day > today:
            return '不能查看未来日期的梦记录。'
        return await asyncio.to_thread(self._read, day)
