from datetime import date, datetime, timedelta
import sqlite3

from src.core.metrics import SHANGHAI, utc_text


class EventStore:
    """The caller owns the connection and transaction."""

    def __init__(self, con: sqlite3.Connection):
        self.con = con

    def record_event(self, user_id: str, type: str, content: str, occurred_at: datetime,
                     source_type: str, source_id: int | None, importance: float = 0.5,
                     dedupe_key: str | None = None) -> int:
        if occurred_at.utcoffset() != timedelta(0):
            raise ValueError('occurred_at must be UTC aware')
        user_id = str(user_id).strip()
        if not user_id or not type.strip() or not content.strip() or not source_type.strip():
            raise ValueError('user_id, type, content and source_type are required')
        if dedupe_key is None:
            if source_id is None:
                raise ValueError('dedupe_key is required without source_id')
            dedupe_key = f'{source_type}:{source_id}:{type}'
        if not isinstance(dedupe_key, str) or not dedupe_key.strip():
            raise ValueError('dedupe_key must be nonempty')
        timestamp = utc_text(occurred_at)
        day = occurred_at.astimezone(SHANGHAI).date().isoformat()
        self.con.execute('INSERT INTO users(qq,created_at) VALUES (?,?) ON CONFLICT(qq) DO NOTHING',
                         (user_id, timestamp))
        uid = self.con.execute('SELECT id FROM users WHERE qq=?', (user_id,)).fetchone()[0]
        self.con.execute(
            'INSERT INTO daily_events(user_id,date,type,content,importance,source_type,source_id,ts,dedupe_key) '
            'VALUES (?,?,?,?,?,?,?,?,?) ON CONFLICT(user_id,dedupe_key) DO NOTHING',
            (uid, day, type, content, importance, source_type, source_id, timestamp, dedupe_key),
        )
        return self.con.execute('SELECT id FROM daily_events WHERE user_id=? AND dedupe_key=?',
                                (uid, dedupe_key)).fetchone()[0]

    def for_date(self, user_id: str, day: date) -> list[sqlite3.Row]:
        return self.con.execute(
            'SELECT e.* FROM daily_events e JOIN users u ON u.id=e.user_id '
            'WHERE u.qq=? AND e.date=? ORDER BY e.ts,e.id',
            (str(user_id), day.isoformat()),
        ).fetchall()
