from __future__ import annotations

import os
import re
import sqlite3
from contextlib import closing
from datetime import date, timedelta
from pathlib import Path
from uuid import uuid4


_BACKUP_NAME = re.compile(r'^agent-(\d{4}-\d{2}-\d{2})\.db$')


def _validate_database(path: Path, *, expected_version: int | None = None) -> int:
    uri = path.resolve().as_uri() + '?mode=ro'
    with closing(sqlite3.connect(uri, uri=True)) as con:
        integrity = con.execute('PRAGMA integrity_check').fetchone()
        if integrity is None or integrity[0] != 'ok':
            raise RuntimeError('backup integrity check failed')
        if con.execute('PRAGMA foreign_key_check').fetchone() is not None:
            raise RuntimeError('backup foreign key check failed')
        row = con.execute('SELECT MAX(version) FROM schema_version').fetchone()
        if row is None or not isinstance(row[0], int):
            raise RuntimeError('backup schema version is unavailable')
        version = row[0]
        if expected_version is not None and version != expected_version:
            raise RuntimeError('backup schema version mismatch')
        return version


def _cleanup(backup_dir: Path, day: date, keep_days: int) -> int:
    cutoff = day - timedelta(days=keep_days - 1)
    removed = 0
    for path in backup_dir.iterdir():
        if path.is_symlink() or not path.is_file():
            continue
        match = _BACKUP_NAME.fullmatch(path.name)
        if match is None:
            continue
        try:
            file_day = date.fromisoformat(match.group(1))
        except ValueError:
            continue
        if file_day < cutoff:
            path.unlink()
            removed += 1
    return removed


def create_daily_backup(
    db_path: Path | str,
    *,
    day: date,
    backup_dir: Path | str | None = None,
    keep_days: int = 7,
    dry_run: bool = False,
) -> dict:
    source = Path(db_path)
    if type(day) is not date:
        raise ValueError('day must be a calendar date')
    if not isinstance(keep_days, int) or isinstance(keep_days, bool) or keep_days <= 0:
        raise ValueError('keep_days must be a positive integer')
    if not source.is_file():
        raise FileNotFoundError(source)
    directory = Path(backup_dir) if backup_dir is not None else source.parent / 'backups'
    filename = f'agent-{day.isoformat()}.db'
    result = {'date': day.isoformat(), 'status': 'dry_run', 'file': filename, 'removed': 0}
    if dry_run:
        return result

    target = directory / filename
    source_version = _validate_database(source)
    if target.is_file():
        try:
            _validate_database(target)
        except (RuntimeError, sqlite3.Error):
            pass
        else:
            result['status'] = 'skipped'
            result['removed'] = _cleanup(directory, day, keep_days)
            return result

    directory.mkdir(parents=True, exist_ok=True)
    temporary = directory / f'.backup-{uuid4().hex}.tmp'
    try:
        uri = source.resolve().as_uri() + '?mode=ro'
        with closing(sqlite3.connect(uri, uri=True)) as con:
            con.execute('VACUUM INTO ?', (str(temporary),))
        _validate_database(temporary, expected_version=source_version)
        os.replace(temporary, target)
    except Exception:
        temporary.unlink(missing_ok=True)
        raise

    result['status'] = 'created'
    result['removed'] = _cleanup(directory, day, keep_days)
    return result
