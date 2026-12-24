"""SQLite connections and explicitly invoked schema migrations."""

import sqlite3
from pathlib import Path
from sqlite3 import Connection
from typing import Protocol
from uuid import uuid4


DEFAULT_DB = Path(__file__).resolve().parents[2] / "data" / "agent.db"
MIGRATIONS = {
    1: Path(__file__).parent / "migrations" / "001_init.sql",
    2: Path(__file__).parent / "migrations" / "002_messages_idempotency.sql",
    3: Path(__file__).parent / "migrations" / "003_outbox_delivery.sql",
    4: Path(__file__).parent / "migrations" / "004_daily_events.sql",
    5: Path(__file__).parent / "migrations" / "005_daily_writing.sql",
    6: Path(__file__).parent / "migrations" / "006_dreams.sql",
    7: Path(__file__).parent / "migrations" / "007_media.sql",
    8: Path(__file__).parent / "migrations" / "008_reminders.sql",
    9: Path(__file__).parent / "migrations" / "009_embeddings.sql",
    10: Path(__file__).parent / "migrations" / "010_memory_consolidation.sql",
    11: Path(__file__).parent / "migrations" / "011_memory_provenance.sql",
    12: Path(__file__).parent / "migrations" / "012_outbox_sending_since.sql",
    13: Path(__file__).parent / "migrations" / "013_llm_usage.sql",
    14: Path(__file__).parent / "migrations" / "014_outbox_history.sql",
}
LATEST_VERSION = max(MIGRATIONS)


class Database(Protocol):
    def connect(self, path: Path | None = None) -> Connection: ...

    def migrate(self, con: Connection) -> int: ...


def connect(path: Path | str | None = None) -> Connection:
    """Open one connection for the calling thread; migrations are not automatic."""
    db_path = Path(path) if path is not None else DEFAULT_DB
    if str(db_path) != ":memory:":
        db_path.parent.mkdir(parents=True, exist_ok=True)
    con = sqlite3.connect(str(db_path), timeout=5.0)
    try:
        con.row_factory = sqlite3.Row
        con.execute("PRAGMA journal_mode = WAL")
        con.execute("PRAGMA foreign_keys = ON")
        con.execute("PRAGMA busy_timeout = 5000")
        con.execute("PRAGMA synchronous = NORMAL")
        if con.execute(
            "SELECT 1 FROM sqlite_master WHERE type='table' AND name='embedding_vectors'"
        ).fetchone() is not None:
            load_sqlite_vec(con)
    except Exception:
        con.close()
        raise
    return con


def load_sqlite_vec(con: Connection) -> None:
    try:
        con.execute("SELECT vec_version()").fetchone()
        return
    except sqlite3.OperationalError:
        pass
    try:
        import sqlite_vec

        con.enable_load_extension(True)
        sqlite_vec.load(con)
    except Exception:
        raise RuntimeError("sqlite_vec_unavailable") from None
    finally:
        try:
            con.enable_load_extension(False)
        except Exception:
            pass


def _versions(con: Connection) -> list[int]:
    return [row[0] for row in con.execute("SELECT version FROM schema_version ORDER BY version")]


def _backup(con: Connection) -> Path:
    db_file = con.execute("PRAGMA database_list").fetchone()[2]
    if not db_file:
        raise RuntimeError("Cannot back up an existing in-memory database before migration")
    backup = Path(f"{db_file}.{uuid4().hex}.bak")
    con.execute("VACUUM INTO ?", (str(backup),))
    return backup


def _apply(con: Connection, version: int) -> None:
    if version == 9:
        load_sqlite_vec(con)
    sql = MIGRATIONS[version].read_text(encoding="utf-8")
    try:
        con.executescript(
            "BEGIN IMMEDIATE;\n" + sql +
            "\nINSERT INTO schema_version(version, applied_at) "
            f"VALUES ({version}, strftime('%Y-%m-%dT%H:%M:%SZ', 'now'));\nCOMMIT;"
        )
    except Exception:
        if con.in_transaction:
            con.rollback()
        raise


def migrate(con: Connection) -> int:
    """Apply pending migrations atomically, backing up an existing nonempty database."""
    if con.in_transaction:
        raise RuntimeError("Cannot migrate with an active transaction")

    objects = con.execute(
        "SELECT name FROM sqlite_master WHERE name NOT LIKE 'sqlite_%'"
    ).fetchall()
    names = {row[0] for row in objects}

    if "schema_version" in names:
        versions = _versions(con)
        if not versions or versions != list(range(1, len(versions) + 1)):
            raise RuntimeError(f"Unsupported database schema version: {versions}")
        current = versions[-1]
        if current > LATEST_VERSION:
            raise RuntimeError(f"Unsupported database schema version: {versions}")
        pending = list(range(current + 1, LATEST_VERSION + 1))
        if not pending:
            return current
        if objects:
            _backup(con)
    else:
        if objects:
            _backup(con)
        pending = list(range(1, LATEST_VERSION + 1))

    for version in pending:
        _apply(con, version)

    return LATEST_VERSION
