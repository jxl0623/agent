"""Owner status summaries; no model calls, writes, or future job execution."""

import sqlite3
from collections.abc import Callable
from dataclasses import dataclass
from datetime import date, datetime, timedelta, timezone
from pathlib import Path


# Shanghai calendar day, without requiring a local tzdata installation.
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
    today_llm_calls: int = 0
    today_prompt_tokens: int = 0
    today_completion_tokens: int = 0
    outbox_pending: int = 0
    outbox_sending: int = 0
    outbox_failed: int = 0
    failed_jobs_24h: int = 0
    running_jobs: int = 0
    latest_backup_date: date | None = None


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
        # UTC text comparisons preserve the microsecond boundary without SQLite rounding.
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
            usage = con.execute(
                "SELECT COUNT(*),COALESCE(SUM(COALESCE(prompt_tokens,0)),0),"
                "COALESCE(SUM(COALESCE(completion_tokens,0)),0) FROM llm_usage WHERE date=?",
                (start.date().isoformat(),),
            ).fetchone()
            outbox = dict(con.execute(
                "SELECT status,COUNT(*) FROM outbox WHERE status IN ('pending','sending','failed') "
                "GROUP BY status"
            ).fetchall())
            jobs = con.execute(
                "SELECT COALESCE(SUM(status='failed' AND started_at>=?),0),"
                "COALESCE(SUM(status='running'),0) FROM job_runs",
                (_utc_text(now.astimezone(timezone.utc) - timedelta(hours=24)),),
            ).fetchone()
            backup = con.execute(
                "SELECT MAX(run_date) FROM job_runs WHERE job='daily_backup' AND status='success'"
            ).fetchone()
        finally:
            con.close()
        last = datetime.fromisoformat(row[1]) if row[1] else None
        latest_backup = date.fromisoformat(backup[0]) if backup and backup[0] else None
        return StatusSnapshot(
            row[0], last, start.date(), row[2], row[3], commands[0] if commands else 0,
            usage[0], usage[1], usage[2], outbox.get('pending', 0),
            outbox.get('sending', 0), outbox.get('failed', 0), jobs[0], jobs[1],
            latest_backup,
        )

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
            f"今日 LLM：调用 {status.today_llm_calls} 次，提示 {status.today_prompt_tokens} / "
            f"补全 {status.today_completion_tokens} tokens\n"
            f"outbox 队列：待发 {status.outbox_pending} / 发送中 {status.outbox_sending} / "
            f"失败 {status.outbox_failed}\n"
            f"任务（近 24 小时）：失败 {status.failed_jobs_24h} / 运行中 {status.running_jobs}\n"
            f"最近备份：{status.latest_backup_date.isoformat() if status.latest_backup_date else '暂无'}\n"
            f"{runtime}"
        )
