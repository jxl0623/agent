from datetime import date, datetime, time, timedelta, timezone
import hashlib
from pathlib import Path
import sqlite3
from tempfile import NamedTemporaryFile

from src.core.events import EventStore
from src.core.metrics import SHANGHAI, utc_text


DEFAULT_MEDIA_DIR = Path(__file__).resolve().parents[2] / 'data' / 'media'


class MediaStore:
    def __init__(self, con: sqlite3.Connection, media_dir: Path = DEFAULT_MEDIA_DIR,
                 *, retention_days: int = 30):
        if retention_days <= 0:
            raise ValueError('retention_days must be positive')
        self.con = con
        self.media_dir = Path(media_dir).resolve()
        self.retention_days = retention_days

    def _begin(self) -> None:
        if self.con.in_transaction:
            raise RuntimeError('media operations require no active transaction')
        self.con.execute('BEGIN IMMEDIATE')

    def add(self, user_id: str, message_id: int | None, position: int, data: bytes,
            mime: str, occurred_at: datetime, *, caption: str | None = None,
            ocr_text: str | None = None) -> int:
        timestamp = utc_text(occurred_at)
        expires_at = utc_text(occurred_at + timedelta(days=self.retention_days))
        user_id = str(user_id).strip()
        if not user_id or not data or position < 0 or not mime.strip():
            raise ValueError('data, nonnegative position and mime are required')
        digest = hashlib.sha256(data).hexdigest()
        self._begin()
        target = None
        created_file = False
        try:
            with self.con:
                if message_id is None:
                    self.con.execute(
                        'INSERT INTO users(qq,created_at) VALUES (?,?) '
                        'ON CONFLICT(qq) DO NOTHING', (user_id, timestamp),
                    )
                    owner = self.con.execute(
                        'SELECT id FROM users WHERE qq=?', (user_id,),
                    ).fetchone()
                else:
                    owner = self.con.execute(
                        'SELECT u.id FROM messages m JOIN users u ON u.id=m.user_id '
                        'WHERE m.id=? AND u.qq=?', (message_id, user_id),
                    ).fetchone()
                if owner is None:
                    raise ValueError('message does not belong to this user')
                uid = owner[0]
                if message_id is not None:
                    linked = self.con.execute(
                        'SELECT m.hash FROM message_media l JOIN media m ON m.id=l.media_id '
                        'WHERE l.message_id=? AND l.position=?', (message_id, position),
                    ).fetchone()
                    if linked is not None and linked['hash'] != digest:
                        raise ValueError('message position is already linked to different media')
                target = (self.media_dir / str(uid) / digest).resolve()
                if not target.is_relative_to(self.media_dir):
                    raise ValueError('image path must stay inside media directory')
                existed = target.exists()
                self.con.execute(
                    'INSERT INTO media(user_id,path,mime,caption,ocr_text,hash,created_at,expires_at) '
                    'VALUES (?,?,?,?,?,?,?,?) ON CONFLICT(user_id,hash) DO UPDATE SET '
                    'path=excluded.path,mime=COALESCE(media.mime,excluded.mime),'
                    'expires_at=CASE WHEN julianday(media.expires_at)>julianday(excluded.expires_at) '
                    'THEN media.expires_at ELSE excluded.expires_at END',
                    (uid, str(target), mime, caption, ocr_text, digest, timestamp, expires_at),
                )
                media_id = self.con.execute('SELECT id FROM media WHERE user_id=? AND hash=?',
                                            (uid, digest)).fetchone()[0]
                if message_id is not None:
                    self.con.execute(
                        'INSERT INTO message_media(message_id,media_id,position) VALUES (?,?,?) '
                        'ON CONFLICT(message_id,position) DO NOTHING', (message_id, media_id, position),
                    )
                target.parent.mkdir(parents=True, exist_ok=True)
                temporary = None
                try:
                    with NamedTemporaryFile(dir=target.parent, suffix='.tmp', delete=False) as stream:
                        temporary = Path(stream.name)
                        stream.write(data)
                    temporary.replace(target)
                    created_file = not existed
                finally:
                    if temporary is not None:
                        temporary.unlink(missing_ok=True)
        except BaseException:
            if created_file and target is not None:
                target.unlink(missing_ok=True)
            raise
        return media_id

    def count_created_on(self, user_id: str, day: date) -> int:
        user_id = str(user_id).strip()
        if not user_id:
            raise ValueError('user_id is required')
        start = datetime.combine(day, time.min, SHANGHAI).astimezone(timezone.utc)
        end = start + timedelta(days=1)
        row = self.con.execute(
            'SELECT COUNT(*) FROM media m JOIN users u ON u.id=m.user_id '
            'WHERE u.qq=? AND julianday(m.created_at)>=julianday(?) '
            'AND julianday(m.created_at)<julianday(?)',
            (user_id, utc_text(start), utc_text(end)),
        ).fetchone()
        return int(row[0])

    def get_description(self, user_id: str, media_id: int) -> tuple[str | None, str | None] | None:
        user_id = str(user_id).strip()
        if not user_id or media_id <= 0:
            raise ValueError('user_id and positive media_id are required')
        row = self.con.execute(
            'SELECT m.caption,m.ocr_text FROM media m '
            'JOIN users u ON u.id=m.user_id WHERE m.id=? AND u.qq=?',
            (media_id, user_id),
        ).fetchone()
        return (row['caption'], row['ocr_text']) if row is not None else None

    def update_description(
        self,
        user_id: str,
        media_id: int,
        caption: str | None,
        ocr_text: str | None,
    ) -> None:
        user_id = str(user_id).strip()
        if not user_id or media_id <= 0:
            raise ValueError('user_id and positive media_id are required')
        if caption is None and ocr_text is None:
            return
        self._begin()
        with self.con:
            row = self.con.execute(
                'SELECT m.caption,m.ocr_text FROM media m '
                'JOIN users u ON u.id=m.user_id WHERE m.id=? AND u.qq=?',
                (media_id, user_id),
            ).fetchone()
            if row is None:
                raise ValueError('media does not belong to this user')
            current_caption = row['caption']
            current_ocr = row['ocr_text']
            next_caption = current_caption
            next_ocr = current_ocr
            if (not isinstance(current_caption, str) or not current_caption.strip()) and caption:
                next_caption = caption
            if (not isinstance(current_ocr, str) or not current_ocr.strip()) and ocr_text:
                next_ocr = ocr_text
            if next_caption == current_caption and next_ocr == current_ocr:
                return
            self.con.execute(
                'UPDATE media SET caption=?, ocr_text=? WHERE id=?',
                (next_caption, next_ocr, media_id),
            )

    def link_message(self, user_id: str, message_id: int, media_id: int, position: int) -> None:
        user_id = str(user_id).strip()
        if not user_id or position < 0:
            raise ValueError('user_id and nonnegative position are required')
        self._begin()
        with self.con:
            message = self.con.execute(
                'SELECT u.id FROM messages m JOIN users u ON u.id=m.user_id '
                'WHERE m.id=? AND u.qq=?', (message_id, user_id),
            ).fetchone()
            media = self.con.execute(
                'SELECT id,caption,ocr_text,created_at FROM media '
                'WHERE id=? AND user_id=(SELECT id FROM users WHERE qq=?)',
                (media_id, user_id),
            ).fetchone()
            if message is None or media is None:
                raise ValueError('message and media must belong to this user')
            linked = self.con.execute(
                'SELECT media_id FROM message_media WHERE message_id=? AND position=?',
                (message_id, position),
            ).fetchone()
            if linked is not None:
                if linked['media_id'] != media_id:
                    raise ValueError('message position is already linked to different media')
            else:
                self.con.execute(
                    'INSERT INTO message_media(message_id,media_id,position) VALUES (?,?,?)',
                    (message_id, media_id, position),
                )

            caption = media['caption']
            ocr_text = media['ocr_text']
            content = (caption if isinstance(caption, str) and caption.strip() else
                       ocr_text if isinstance(ocr_text, str) and ocr_text.strip() else '[图片]')
            created_at = datetime.fromisoformat(media['created_at'].replace('Z', '+00:00'))
            if created_at.tzinfo is None or created_at.utcoffset() is None:
                raise ValueError('media.created_at must be timezone-aware')
            EventStore(self.con).record_event(
                user_id, 'image', content, created_at.astimezone(timezone.utc),
                'media', media_id, importance=0.5,
                dedupe_key=f'media:{media_id}:message:{message_id}',
            )

    def for_message(self, user_id: str, message_id: int) -> list[sqlite3.Row]:
        return self.con.execute(
            'SELECT m.*,l.position FROM message_media l '
            'JOIN media m ON m.id=l.media_id JOIN messages msg ON msg.id=l.message_id '
            'JOIN users u ON u.id=m.user_id '
            'WHERE u.qq=? AND msg.user_id=u.id AND l.message_id=? ORDER BY l.position',
            (str(user_id), message_id),
        ).fetchall()

    def cleanup_expired(self, now: datetime) -> int:
        utc_text(now)
        self._begin()
        with self.con:
            rows = self.con.execute('SELECT path,expires_at FROM media').fetchall()
            expired: set[Path] = set()
            retained: set[Path] = set()
            for row in rows:
                path = Path(row['path']).resolve()
                expiry = datetime.fromisoformat(row['expires_at']) if row['expires_at'] else None
                if expiry is not None and expiry <= now:
                    if path == self.media_dir or not path.is_relative_to(self.media_dir):
                        raise ValueError('expired path must stay inside media directory')
                    expired.add(path)
                else:
                    retained.add(path)
            removed = 0
            # A legacy path can be shared by rows with different retention dates.
            for path in expired - retained:
                if path.exists():
                    path.unlink()
                    removed += 1
        return removed
