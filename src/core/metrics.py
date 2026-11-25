"""Daily counters and durable command receipts on an owned transaction."""

from datetime import datetime, timedelta, timezone
import json
import sqlite3


SHANGHAI = timezone(timedelta(hours=8), "Asia/Shanghai")


def utc_text(ts: datetime) -> str:
    if ts.tzinfo is None or ts.utcoffset() is None:
        raise ValueError("timestamp must include a timezone")
    return ts.astimezone(timezone.utc).isoformat(timespec="microseconds").replace("+00:00", "Z")


def day_window(ts: datetime) -> tuple[str, str, str]:
    utc_text(ts)
    start = ts.astimezone(SHANGHAI).replace(hour=0, minute=0, second=0, microsecond=0)
    return start.date().isoformat(), utc_text(start), utc_text(start + timedelta(days=1))


class MetricsStore:
    """Caller owns the connection and transaction; this class never commits."""

    def __init__(self, con: sqlite3.Connection):
        self.con = con

    @staticmethod
    def _command_key(channel: str, message_id: str) -> str:
        return "metrics_command:" + json.dumps([channel, message_id], separators=(",", ":"))

    def command_seen(self, channel: str, message_id: str) -> bool:
        return self.con.execute(
            "SELECT 1 FROM agent_state WHERE key=? LIMIT 1",
            (self._command_key(channel, message_id),),
        ).fetchone() is not None

    def refresh_messages(self, user_id: str, ts: datetime) -> None:
        """Replace message counts from saved rows; repeated refreshes are harmless."""
        day, lower, upper = day_window(ts)
        self.con.execute(
            "INSERT INTO daily_metrics(date,user_id,user_messages,bot_messages) "
            "SELECT ?,u.id,COALESCE(SUM(m.role='user'),0),COALESCE(SUM(m.role='assistant'),0) "
            "FROM users u LEFT JOIN messages m ON m.user_id=u.id AND m.ts>=? AND m.ts<? "
            "WHERE u.qq=? GROUP BY u.id "
            "ON CONFLICT(date,user_id) DO UPDATE SET "
            "user_messages=excluded.user_messages,bot_messages=excluded.bot_messages",
            (day, lower, upper, user_id),
        )

    def record_command(self, user_id: str, channel: str, message_id: str, ts: datetime) -> bool:
        """Called under BEGIN IMMEDIATE so duplicate checks and writes are serialized."""
        timestamp = utc_text(ts)
        if self.command_seen(channel, message_id):
            return False
        self.con.execute(
            "INSERT INTO users(qq,created_at) VALUES (?,?) ON CONFLICT(qq) DO NOTHING",
            (user_id, timestamp),
        )
        day = day_window(ts)[0]
        self.con.execute(
            "INSERT INTO agent_state(user_id,key,value,updated_at) "
            "SELECT id,?,?,? FROM users WHERE qq=?",
            (self._command_key(channel, message_id), day, timestamp, user_id),
        )
        self.refresh_messages(user_id, ts)
        self.con.execute(
            "INSERT INTO daily_metrics(date,user_id,commands) SELECT ?,id,1 FROM users WHERE qq=? "
            "ON CONFLICT(date,user_id) DO UPDATE SET commands=daily_metrics.commands+1",
            (day, user_id),
        )
        return True
