from __future__ import annotations

import logging
import math
import sqlite3
from collections.abc import Callable
from contextlib import closing
from dataclasses import dataclass
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from typing import Any

from src.core.metrics import SHANGHAI, utc_text


USAGE_KINDS = ('chat', 'tool_chat', 'json', 'vision')
_LOGGER = logging.getLogger(__name__)


def _token(value: Any) -> int | None:
    return value if isinstance(value, int) and not isinstance(value, bool) and value >= 0 else None


def response_tokens(response) -> tuple[int | None, int | None, int | None]:
    try:
        usage = response.usage
    except Exception:
        return None, None, None

    def read(name: str) -> int | None:
        try:
            return _token(getattr(usage, name))
        except Exception:
            return None

    prompt = read('prompt_tokens')
    completion = read('completion_tokens')
    total = read('total_tokens')
    if total is None and prompt is not None and completion is not None:
        total = prompt + completion
    return prompt, completion, total


def _valid_token(value: int | None) -> bool:
    return value is None or (isinstance(value, int) and not isinstance(value, bool) and value >= 0)


class UsageRecorder:
    def __init__(
        self,
        db_path: Path | str,
        *,
        clock: Callable[[], datetime] | None = None,
    ):
        self.db_path = Path(db_path)
        self.clock = clock if clock is not None else lambda: datetime.now(timezone.utc)

    def record(
        self,
        kind: str,
        *,
        model: str,
        prompt_tokens: int | None = None,
        completion_tokens: int | None = None,
        total_tokens: int | None = None,
        latency_ms: float | None = None,
        task: str | None = None,
    ) -> bool:
        try:
            if kind not in USAGE_KINDS:
                raise ValueError('invalid usage kind')
            if not isinstance(model, str) or not model.strip():
                raise ValueError('model must not be empty')
            if task is not None and (not isinstance(task, str) or not task.strip()):
                raise ValueError('task must not be empty')
            if not all(_valid_token(value) for value in (
                prompt_tokens, completion_tokens, total_tokens,
            )):
                raise ValueError('tokens must be non-negative integers')
            if latency_ms is not None and (
                isinstance(latency_ms, bool)
                or not isinstance(latency_ms, (int, float))
                or not math.isfinite(latency_ms)
                or latency_ms < 0
            ):
                raise ValueError('latency_ms must be finite and non-negative')
            current = self.clock()
            ts = utc_text(current)
            local_date = current.astimezone(SHANGHAI).date().isoformat()
            uri = self.db_path.resolve().as_uri() + '?mode=rw'
            with closing(sqlite3.connect(uri, uri=True, timeout=5.0)) as con, con:
                con.execute(
                    'INSERT INTO llm_usage('
                    'ts,date,kind,task,model,prompt_tokens,completion_tokens,total_tokens,latency_ms'
                    ') VALUES (?,?,?,?,?,?,?,?,?)',
                    (
                        ts, local_date, kind, task if kind == 'json' else None, model, prompt_tokens,
                        completion_tokens, total_tokens, latency_ms,
                    ),
                )
            return True
        except Exception as exc:
            _LOGGER.warning('usage recording failed: %s', type(exc).__name__)
            return False


@dataclass(frozen=True)
class UsageTotals:
    calls: int
    prompt_tokens: int
    completion_tokens: int
    total_tokens: int
    avg_latency_ms: float | None


@dataclass(frozen=True)
class UsageDay:
    date: date
    totals: UsageTotals
    kinds: tuple[tuple[str, UsageTotals], ...]


_ZERO = UsageTotals(0, 0, 0, 0, None)


class UsageService:
    def __init__(self, db_path: Path | str):
        self.db_path = Path(db_path)

    def _connect(self) -> sqlite3.Connection:
        con = sqlite3.connect(self.db_path.resolve().as_uri() + '?mode=ro', uri=True)
        con.row_factory = sqlite3.Row
        return con

    @staticmethod
    def _validate_day(day: date) -> None:
        if type(day) is not date:
            raise ValueError('day must be a calendar date')

    @staticmethod
    def _totals(row) -> UsageTotals:
        return UsageTotals(
            calls=row['calls'],
            prompt_tokens=row['prompt_tokens'],
            completion_tokens=row['completion_tokens'],
            total_tokens=row['total_tokens'],
            avg_latency_ms=row['avg_latency_ms'],
        )

    def for_day(self, day: date) -> UsageDay:
        self._validate_day(day)
        aggregates = (
            'COUNT(*) AS calls,'
            'COALESCE(SUM(COALESCE(prompt_tokens,0)),0) AS prompt_tokens,'
            'COALESCE(SUM(COALESCE(completion_tokens,0)),0) AS completion_tokens,'
            'COALESCE(SUM(COALESCE(total_tokens,0)),0) AS total_tokens,'
            'AVG(latency_ms) AS avg_latency_ms'
        )
        with closing(self._connect()) as con:
            total_row = con.execute(
                f'SELECT {aggregates} FROM llm_usage WHERE date=?', (day.isoformat(),),
            ).fetchone()
            rows = con.execute(
                f'SELECT kind,{aggregates} FROM llm_usage WHERE date=? GROUP BY kind ORDER BY kind',
                (day.isoformat(),),
            ).fetchall()
        kinds = tuple((row['kind'], self._totals(row)) for row in rows)
        return UsageDay(day, self._totals(total_row) if total_row['calls'] else _ZERO, kinds)

    def recent(self, *, end_day: date, days: int) -> tuple[UsageDay, ...]:
        self._validate_day(end_day)
        if not isinstance(days, int) or isinstance(days, bool) or not 1 <= days <= 366:
            raise ValueError('days must be between 1 and 366')
        try:
            first = end_day - timedelta(days=days - 1)
        except OverflowError as exc:
            raise ValueError('date range is out of bounds') from exc
        return tuple(self.for_day(first + timedelta(days=offset)) for offset in range(days))
