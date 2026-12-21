from __future__ import annotations

import argparse
import sqlite3
import sys
from contextlib import closing
from datetime import date, datetime, timezone
from pathlib import Path

if __package__ in {None, ''}:
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from src.core.metrics import SHANGHAI
from src.core.usage import UsageService, UsageTotals
from src.storage.db import LATEST_VERSION


def _date(value: str) -> date:
    try:
        parsed = date.fromisoformat(value)
        if parsed.isoformat() != value:
            raise ValueError('invalid date format')
        return parsed
    except ValueError as exc:
        raise argparse.ArgumentTypeError('end-date must be YYYY-MM-DD') from exc


def parser() -> argparse.ArgumentParser:
    result = argparse.ArgumentParser(description='Read-only LLM usage report')
    result.add_argument('--db', required=True, type=Path)
    result.add_argument('--days', type=int, default=7)
    result.add_argument('--end-date', type=_date)
    return result


def _require_migrated(path: Path, argument_parser: argparse.ArgumentParser) -> None:
    if not path.is_file():
        argument_parser.error('--db file does not exist')
    try:
        uri = path.resolve().as_uri() + '?mode=ro'
        with closing(sqlite3.connect(uri, uri=True)) as con:
            versions = [row[0] for row in con.execute(
                'SELECT version FROM schema_version ORDER BY version'
            )]
    except sqlite3.Error:
        argument_parser.error(f'--db must already be migrated to schema v{LATEST_VERSION}')
    if versions != list(range(1, LATEST_VERSION + 1)):
        argument_parser.error(
            f'--db must already be migrated to schema v{LATEST_VERSION}; refusing to migrate automatically'
        )


def _latency(value: float | None) -> str:
    return 'none' if value is None else f'{value:.2f}'


def _line(label: str, totals: UsageTotals) -> str:
    return (
        f'{label} calls={totals.calls} prompt={totals.prompt_tokens} '
        f'completion={totals.completion_tokens} total={totals.total_tokens} '
        f'avg_latency_ms={_latency(totals.avg_latency_ms)}'
    )


def main(argv=None) -> int:
    argument_parser = parser()
    args = argument_parser.parse_args(argv)
    if isinstance(args.days, bool) or not 1 <= args.days <= 366:
        argument_parser.error('--days must be between 1 and 366')
    _require_migrated(args.db, argument_parser)
    end_day = args.end_date or datetime.now(timezone.utc).astimezone(SHANGHAI).date()
    days = UsageService(args.db).recent(end_day=end_day, days=args.days)
    total_calls = total_prompt = total_completion = total_tokens = 0
    for item in days:
        if item.totals.calls == 0:
            continue
        print(_line(item.date.isoformat(), item.totals))
        for kind, totals in item.kinds:
            print('  ' + _line(kind, totals))
        total_calls += item.totals.calls
        total_prompt += item.totals.prompt_tokens
        total_completion += item.totals.completion_tokens
        total_tokens += item.totals.total_tokens
    uri = args.db.resolve().as_uri() + '?mode=ro'
    with closing(sqlite3.connect(uri, uri=True)) as con:
        avg_latency = con.execute(
            'SELECT AVG(latency_ms) FROM llm_usage WHERE date BETWEEN ? AND ?',
            (days[0].date.isoformat(), end_day.isoformat()),
        ).fetchone()[0]
    totals = UsageTotals(
        total_calls, total_prompt, total_completion, total_tokens,
        avg_latency,
    )
    print(_line('TOTAL', totals))
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
