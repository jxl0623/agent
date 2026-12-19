from __future__ import annotations

import math
from collections.abc import Sequence
from contextlib import closing
from dataclasses import dataclass
from datetime import datetime
from numbers import Real
from pathlib import Path

import sqlite_vec

from src.core.metrics import utc_text
from src.providers.embeddings import EMBEDDING_DIM
from src.storage.db import connect, load_sqlite_vec


SOURCE_TYPES = frozenset({"message", "knowledge", "memory"})


@dataclass(frozen=True)
class StoredEmbedding:
    id: int
    source_type: str
    source_id: int
    model: str
    content_hash: str
    created_at: datetime
    updated_at: datetime


@dataclass(frozen=True)
class VectorHit:
    source_type: str
    source_id: int
    distance: float
    model: str
    content_hash: str
    updated_at: datetime


def _nonempty(value: str, name: str) -> str:
    if not isinstance(value, str) or not value.strip():
        raise ValueError(f"{name} must be nonempty")
    return value.strip()


def _source_type(value: str) -> str:
    value = _nonempty(value, "source_type")
    if value not in SOURCE_TYPES:
        raise ValueError("invalid source_type")
    return value


def _source_id(value: int) -> int:
    if type(value) is not int or value <= 0:
        raise ValueError("source_id must be a positive integer")
    return value


def _vector(values: Sequence[float]) -> list[float]:
    if isinstance(values, (str, bytes)) or not isinstance(values, Sequence):
        raise ValueError("vector must be a sequence")
    if len(values) != EMBEDDING_DIM:
        raise ValueError(f"vector must have {EMBEDDING_DIM} dimensions")
    result: list[float] = []
    for value in values:
        if isinstance(value, bool) or not isinstance(value, Real):
            raise ValueError("vector values must be finite numbers")
        number = float(value)
        if not math.isfinite(number):
            raise ValueError("vector values must be finite numbers")
        result.append(number)
    return result


def _aware(value: datetime) -> datetime:
    if not isinstance(value, datetime) or value.tzinfo is None or value.utcoffset() is None:
        raise ValueError("now must be timezone-aware")
    return value


def _datetime(value: str) -> datetime:
    result = datetime.fromisoformat(value)
    if result.tzinfo is None or result.utcoffset() is None:
        raise ValueError("stored timestamp must be timezone-aware")
    return result


def _stored(row) -> StoredEmbedding:
    return StoredEmbedding(
        id=row["id"], source_type=row["source_type"], source_id=row["source_id"],
        model=row["model"], content_hash=row["content_hash"],
        created_at=_datetime(row["created_at"]), updated_at=_datetime(row["updated_at"]),
    )


class VectorStore:
    def __init__(self, db_path: Path | str):
        self.db_path = Path(db_path)

    @staticmethod
    def _user_id(con, user_id: str) -> int | None:
        row = con.execute("SELECT id FROM users WHERE qq=?", (user_id,)).fetchone()
        return row[0] if row is not None else None

    def upsert(
        self, user_id: str, source_type: str, source_id: int,
        vector: Sequence[float], *, model: str, content_hash: str, now: datetime,
    ) -> int:
        user_id = _nonempty(user_id, "user_id")
        source_type = _source_type(source_type)
        source_id = _source_id(source_id)
        values = _vector(vector)
        model = _nonempty(model, "model")
        content_hash = _nonempty(content_hash, "content_hash")
        timestamp = utc_text(_aware(now))
        packed = sqlite_vec.serialize_float32(values)

        with closing(connect(self.db_path)) as con:
            load_sqlite_vec(con)
            with con:
                con.execute("BEGIN IMMEDIATE")
                con.execute(
                    "INSERT INTO users(qq,created_at) VALUES (?,?) ON CONFLICT(qq) DO NOTHING",
                    (user_id, timestamp),
                )
                internal_user_id = self._user_id(con, user_id)
                row = con.execute(
                    "SELECT id,created_at FROM embeddings "
                    "WHERE user_id=? AND source_type=? AND source_id=? AND model=?",
                    (internal_user_id, source_type, source_id, model),
                ).fetchone()
                if row is None:
                    cursor = con.execute(
                        "INSERT INTO embeddings(user_id,source_type,source_id,model,content_hash,created_at,updated_at) "
                        "VALUES (?,?,?,?,?,?,?)",
                        (internal_user_id, source_type, source_id, model, content_hash, timestamp, timestamp),
                    )
                    embedding_id = cursor.lastrowid
                else:
                    embedding_id = row["id"]
                    con.execute(
                        "UPDATE embeddings SET content_hash=?,updated_at=? WHERE id=?",
                        (content_hash, timestamp, embedding_id),
                    )
                    con.execute("DELETE FROM embedding_vectors WHERE rowid=?", (embedding_id,))
                con.execute(
                    "INSERT INTO embedding_vectors(rowid,embedding,user_id,model,source_type) "
                    "VALUES (?,?,?,?,?)",
                    (embedding_id, packed, internal_user_id, model, source_type),
                )
                return embedding_id

    def delete(
        self, user_id: str, source_type: str, source_id: int, *, model: str | None = None,
    ) -> int:
        user_id = _nonempty(user_id, "user_id")
        source_type = _source_type(source_type)
        source_id = _source_id(source_id)
        if model is not None:
            model = _nonempty(model, "model")
        with closing(connect(self.db_path)) as con:
            load_sqlite_vec(con)
            with con:
                con.execute("BEGIN IMMEDIATE")
                internal_user_id = self._user_id(con, user_id)
                if internal_user_id is None:
                    return 0
                sql = "DELETE FROM embeddings WHERE user_id=? AND source_type=? AND source_id=?"
                params: list[object] = [internal_user_id, source_type, source_id]
                if model is not None:
                    sql += " AND model=?"
                    params.append(model)
                return con.execute(sql, params).rowcount

    def get(
        self, user_id: str, source_type: str, source_id: int, *, model: str,
    ) -> StoredEmbedding | None:
        user_id = _nonempty(user_id, "user_id")
        source_type = _source_type(source_type)
        source_id = _source_id(source_id)
        model = _nonempty(model, "model")
        with closing(connect(self.db_path)) as con:
            row = con.execute(
                "SELECT e.* FROM embeddings e JOIN users u ON u.id=e.user_id "
                "WHERE u.qq=? AND e.source_type=? AND e.source_id=? AND e.model=?",
                (user_id, source_type, source_id, model),
            ).fetchone()
            return _stored(row) if row is not None else None

    def count(
        self, *, user_id: str | None = None, model: str | None = None,
        source_type: str | None = None,
    ) -> int:
        clauses: list[str] = []
        params: list[object] = []
        join = ""
        if user_id is not None:
            user_id = _nonempty(user_id, "user_id")
            join = " JOIN users u ON u.id=e.user_id"
            clauses.append("u.qq=?")
            params.append(user_id)
        if model is not None:
            clauses.append("e.model=?")
            params.append(_nonempty(model, "model"))
        if source_type is not None:
            clauses.append("e.source_type=?")
            params.append(_source_type(source_type))
        where = " WHERE " + " AND ".join(clauses) if clauses else ""
        with closing(connect(self.db_path)) as con:
            return con.execute(
                "SELECT count(*) FROM embeddings e" + join + where, params,
            ).fetchone()[0]

    def search(
        self, user_id: str, query_vector: Sequence[float], limit: int, *,
        model: str, source_types: Sequence[str] | None = None,
    ) -> list[VectorHit]:
        user_id = _nonempty(user_id, "user_id")
        values = _vector(query_vector)
        if type(limit) is not int or limit <= 0:
            raise ValueError("limit must be a positive integer")
        model = _nonempty(model, "model")
        normalized_types: tuple[str, ...] | None = None
        if source_types is not None:
            if isinstance(source_types, (str, bytes)) or not isinstance(source_types, Sequence):
                raise ValueError("source_types must be a sequence")
            normalized_types = tuple(_source_type(value) for value in source_types)
            if not normalized_types:
                return []

        with closing(connect(self.db_path)) as con:
            load_sqlite_vec(con)
            internal_user_id = self._user_id(con, user_id)
            if internal_user_id is None:
                return []
            type_sql = ""
            type_params: list[object] = []
            if normalized_types is not None:
                placeholders = ",".join("?" for _ in normalized_types)
                type_sql = f" AND e.source_type IN ({placeholders})"
                type_params.extend(normalized_types)
            total = con.execute(
                "SELECT count(*) FROM embeddings e WHERE e.user_id=? AND e.model=?" + type_sql,
                [internal_user_id, model, *type_params],
            ).fetchone()[0]
            if total == 0:
                return []
            vec_type_sql = ""
            if normalized_types is not None:
                placeholders = ",".join("?" for _ in normalized_types)
                vec_type_sql = f" AND v.source_type IN ({placeholders})"
            rows = con.execute(
                "SELECT e.source_type,e.source_id,v.distance,e.model,e.content_hash,e.updated_at "
                "FROM embedding_vectors v JOIN embeddings e ON e.id=v.rowid "
                "WHERE v.embedding MATCH ? AND k=? AND v.user_id=? AND v.model=?" + vec_type_sql +
                " ORDER BY v.distance ASC,e.source_type ASC,e.source_id ASC LIMIT ?",
                [sqlite_vec.serialize_float32(values), total, internal_user_id, model,
                 *type_params, limit],
            ).fetchall()
            return [
                VectorHit(
                    source_type=row["source_type"], source_id=row["source_id"],
                    distance=float(row["distance"]), model=row["model"],
                    content_hash=row["content_hash"], updated_at=_datetime(row["updated_at"]),
                )
                for row in rows
            ]
