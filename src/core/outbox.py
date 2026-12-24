import asyncio
from collections.abc import Awaitable, Callable
from contextlib import closing
from dataclasses import dataclass
from datetime import datetime, time, timedelta, timezone
import json
from pathlib import Path
import sqlite3

from src.core.events import EventStore
from src.core.metrics import SHANGHAI, MetricsStore, day_window, utc_text
from src.storage.db import connect


SOCIAL_KINDS = frozenset({'morning_news', 'bedtime_review', 'share', 'proactive_chat', 'reading_share'})
DAILY_WINDOWS = {'bedtime_review': (22, 23, 30)}
MAX_ATTEMPTS = 3
STALE_SENDING_SECONDS = 300


@dataclass(frozen=True)
class OutboxPolicy:
    social_daily_cap: int = 3
    reminder_daily_cap: int = 20
    reminder_allow_quiet_hours: bool = True
    reminder_grace_minutes: int = 30
    morning_start: time = time(8)
    morning_end: time = time(9, 30)
    reading_share_weekly_cap: int = 2

    def __post_init__(self):
        if type(self.reading_share_weekly_cap) is not int or not 0 <= self.reading_share_weekly_cap <= 7:
            raise ValueError('reading_share_weekly_cap must be an integer between 0 and 7')
        if (not isinstance(self.morning_start, time) or not isinstance(self.morning_end, time)
                or self.morning_start.tzinfo is not None or self.morning_end.tzinfo is not None
                or self.morning_start >= self.morning_end):
            raise ValueError('morning window must use local times with start < end')
        if self.morning_start < time(8):
            raise ValueError('morning_start must be at or after 08:00')
        if not 0 <= self.social_daily_cap <= 4:
            raise ValueError('social_daily_cap must be between 0 and 4')
        if self.reminder_daily_cap < 0 or self.reminder_grace_minutes <= 0:
            raise ValueError('reminder cap must be nonnegative and grace must be positive')


def _reading_share_sent_at(value):
    try:
        at = datetime.fromisoformat(value)
        utc_text(at)
        return at.astimezone(timezone.utc)
    except (ValueError, TypeError):
        return None


def count_reading_shares(con: sqlite3.Connection, user_id: int, now: datetime) -> int:
    utc_text(now)
    now = now.astimezone(timezone.utc)
    cutoff = now - timedelta(days=7)
    rows = con.execute(
        "SELECT sent_at FROM outbox WHERE user_id=? AND kind='reading_share' AND status='sent'",
        (user_id,),
    )
    return sum(at is not None and cutoff < at <= now
               for at in (_reading_share_sent_at(row[0]) for row in rows))


def reminder_key(reminder_id: str, due_at: datetime) -> str:
    if not str(reminder_id).strip():
        raise ValueError('reminder_id must not be empty')
    return json.dumps([str(reminder_id), utc_text(due_at)], separators=(',', ':'))


class OutboxService:
    def __init__(
        self, db_path: Path | str,
        send_text: Callable[[str, str], Awaitable[None]],
        *, policy: OutboxPolicy | None = None,
        clock: Callable[[], datetime] | None = None,
    ):
        self.db_path = Path(db_path)
        self.send_text = send_text
        self.policy = policy if policy is not None else OutboxPolicy()
        self.clock = clock if clock is not None else lambda: datetime.now(timezone.utc)

    def _effective_due(self, kind: str, due: datetime) -> datetime:
        local = due.astimezone(SHANGHAI)
        if kind == 'reminder' and not self.policy.reminder_allow_quiet_hours and local.hour < 8:
            return local.replace(hour=8, minute=0, second=0, microsecond=0)
        return due

    def enqueue(self, user_id: str, kind: str, payload: dict, due_at: datetime, idem_key: str) -> int:
        utc_text(due_at)
        user_id = str(user_id).strip()
        if not user_id or kind not in SOCIAL_KINDS | {'reminder'}:
            raise ValueError('user_id and supported kind are required')
        if not isinstance(idem_key, str) or not idem_key.strip():
            raise ValueError('idem_key must not be empty')
        if not isinstance(payload, dict) or not isinstance(payload.get('text'), str) or not payload['text'].strip():
            raise ValueError('payload.text must be a nonempty string')
        if kind in {'morning_news', 'bedtime_review'} and idem_key != due_at.astimezone(SHANGHAI).date().isoformat():
            raise ValueError('daily idem_key must be the Shanghai run_date')
        if kind == 'reminder':
            if payload.get('reminder_id') is None or idem_key != reminder_key(payload['reminder_id'], due_at):
                raise ValueError('reminder idem_key must contain reminder_id and original due_at')
        serialized = json.dumps(payload, ensure_ascii=False)
        due = utc_text(self._effective_due(kind, due_at))
        with closing(connect(self.db_path)) as con, con:
            con.execute('BEGIN IMMEDIATE')
            con.execute(
                'INSERT INTO users(qq,created_at) VALUES (?,?) ON CONFLICT(qq) DO NOTHING',
                (user_id, utc_text(self.clock())),
            )
            uid = con.execute('SELECT id FROM users WHERE qq=?', (user_id,)).fetchone()[0]
            con.execute(
                'INSERT INTO outbox(user_id,kind,payload,due_at,status,idem_key) '
                "VALUES (?,?,?,?,'pending',?) ON CONFLICT(user_id,kind,idem_key) DO NOTHING",
                (uid, kind, serialized, due, idem_key),
            )
            return con.execute(
                'SELECT id FROM outbox WHERE user_id=? AND kind=? AND idem_key=?',
                (uid, kind, idem_key),
            ).fetchone()[0]

    def cancel(self, user_id: str, kind: str, idem_key: str) -> bool:
        with closing(connect(self.db_path)) as con, con:
            con.execute('BEGIN IMMEDIATE')
            result = con.execute(
                "UPDATE outbox SET status='cancelled',sending_since=NULL WHERE "
                "user_id=(SELECT id FROM users WHERE qq=?) AND kind=? AND idem_key=? "
                "AND status IN ('pending','failed')",
                (str(user_id).strip(), kind, idem_key),
            )
            return result.rowcount == 1

    def get_status(self, user_id: str, kind: str, idem_key: str) -> str | None:
        with closing(connect(self.db_path)) as con:
            row = con.execute(
                "SELECT status FROM outbox WHERE user_id=(SELECT id FROM users WHERE qq=?) "
                "AND kind=? AND idem_key=?",
                (str(user_id).strip(), kind, idem_key),
            ).fetchone()
            return row[0] if row is not None else None

    def _sync_reminder(
        self,
        con: sqlite3.Connection,
        row: sqlite3.Row,
        status: str,
        now: datetime | None = None,
    ) -> None:
        if row['kind'] != 'reminder' or status not in {'sent', 'missed', 'skipped'}:
            return
        try:
            payload = json.loads(row['payload'])
        except (json.JSONDecodeError, TypeError, UnicodeDecodeError):
            return
        if not isinstance(payload, dict):
            return
        reminder_id = payload.get('reminder_id')
        if isinstance(reminder_id, bool):
            return
        if isinstance(reminder_id, str):
            if not reminder_id.isdecimal():
                return
            reminder_id = int(reminder_id)
        if not isinstance(reminder_id, int) or reminder_id < 1:
            return
        timestamp = utc_text(now if now is not None else self.clock())
        if status == 'sent':
            con.execute(
                "UPDATE reminders SET status='sent',sent_at=?,updated_at=? "
                "WHERE id=? AND user_id=? AND status='pending'",
                (timestamp, timestamp, reminder_id, row['user_id']),
            )
        elif status in {'missed', 'skipped'}:
            con.execute(
                "UPDATE reminders SET status='missed',updated_at=? "
                "WHERE id=? AND user_id=? AND status='pending'",
                (timestamp, reminder_id, row['user_id']),
            )
    def _decision(self, con: sqlite3.Connection, row: sqlite3.Row, now: datetime) -> str:
        due = datetime.fromisoformat(row['due_at'])
        local_due, local_now = due.astimezone(SHANGHAI), now.astimezone(SHANGHAI)
        kind = row['kind']
        if kind in SOCIAL_KINDS and local_due.hour < 8:
            return 'skipped'
        if kind == 'morning_news' or kind in DAILY_WINDOWS:
            if kind == 'morning_news':
                start = datetime.combine(local_due.date(), self.policy.morning_start, SHANGHAI)
                end = datetime.combine(local_due.date(), self.policy.morning_end, SHANGHAI)
            else:
                start_hour, end_hour, end_minute = DAILY_WINDOWS[kind]
                start = local_due.replace(hour=start_hour, minute=0, second=0, microsecond=0)
                end = local_due.replace(hour=end_hour, minute=end_minute, second=0, microsecond=0)
            if local_now > end:
                return 'missed'
            if local_now < start:
                return 'pending'
        if kind == 'reminder' and now > due + timedelta(minutes=self.policy.reminder_grace_minutes):
            return 'missed'
        if kind in SOCIAL_KINDS and local_now.hour < 8:
            return 'skipped'
        if kind == 'reading_share' and (self.policy.reading_share_weekly_cap == 0
                or count_reading_shares(con, row['user_id'], now) >= self.policy.reading_share_weekly_cap):
            return 'skipped'
        _, lower, upper = day_window(now)
        sent = con.execute(
            "SELECT kind,sent_at FROM outbox WHERE user_id=? AND status='sent'",
            (row['user_id'],),
        ).fetchall()
        sent = [item for item in sent if item['kind'] != 'reading_share'
                or ((at := _reading_share_sent_at(item['sent_at'])) is not None and at <= now)]
        kinds = {'reminder'} if kind == 'reminder' else SOCIAL_KINDS
        relevant = [item for item in sent if item['kind'] in kinds]
        today = sum(lower <= utc_text(datetime.fromisoformat(item['sent_at'])) < upper for item in relevant)
        cap = self.policy.reminder_daily_cap if kind == 'reminder' else self.policy.social_daily_cap
        if today >= cap:
            return 'skipped'
        if kind in SOCIAL_KINDS and relevant:
            last = max(datetime.fromisoformat(item['sent_at']) for item in relevant)
            if now - last < timedelta(minutes=90):
                return 'skipped'
        return 'sending'

    def _claim(self, item_id: int, now: datetime) -> sqlite3.Row | None:
        with closing(connect(self.db_path)) as con, con:
            con.execute('BEGIN IMMEDIATE')
            row = con.execute(
                'SELECT o.*,u.qq FROM outbox o JOIN users u ON u.id=o.user_id WHERE o.id=?',
                (item_id,),
            ).fetchone()
            if row['status'] not in {'pending', 'failed'} or row['attempts'] >= MAX_ATTEMPTS:
                return None
            due = datetime.fromisoformat(row['due_at'])
            effective = self._effective_due(row['kind'], due)
            if effective != due:
                con.execute('UPDATE outbox SET due_at=? WHERE id=?', (utc_text(effective), item_id))
                row = con.execute(
                    'SELECT o.*,u.qq FROM outbox o JOIN users u ON u.id=o.user_id WHERE o.id=?',
                    (item_id,),
                ).fetchone()
            if effective > now:
                return None
            if (row['kind'] == 'reminder' and not self.policy.reminder_allow_quiet_hours
                    and now.astimezone(SHANGHAI).hour < 8
                    and now <= effective + timedelta(minutes=self.policy.reminder_grace_minutes)):
                next_due = now.astimezone(SHANGHAI).replace(hour=8, minute=0, second=0, microsecond=0)
                con.execute('UPDATE outbox SET due_at=? WHERE id=?', (utc_text(next_due), item_id))
                return None
            # Serialize per user across processes without holding a transaction during HTTP.
            if con.execute("SELECT 1 FROM outbox WHERE user_id=? AND status='sending'", (row['user_id'],)).fetchone():
                return None
            status = self._decision(con, row, now)
            con.execute(
                'UPDATE outbox SET status=?,attempts=attempts+?,sending_since=? WHERE id=?',
                (
                    status, int(status == 'sending'),
                    utc_text(now) if status == 'sending' else None, item_id,
                ),
            )
            if status in {'missed', 'skipped'}:
                self._sync_reminder(con, row, status, now)
            return row if status == 'sending' else None

    def _sent(self, row: sqlite3.Row, now: datetime) -> None:
        with closing(connect(self.db_path)) as con, con:
            con.execute('BEGIN IMMEDIATE')
            updated = con.execute(
                "UPDATE outbox SET status='sent',sent_at=?,last_error=NULL,sending_since=NULL "
                "WHERE id=? AND status='sending'",
                (utc_text(now), row['id']),
            )
            if updated.rowcount != 1:
                raise RuntimeError('outbox claim changed before delivery acknowledgement')
            con.execute(
                "INSERT INTO messages(user_id,role,content,channel,ts,meta,channel_message_id) "
                "VALUES (?,'assistant',?,'outbox',?,?,?)",
                (row['user_id'], json.loads(row['payload'])['text'], utc_text(now),
                 json.dumps({'outbox_id': row['id'], 'kind': row['kind']}), str(row['id'])),
            )
            MetricsStore(con).refresh_messages(row['qq'], now)
            self._sync_reminder(con, row, 'sent', now)
            if row['kind'] == 'morning_news':
                for news_id in json.loads(row['payload']).get('news_ids', []):
                    news = con.execute('UPDATE news_items SET pushed_at=? WHERE id=? RETURNING title,summary',
                                       (utc_text(now), news_id)).fetchone()
                    if news is None:
                        raise ValueError('morning news source does not exist')
                    EventStore(con).record_event(
                        row['qq'], 'news', news['title'] + '\n' + news['summary'],
                        now.astimezone(timezone.utc), 'news', news_id,
                        dedupe_key=f"outbox:{row['id']}:news:{news_id}",
                    )
            if row['kind'] in SOCIAL_KINDS:
                day, _, _ = day_window(now)
                con.execute(
                    'INSERT INTO daily_metrics(date,user_id,proactive_sent) VALUES (?,?,1) '
                    'ON CONFLICT(date,user_id) DO UPDATE SET proactive_sent=proactive_sent+1',
                    (day, row['user_id']),
                )

    def _ready_ids(self) -> list[int]:
        with closing(connect(self.db_path)) as con:
            return [row[0] for row in con.execute(
                "SELECT id FROM outbox WHERE status IN ('pending','failed') AND attempts<? ORDER BY due_at,id",
                (MAX_ATTEMPTS,),
            )]

    def _failed(self, item_id: int, error: str) -> None:
        with closing(connect(self.db_path)) as con, con:
            con.execute(
                "UPDATE outbox SET status='failed',last_error=?,sending_since=NULL "
                "WHERE id=? AND status='sending'",
                (error, item_id),
            )

    def _recover_stale_sending(self, now: datetime) -> int:
        utc_text(now)
        threshold = timedelta(seconds=STALE_SENDING_SECONDS)
        with closing(connect(self.db_path)) as con, con:
            con.execute('BEGIN IMMEDIATE')
            stale = []
            for row in con.execute(
                "SELECT o.*,u.qq FROM outbox o JOIN users u ON u.id=o.user_id "
                "WHERE o.status='sending' ORDER BY o.id"
            ):
                value = row['sending_since']
                try:
                    since = datetime.fromisoformat(value) if value else None
                except (TypeError, ValueError):
                    since = None
                if since is None or since.utcoffset() is None or now - since >= threshold:
                    stale.append(row)
            for row in stale:
                con.execute(
                    "UPDATE outbox SET status='failed',attempts=?,last_error='StaleSending',"
                    "sending_since=NULL WHERE id=? AND status='sending'",
                    (MAX_ATTEMPTS, row['id']),
                )
                if row['kind'] == 'reminder':
                    self._sync_reminder(con, row, 'missed', now)
            return len(stale)

    async def flush(self, now: datetime | None = None, dry_run: bool = False) -> int:
        current = now if now is not None else self.clock()
        utc_text(current)
        if dry_run:
            return 0
        await asyncio.to_thread(self._recover_stale_sending, current)
        ids = await asyncio.to_thread(self._ready_ids)
        sent = 0
        for item_id in ids:
            current = now if now is not None else self.clock()
            utc_text(current)
            claim = asyncio.create_task(asyncio.to_thread(self._claim, item_id, current))
            try:
                row = await asyncio.shield(claim)
            except asyncio.CancelledError:
                # A claim can commit after cancellation, but no remote send has started yet.
                if await claim is not None:
                    await asyncio.to_thread(self._failed, item_id, 'CancelledError')
                raise
            if row is None:
                continue
            try:
                await self.send_text(row['qq'], json.loads(row['payload'])['text'])
            except Exception as exc:
                await asyncio.to_thread(self._failed, item_id, type(exc).__name__)
                raise
            # Cancelled network sends remain claimed because their remote result is unknown.
            completion = asyncio.create_task(asyncio.to_thread(self._sent, row, now if now is not None else self.clock()))
            try:
                await asyncio.shield(completion)
            except asyncio.CancelledError:
                await completion
                raise
            sent += 1
        return sent
