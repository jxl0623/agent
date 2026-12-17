"""Read-only filtering for previously stored news items."""

from contextlib import closing
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from pathlib import Path
from urllib.parse import urlsplit

from src.storage.db import connect


@dataclass(frozen=True)
class NewsHit:
    news_id: int
    source: str | None
    title: str
    summary: str | None
    url: str
    published_at: datetime
    score: float | None


def _as_utc(value: datetime) -> datetime:
    if value.tzinfo is None or value.utcoffset() is None:
        value = value.replace(tzinfo=timezone.utc)
    return value.astimezone(timezone.utc)


def _published_at(value: str | None) -> datetime | None:
    if not isinstance(value, str) or not value.strip():
        return None
    try:
        return _as_utc(datetime.fromisoformat(value.strip().replace("Z", "+00:00")))
    except (ValueError, OverflowError):
        return None


def _escape_like(value: str) -> str:
    return value.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")


def _validate_topic(topic: str | None) -> str | None:
    if topic is None:
        return None
    if not isinstance(topic, str):
        raise ValueError("topic must be text or None")
    topic = topic.strip()
    if not topic or len(topic) > 100:
        raise ValueError("topic length must be 1-100")
    return topic


def _validate_int(value, name: str, minimum: int, maximum: int) -> int:
    if not isinstance(value, int) or isinstance(value, bool):
        raise ValueError(f"{name} must be an integer")
    if not minimum <= value <= maximum:
        raise ValueError(f"{name} out of range")
    return value


def _valid_url(value: str | None) -> bool:
    if not isinstance(value, str) or not value.strip():
        return False
    try:
        return urlsplit(value).scheme.lower() in {"http", "https"}
    except ValueError:
        return False


class NewsQueryService:
    def __init__(self, db_path: Path | str):
        self.db_path = Path(db_path)

    def get_news(
        self, topic: str | None, hours: int, limit: int, now: datetime,
    ) -> list[NewsHit]:
        topic = _validate_topic(topic)
        hours = _validate_int(hours, "hours", 1, 168)
        limit = _validate_int(limit, "limit", 3, 4)
        if not isinstance(now, datetime):
            raise ValueError("now must be a datetime")
        now_utc = _as_utc(now)
        start = now_utc - timedelta(hours=hours)

        clauses: list[str] = []
        parameters: list[str] = []
        if topic is not None:
            for word in topic.split():
                pattern = f"%{_escape_like(word)}%"
                clauses.append("(title LIKE ? ESCAPE '\\' OR summary LIKE ? ESCAPE '\\')")
                parameters.extend((pattern, pattern))

        query = (
            "SELECT id, source, title, summary, url, published_at, score "
            "FROM news_items"
        )
        if clauses:
            query += " WHERE " + " AND ".join(clauses)

        with closing(connect(self.db_path)) as con:
            rows = con.execute(query, parameters).fetchall()

        hits: list[NewsHit] = []
        for row in rows:
            title = row["title"]
            if not isinstance(title, str) or not title.strip() or not _valid_url(row["url"]):
                continue
            published_at = _published_at(row["published_at"])
            if published_at is None or not start <= published_at <= now_utc:
                continue
            hits.append(NewsHit(
                news_id=int(row["id"]),
                source=(row["source"] or "").strip() or None,
                title=title.strip(),
                summary=(row["summary"] or "").strip() or None,
                url=row["url"],
                published_at=published_at,
                score=float(row["score"]) if row["score"] is not None else None,
            ))

        # ISO text with different UTC offsets cannot be ordered lexicographically.
        hits.sort(
            key=lambda hit: (
                hit.published_at,
                hit.score is not None,
                hit.score if hit.score is not None else 0.0,
                hit.news_id,
            ),
            reverse=True,
        )
        return hits[:limit]
