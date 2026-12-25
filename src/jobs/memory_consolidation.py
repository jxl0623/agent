from __future__ import annotations

import asyncio
import json
from contextlib import closing
from datetime import date, datetime, time, timedelta, timezone
from pathlib import Path

from src.core.memory_consolidation import (
    CONDENSE_AFTER_DAYS,
    EXCLUDED_EVENT_SOURCE_TYPES,
    EXPERIENCE_KIND,
    FADE_AFTER_DAYS,
    MemoryCandidate,
    extract_memories,
    summarize_experiences,
)
from src.core.memory_manager import MemoryManager, MemorySource
from src.core.metrics import SHANGHAI, utc_text
from src.providers.llm import JsonLLMProvider
from src.storage.db import connect


CONSOLIDATION_TIME = time(23, 50)
_LEDGER_PREFIX = "memory_consolidation:"


def _parse_time(value: object) -> datetime | None:
    if not isinstance(value, str) or not value.strip():
        return None
    try:
        result = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError:
        return None
    if result.tzinfo is None or result.utcoffset() is None:
        return None
    return result.astimezone(timezone.utc)


def _normalized_content(value: str) -> str:
    return " ".join(value.split()).casefold()


class MemoryConsolidationJob:
    def __init__(
        self, db_path: Path | str, owner_id: str, llm: JsonLLMProvider, *, clock=None,
        consolidation_time: time = CONSOLIDATION_TIME,
    ):
        if (not isinstance(consolidation_time, time) or consolidation_time.tzinfo is not None
                or consolidation_time.second != 0 or consolidation_time.microsecond != 0):
            raise ValueError("consolidation_time must be a local time with minute precision")
        self.consolidation_time = consolidation_time
        self.db_path = Path(db_path)
        self.owner_id = str(owner_id).strip()
        if not self.owner_id:
            raise ValueError("owner_id must be nonempty")
        self.llm = llm
        self.clock = clock if clock is not None else lambda: datetime.now(timezone.utc)
        if not callable(self.clock):
            raise ValueError("clock must be callable")

    @staticmethod
    def _ledger_key(day: date) -> str:
        return _LEDGER_PREFIX + day.isoformat()

    def _load_ledger(self, day: date) -> dict | None:
        with closing(connect(self.db_path)) as con:
            row = con.execute(
                "SELECT s.value FROM agent_state s JOIN users u ON u.id=s.user_id "
                "WHERE u.qq=? AND s.key=?",
                (self.owner_id, self._ledger_key(day)),
            ).fetchone()
        if row is None:
            return None
        result = json.loads(row[0])
        if not isinstance(result, dict):
            raise ValueError("invalid memory consolidation ledger")
        return result

    def _load_inputs(self, day: date, current: datetime) -> dict:
        with closing(connect(self.db_path)) as con:
            user = con.execute("SELECT id FROM users WHERE qq=?", (self.owner_id,)).fetchone()
            if user is None:
                return {"events": [], "faded": [], "condensed": [], "active": []}
            user_id = int(user[0])
            events = []
            for row in con.execute(
                "SELECT id,type,content,source_type,ts FROM daily_events "
                "WHERE user_id=? AND date=? ORDER BY ts,id",
                (user_id, day.isoformat()),
            ):
                occurred_at = _parse_time(row["ts"])
                if (
                    occurred_at is None
                    or occurred_at > current
                    or row["source_type"] in EXCLUDED_EVENT_SOURCE_TYPES
                ):
                    continue
                events.append(dict(row))

            active = [
                dict(row)
                for row in con.execute(
                    "SELECT id,kind,topic,content,created_at,condensed_at FROM memory_items "
                    "WHERE user_id=? AND scope='user' AND status='active' ORDER BY id",
                    (user_id,),
                )
            ]
            faded = []
            condensed = []
            for item in active:
                if item["kind"] != EXPERIENCE_KIND:
                    continue
                created_at = _parse_time(item["created_at"])
                if created_at is None:
                    continue
                age = current - created_at
                if age >= timedelta(days=FADE_AFTER_DAYS):
                    faded.append(item)
                elif (
                    age >= timedelta(days=CONDENSE_AFTER_DAYS)
                    and item["condensed_at"] is None
                ):
                    condensed.append(item)
            return {
                "events": events,
                "faded": faded,
                "condensed": condensed,
                "active": active,
            }

    @staticmethod
    def _preview_mutations(
        active: list[dict], faded: list[dict], summaries: dict[int, str],
        candidates: list[MemoryCandidate],
    ) -> dict[str, int]:
        faded_ids = {int(item["id"]) for item in faded}
        current: dict[tuple[str, str], str] = {}
        for item in active:
            if int(item["id"]) in faded_ids or item["topic"] is None:
                continue
            content = summaries.get(int(item["id"]), item["content"])
            current[(item["kind"], item["topic"])] = _normalized_content(content)
        counts = {"created": 0, "unchanged": 0, "superseded": 0}
        for candidate in candidates:
            key = (candidate.kind, candidate.topic)
            content = _normalized_content(candidate.content)
            previous = current.get(key)
            if previous is None:
                counts["created"] += 1
            elif previous == content:
                counts["unchanged"] += 1
            else:
                counts["superseded"] += 1
            current[key] = content
        return counts

    def _apply(
        self, day: date, current: datetime, inputs: dict,
        summaries: dict[int, str], candidates: list[MemoryCandidate], result: dict,
    ) -> dict:
        timestamp = utc_text(current)
        with closing(connect(self.db_path)) as con:
            try:
                con.execute("BEGIN IMMEDIATE")
                con.execute(
                    "INSERT INTO users(qq,created_at) VALUES (?,?) ON CONFLICT(qq) DO NOTHING",
                    (self.owner_id, timestamp),
                )
                user_id = int(con.execute(
                    "SELECT id FROM users WHERE qq=?", (self.owner_id,),
                ).fetchone()[0])
                existing = con.execute(
                    "SELECT value FROM agent_state WHERE user_id=? AND key=?",
                    (user_id, self._ledger_key(day)),
                ).fetchone()
                if existing is not None:
                    con.rollback()
                    stored = json.loads(existing[0])
                    if not isinstance(stored, dict):
                        raise ValueError("invalid memory consolidation ledger")
                    return stored

                for item in inputs["faded"]:
                    memory_id = int(item["id"])
                    con.execute(
                        "UPDATE memory_items SET status='faded',faded_at=?,updated_at=? "
                        "WHERE id=? AND user_id=? AND scope='user' AND status='active'",
                        (timestamp, timestamp, memory_id, user_id),
                    )
                    con.execute(
                        "DELETE FROM embeddings WHERE user_id=? AND source_type='memory' AND source_id=?",
                        (user_id, memory_id),
                    )
                for memory_id, summary in summaries.items():
                    con.execute(
                        "UPDATE memory_items SET content=?,condensed_at=?,updated_at=? "
                        "WHERE id=? AND user_id=? AND scope='user' AND status='active'",
                        (summary, timestamp, timestamp, memory_id, user_id),
                    )
                    con.execute(
                        "DELETE FROM embeddings WHERE user_id=? AND source_type='memory' AND source_id=?",
                        (user_id, memory_id),
                    )

                manager = MemoryManager(con)
                for candidate in candidates:
                    mutation = manager.add(
                        self.owner_id,
                        candidate.kind,
                        candidate.content,
                        scope="user",
                        topic=candidate.topic,
                        importance=candidate.importance,
                        source_type="daily_event",
                        source_id=candidate.source_event_id,
                        sources=[MemorySource(candidate.source_event_id, candidate.quote)],
                        now=current,
                    )
                    result[mutation.action] += 1
                payload = json.dumps(result, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
                con.execute(
                    "INSERT INTO agent_state(user_id,key,value,updated_at) VALUES (?,?,?,?)",
                    (user_id, self._ledger_key(day), payload, timestamp),
                )
                con.commit()
                return result
            except Exception:
                if con.in_transaction:
                    con.rollback()
                raise

    async def __call__(
        self, *, now: datetime | None = None, dry_run: bool = False,
        run_date: date | None = None,
    ) -> dict | None:
        if not isinstance(dry_run, bool):
            raise ValueError("dry_run must be bool")
        current = now if now is not None else self.clock()
        utc_text(current)
        current = current.astimezone(timezone.utc)
        local = current.astimezone(SHANGHAI)
        day = run_date if run_date is not None else local.date()
        if type(day) is not date or day > local.date():
            raise ValueError("run_date must be today or a past calendar date")
        if not dry_run and day == local.date() and local.time() < self.consolidation_time:
            return None
        if not dry_run:
            existing = await asyncio.to_thread(self._load_ledger, day)
            if existing is not None:
                return existing

        inputs = await asyncio.to_thread(self._load_inputs, day, current)
        summaries: dict[int, str] = {}
        if inputs["condensed"]:
            response = await summarize_experiences(inputs["condensed"], self.llm)
            summaries = {item.memory_id: item.summary for item in response.summaries}
        candidates: list[MemoryCandidate] = []
        if inputs["events"]:
            response = await extract_memories(inputs["events"], self.llm)
            candidates = list(response.memories)

        result = {
            "date": day.isoformat(),
            "dry_run": dry_run,
            "events": len(inputs["events"]),
            "extracted": len(candidates),
            "created": 0,
            "unchanged": 0,
            "superseded": 0,
            "condensed": len(summaries),
            "faded": len(inputs["faded"]),
        }
        if dry_run:
            result.update(self._preview_mutations(
                inputs["active"], inputs["faded"], summaries, candidates,
            ))
            return result
        return await asyncio.to_thread(
            self._apply, day, current, inputs, summaries, candidates, result,
        )
