from __future__ import annotations

import sqlite3
from contextlib import closing
from dataclasses import dataclass
from pathlib import Path


_ROOT_TABLES = {
    "message": "messages",
    "media": "media",
    "news": "news_items",
    "knowledge": "knowledge_notes",
    "tool_call": "tool_calls",
    "memo": "memos",
    "reminder": "reminders",
}
_KNOWLEDGE_ROOTS = frozenset({"message", "media", "news"})
_STATUSES = frozenset({"active", "superseded", "faded"})


@dataclass(frozen=True)
class ProvenanceNode:
    kind: str
    id: int
    found: bool


@dataclass(frozen=True)
class SourceEvidence:
    origin: str
    event_id: int | None
    quote: str | None
    status: str
    root_type: str | None
    root_id: int | None
    hops: tuple[ProvenanceNode, ...]


@dataclass(frozen=True)
class MemoryProvenance:
    memory_id: int
    status: str
    sources: tuple[SourceEvidence, ...]


@dataclass(frozen=True)
class ProvenanceAudit:
    scope: str
    status_filter: str | None
    total: int
    resolved_ids: tuple[int, ...]
    partial_ids: tuple[int, ...]
    broken_ids: tuple[int, ...]
    unlinked_ids: tuple[int, ...]


def _text(value: object, name: str) -> str:
    if not isinstance(value, str) or not value.strip():
        raise ValueError(f"{name} must be nonempty")
    return value.strip()


def _positive_id(value: object) -> bool:
    return type(value) is int and value > 0


class MemoryProvenanceResolver:
    def __init__(self, db_path: Path | str):
        self.db_path = Path(db_path)

    def _connect(self) -> sqlite3.Connection:
        con = sqlite3.connect(self.db_path.resolve().as_uri() + "?mode=ro", uri=True)
        con.row_factory = sqlite3.Row
        return con

    @staticmethod
    def _memory(con: sqlite3.Connection, user_id: str, memory_id: int, scope: str):
        return con.execute(
            "SELECT m.*,m.user_id AS internal_user_id FROM memory_items m "
            "JOIN users u ON u.id=m.user_id WHERE u.qq=? AND m.id=? AND m.scope=?",
            (user_id, memory_id, scope),
        ).fetchone()

    @staticmethod
    def _root_row(
        con: sqlite3.Connection, kind: str, root_id: int, internal_user_id: int,
    ):
        table = _ROOT_TABLES[kind]
        if kind == "news":
            return con.execute(f"SELECT * FROM {table} WHERE id=?", (root_id,)).fetchone()
        return con.execute(
            f"SELECT * FROM {table} WHERE id=? AND user_id=?",
            (root_id, internal_user_id),
        ).fetchone()

    def _resolve_root(
        self, con: sqlite3.Connection, origin: str, event_id: int | None,
        quote: str | None, kind: str, root_id: int, internal_user_id: int,
        hops: tuple[ProvenanceNode, ...] = (),
    ) -> SourceEvidence:
        row = self._root_row(con, kind, root_id, internal_user_id)
        root_hops = hops + (ProvenanceNode(kind, root_id, row is not None),)
        if row is None:
            return SourceEvidence(
                origin, event_id, quote, "missing_source", None, None, root_hops,
            )
        if kind != "knowledge":
            return SourceEvidence(
                origin, event_id, quote, "resolved", kind, root_id, root_hops,
            )

        source_type = row["source_type"]
        source_id = row["source_id"]
        if source_type is None and source_id is None:
            return SourceEvidence(
                origin, event_id, quote, "resolved", kind, root_id, root_hops,
            )
        if source_type not in _KNOWLEDGE_ROOTS or not _positive_id(source_id):
            return SourceEvidence(
                origin, event_id, quote, "invalid_source", None, None, root_hops,
            )
        nested = self._root_row(con, source_type, source_id, internal_user_id)
        nested_hops = root_hops + (
            ProvenanceNode(source_type, source_id, nested is not None),
        )
        if nested is None:
            return SourceEvidence(
                origin, event_id, quote, "missing_source", None, None, nested_hops,
            )
        return SourceEvidence(
            origin, event_id, quote, "resolved", source_type, source_id, nested_hops,
        )

    def _resolve_event(
        self, con: sqlite3.Connection, origin: str, event_id: int,
        quote: str | None, internal_user_id: int,
    ) -> SourceEvidence:
        event = con.execute(
            "SELECT * FROM daily_events WHERE id=? AND user_id=?",
            (event_id, internal_user_id),
        ).fetchone()
        event_hop = (ProvenanceNode("daily_event", event_id, event is not None),)
        if event is None:
            return SourceEvidence(
                origin, event_id, quote, "missing_event", None, None, event_hop,
            )
        source_type = event["source_type"]
        source_id = event["source_id"]
        if source_type not in _ROOT_TABLES or not _positive_id(source_id):
            return SourceEvidence(
                origin, event_id, quote, "invalid_source", None, None, event_hop,
            )
        return self._resolve_root(
            con, origin, event_id, quote, source_type, source_id,
            internal_user_id, event_hop,
        )

    def _resolve_memory(
        self, con: sqlite3.Connection, memory: sqlite3.Row,
    ) -> MemoryProvenance:
        memory_id = int(memory["id"])
        internal_user_id = int(memory["internal_user_id"])
        rows = con.execute(
            "SELECT id,event_id,quote FROM memory_sources WHERE memory_id=? ORDER BY id",
            (memory_id,),
        ).fetchall()
        if rows:
            evidence = tuple(
                self._resolve_event(
                    con, "memory_source", int(row["event_id"]), row["quote"],
                    internal_user_id,
                )
                for row in rows
            )
        else:
            source_type = memory["source_type"]
            source_id = memory["source_id"]
            if source_type is None and source_id is None:
                evidence = ()
            elif source_type == "daily_event" and _positive_id(source_id):
                evidence = (
                    self._resolve_event(
                        con, "legacy_link", source_id, None, internal_user_id,
                    ),
                )
            elif source_type in _ROOT_TABLES and _positive_id(source_id):
                evidence = (
                    self._resolve_root(
                        con, "legacy_link", None, None, source_type, source_id,
                        internal_user_id,
                    ),
                )
            else:
                evidence = (
                    SourceEvidence(
                        "legacy_link", None, None, "invalid_source", None, None, (),
                    ),
                )

        if not evidence:
            status = "unlinked"
        else:
            resolved = sum(item.status == "resolved" for item in evidence)
            status = "resolved" if resolved == len(evidence) else "partial" if resolved else "broken"
        return MemoryProvenance(memory_id, status, evidence)

    def resolve(
        self, user_id: str, memory_id: int, *, scope: str = "user",
    ) -> MemoryProvenance:
        user_id = _text(user_id, "user_id")
        scope = _text(scope, "scope")
        if type(memory_id) is not int or memory_id <= 0:
            raise ValueError("memory_id must be a positive integer")
        with closing(self._connect()) as con:
            memory = self._memory(con, user_id, memory_id, scope)
            if memory is None:
                return MemoryProvenance(memory_id, "not_found", ())
            return self._resolve_memory(con, memory)

    def audit(
        self, user_id: str, *, scope: str = "user", status: str | None = None,
    ) -> ProvenanceAudit:
        user_id = _text(user_id, "user_id")
        scope = _text(scope, "scope")
        if status is not None and status not in _STATUSES:
            raise ValueError("invalid status")
        clauses = ["u.qq=?", "m.scope=?"]
        params: list[object] = [user_id, scope]
        if status is not None:
            clauses.append("m.status=?")
            params.append(status)
        with closing(self._connect()) as con:
            rows = con.execute(
                "SELECT m.*,m.user_id AS internal_user_id FROM memory_items m "
                "JOIN users u ON u.id=m.user_id WHERE " + " AND ".join(clauses)
                + " ORDER BY m.id",
                params,
            ).fetchall()
            groups = {name: [] for name in ("resolved", "partial", "broken", "unlinked")}
            for row in rows:
                result = self._resolve_memory(con, row)
                groups[result.status].append(result.memory_id)
        return ProvenanceAudit(
            scope, status, len(rows), tuple(groups["resolved"]),
            tuple(groups["partial"]), tuple(groups["broken"]),
            tuple(groups["unlinked"]),
        )
