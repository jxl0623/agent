"""Owner status summaries; no model calls, writes, or future job execution."""

import sqlite3
from collections.abc import Callable
from dataclasses import dataclass
from datetime import date, datetime, timedelta, timezone
from pathlib import Path


# M1 reports the current Shanghai calendar day (UTC+08:00); no tzdata dependency.
SHANGHAI = timezone(timedelta(hours=8), "Asia/Shanghai")


def _now() -> datetime:
    return datetime.now(timezone.utc)


def _utc_text(value: datetime) -> str:
    return value.astimezone(timezone.utc).isoformat(timespec="microseconds").replace("+00:00", "Z")


@dataclass(frozen=True)
class StatusSnapshot:
    total_messages: int
    last_conversation_at: datetime | None
    local_date: date
    today_user_messages: int
    today_bot_messages: int
    today_commands: int


class StatusService:
    def __init__(self, db_path: Path, clock: Callable[[], datetime] = _now, *, runtime_status: Callable[[], str] | None = None):
        self.db_path = Path(db_path)
        self.clock = clock
        self.runtime_status = runtime_status

    def snapshot(self, user_id: str) -> StatusSnapshot:
        now = self.clock()
        if now.tzinfo is None or now.utcoffset() is None:
            raise ValueError("clock must include a timezone")
        start = now.astimezone(SHANGHAI).replace(hour=0, minute=0, second=0, microsecond=0)
        # Stored timestamps are UTC ISO strings, including microseconds. Text comparisons
        # preserve the midnight boundary without SQLite's millisecond date rounding.
        lower, upper = _utc_text(start), _utc_text(start + timedelta(days=1))
        con = sqlite3.connect(self.db_path.resolve().as_uri() + "?mode=ro", uri=True)
        try:
            row = con.execute(
                "SELECT COUNT(*), MAX(CASE WHEN m.role IN ('user', 'assistant') THEN m.ts END), "
                "COALESCE(SUM(m.role='user' AND m.ts>=? AND m.ts<?), 0), "
                "COALESCE(SUM(m.role='assistant' AND m.ts>=? AND m.ts<?), 0) "
                "FROM messages m JOIN users u ON u.id=m.user_id WHERE u.qq=?",
                (lower, upper, lower, upper, str(user_id)),
            ).fetchone()
            commands = con.execute(
                "SELECT d.commands FROM daily_metrics d JOIN users u ON u.id=d.user_id "
                "WHERE u.qq=? AND d.date=?", (str(user_id), start.date().isoformat()),
            ).fetchone()
        finally:
            con.close()
        last = datetime.fromisoformat(row[1]) if row[1] else None
        return StatusSnapshot(row[0], last, start.date(), row[2], row[3], commands[0] if commands else 0)

    def render(self, user_id: str) -> str:
        status = self.snapshot(user_id)
        last = (status.last_conversation_at.astimezone(SHANGHAI).strftime("%Y-%m-%d %H:%M:%S")
                + "（Asia/Shanghai）") if status.last_conversation_at else "暂无"
        runtime = self.runtime_status() if self.runtime_status else "业务调度：未启用\noutbox：未启用"
        return (
            "🤖 运行状态\n"
            f"消息总数：{status.total_messages}（本地保存，含清空前历史）\n"
            f"最后对话：{last}\n"
            f"今日（{status.local_date}，Asia/Shanghai）：用户 {status.today_user_messages} 条，"
            f"助手 {status.today_bot_messages} 条\n"
            f"今日命令计数：{status.today_commands}\n"
            f"{runtime}"
        )
