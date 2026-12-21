"""Exercise real memory/reliability modules with disposable, fictional data."""

import asyncio
from contextlib import closing, suppress
from datetime import datetime, timedelta, timezone
from pathlib import Path
import shutil
import sqlite3
import sys
from tempfile import TemporaryDirectory
from types import SimpleNamespace

if __package__ in {None, ""}:
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

sys.dont_write_bytecode = True

from src.core.backup import create_daily_backup
from src.core.events import EventStore
from src.core.memory_manager import MemoryManager, MemorySource
from src.core.metrics import SHANGHAI, utc_text
from src.core.outbox import OutboxService, STALE_SENDING_SECONDS
from src.core.provenance import MemoryProvenanceResolver
from src.core.scheduler import SchedulerService
from src.core.startup import StartupCompensator
from src.core.usage import UsageRecorder, UsageService, response_tokens
from src.storage.db import LATEST_VERSION, connect, migrate


NOW = datetime(2026, 12, 20, 16, 5, tzinfo=timezone.utc)
OWNER = "fictional-owner"
SNAPSHOT_TABLES = (
    "users", "messages", "memos", "daily_events", "memory_items", "memory_sources",
    "outbox", "job_runs", "llm_usage", "daily_metrics",
)


class DemoClock:
    def __init__(self, now):
        self.now = now

    def __call__(self):
        return self.now


class DemoSender:
    def __init__(self):
        self.fail_next = True
        self.hang_next = False
        self.started = asyncio.Event()
        self.release = asyncio.Event()
        self.attempts = 0
        self.delivered = []

    async def __call__(self, user_id, text):
        assert user_id == OWNER
        self.attempts += 1
        if self.fail_next:
            self.fail_next = False
            raise ConnectionError("fictional-connection-failure")
        if self.hang_next:
            self.hang_next = False
            self.started.set()
            await self.release.wait()
        self.delivered.append(text)


def memory_demo(db_path):
    print("\n[1/4 记忆来源与审计]")
    message = "虚构偏好：喜欢先列清单再阅读。"
    memo = "虚构计划：用清单整理阅读计划。"
    event_time = NOW - timedelta(minutes=30)
    with closing(connect(db_path)) as con, con:
        con.execute("INSERT INTO users(qq,created_at) VALUES (?,?)", (OWNER, utc_text(NOW)))
        uid = con.execute("SELECT id FROM users WHERE qq=?", (OWNER,)).fetchone()[0]
        message_id = con.execute(
            "INSERT INTO messages(user_id,role,content,channel,ts,channel_message_id) "
            "VALUES (?,'user',?,'offline',?,'fictional-message-1')",
            (uid, message, utc_text(event_time)),
        ).lastrowid
        memo_id = con.execute(
            "INSERT INTO memos(user_id,content,created_at) VALUES (?,?,?)",
            (uid, memo, utc_text(event_time)),
        ).lastrowid
        store = EventStore(con)
        event_ids = (
            store.record_event(OWNER, "message", message, event_time, "message", message_id),
            store.record_event(OWNER, "tool", memo, event_time, "memo", memo_id),
        )
        manager = MemoryManager(con)
        linked = manager.add(
            OWNER, "preference", "虚构偏好：阅读前先列清单。", topic="demo-reading",
            sources=[MemorySource(event_ids[0], "先列清单"),
                     MemorySource(event_ids[1], "清单整理")], now=NOW,
        ).memory.id
        unlinked = manager.add(
            OWNER, "fact", "虚构示例：暂无来源的草稿。", topic="demo-unlinked", now=NOW,
        ).memory.id
    resolver = MemoryProvenanceResolver(db_path)
    evidence = resolver.resolve(OWNER, linked)
    assert evidence.status == "resolved" and len(evidence.sources) == 2
    assert [(s.root_type, s.root_id) for s in evidence.sources] == [
        ("message", message_id), ("memo", memo_id),
    ]
    print(f"记忆 {linked}: {evidence.status}，逐字引文已校验（不输出正文）")
    for source in evidence.sources:
        print(f"  event {source.event_id} -> {source.root_type}:{source.root_id} ({source.status})")
    missing = resolver.resolve(OWNER, unlinked)
    assert missing.status == "unlinked" and not missing.sources
    print(f"记忆 {unlinked}: {missing.status}，不编造来源")
    audit = resolver.audit(OWNER)
    counts = [len(getattr(audit, name + "_ids"))
              for name in ("resolved", "partial", "broken", "unlinked")]
    assert audit.total == 2 and counts == [1, 0, 0, 1]
    print("audit: total=2 resolved=1 partial=0 broken=0 unlinked=1")


def outbox_row(db_path, item_id):
    with closing(connect(db_path)) as con:
        return con.execute(
            "SELECT status,attempts,last_error,sending_since FROM outbox WHERE id=?", (item_id,),
        ).fetchone()


async def outbox_demo(db_path):
    print("\n[2/4 outbox 幂等与故障恢复]")
    clock = DemoClock(NOW + timedelta(hours=9))
    sender = DemoSender()
    box = OutboxService(db_path, sender, clock=clock)
    payload = {"text": "虚构离线投递一"}
    item_id = box.enqueue(OWNER, "share", payload, clock(), "fictional-retry")
    duplicate = box.enqueue(
        OWNER, "share", {"text": "虚构重复载荷，不应覆盖首次内容"}, clock(), "fictional-retry",
    )
    assert duplicate == item_id
    try:
        await box.flush()
    except ConnectionError:
        state = outbox_row(db_path, item_id)
        assert tuple(state) == ("failed", 1, "ConnectionError", None)
    else:
        raise AssertionError("the first fictional delivery must fail")
    assert not sender.delivered
    with closing(connect(db_path)) as con:
        assert con.execute("SELECT COUNT(*) FROM outbox").fetchone()[0] == 1
        assert con.execute("SELECT COUNT(*) FROM daily_metrics").fetchone()[0] == 0
    print("重复入队: 同一行；首次断连: failed attempts=1 error=ConnectionError")
    assert await box.flush() == 1
    assert await box.flush() == 0
    assert sender.attempts == 2 and sender.delivered == [payload["text"]]
    assert tuple(outbox_row(db_path, item_id)) == ("sent", 2, None, None)
    print("恢复后: sent attempts=2，成功投递=1，重复 flush 新增投递=0")

    # Move beyond the social interval; the only wait below is event-driven cancellation.
    clock.now += timedelta(minutes=91)
    sender.hang_next = True
    stale_id = box.enqueue(
        OWNER, "share", {"text": "虚构发送中断项"}, clock(), "fictional-stale",
    )
    pending = asyncio.create_task(box.flush())
    try:
        await asyncio.wait_for(sender.started.wait(), timeout=2)
        assert tuple(outbox_row(db_path, stale_id)) == ("sending", 1, None, utc_text(clock()))
    finally:
        pending.cancel()
        with suppress(asyncio.CancelledError):
            await pending
    waiting_id = box.enqueue(
        OWNER, "share", {"text": "虚构队列后续项"}, clock(), "fictional-after-stale",
    )
    since = clock()
    clock.now = since + timedelta(seconds=STALE_SENDING_SECONDS, microseconds=-1)
    assert await box.flush() == 0
    assert outbox_row(db_path, stale_id)[0] == "sending"
    clock.now = since + timedelta(seconds=STALE_SENDING_SECONDS)
    assert await box.flush() == 1
    assert tuple(outbox_row(db_path, stale_id)) == ("failed", 3, "StaleSending", None)
    assert outbox_row(db_path, waiting_id)[0] == "sent"
    assert await box.flush() == 0
    assert sender.delivered == [payload["text"], "虚构队列后续项"]
    with closing(connect(db_path)) as con:
        assert con.execute("SELECT SUM(proactive_sent) FROM daily_metrics").fetchone()[0] == 2
    print("取消后保留 sending；299.999999 秒不重发")
    print("满 300 秒: failed attempts=3 error=StaleSending；未知结果不重发")
    print("同用户队列解阻：后续项 sent；累计成功投递=2、额度计数=2")


async def startup_demo(db_path):
    print("\n[3/4 仅补昨天的内部任务]")
    day = NOW.astimezone(SHANGHAI).date() - timedelta(days=1)
    calls = []

    async def writing(*, now, dry_run, run_date):
        assert now == NOW and not dry_run and run_date == day
        calls.append(("daily_writing", run_date.isoformat()))

    async def dream(*, now, dry_run, run_date):
        assert now == NOW and not dry_run and run_date == day
        calls.append(("daily_dream", run_date.isoformat()))

    with closing(connect(db_path)) as con, con:
        con.execute(
            "INSERT INTO job_runs(job,run_date,started_at,status) VALUES (?,?,?,'running')",
            ("daily_writing", day.isoformat(), utc_text(NOW - timedelta(hours=1))),
        )
        before = {name: con.execute(f"SELECT COUNT(*) FROM {name}").fetchone()[0]
                  for name in ("outbox", "messages", "daily_metrics")}
    scheduler = SchedulerService(db_path, clock=lambda: NOW)
    compensator = StartupCompensator(scheduler, [("daily_writing", writing), ("daily_dream", dream)])
    first = await compensator.run()
    second = await compensator.run()
    assert first == {"date": day.isoformat(), "recovered_running": 1,
                     "outcomes": {"daily_writing": "success", "daily_dream": "success"}}
    assert second == {"date": day.isoformat(), "recovered_running": 0,
                      "outcomes": {"daily_writing": "skipped", "daily_dream": "skipped"}}
    assert calls == [("daily_writing", day.isoformat()), ("daily_dream", day.isoformat())]
    with closing(connect(db_path)) as con:
        rows = con.execute("SELECT run_date,status FROM job_runs ORDER BY job").fetchall()
        assert [tuple(row) for row in rows] == [(day.isoformat(), "success")] * 2
        assert all(con.execute(f"SELECT COUNT(*) FROM {name}").fetchone()[0] == count
                   for name, count in before.items())
    print(f"启动: UTC 16:05 / 上海 00:05；目标日期={first['date']}，回收 running=1")
    print("首次: daily_writing=success -> daily_dream=success")
    print("再次: daily_writing=skipped / daily_dream=skipped；回执仍为 2 行")
    print("假内部任务仅核验调用参数与顺序，不生成真实日记/梦；主动消息新增=0")


def database_snapshot(path):
    with closing(sqlite3.connect(path.resolve().as_uri() + "?mode=ro", uri=True)) as con:
        assert con.execute("PRAGMA integrity_check").fetchall() == [("ok",)]
        assert con.execute("PRAGMA foreign_key_check").fetchall() == []
        versions = tuple(row[0] for row in con.execute("SELECT version FROM schema_version ORDER BY version"))
        assert versions == tuple(range(1, LATEST_VERSION + 1))
        return {name: con.execute(f"SELECT * FROM {name} ORDER BY id").fetchall()
                for name in SNAPSHOT_TABLES if name != "daily_metrics"} | {
                    "daily_metrics": con.execute("SELECT * FROM daily_metrics ORDER BY date,user_id").fetchall(),
                }


def usage_backup_demo(db_path):
    print("\n[4/4 用量、每日备份与恢复校验]")
    recorder = UsageRecorder(db_path, clock=lambda: NOW)
    for kind, prompt, completion, latency in (("chat", 100, 20, 10.0), ("json", 200, 40, 20.0)):
        response = SimpleNamespace(usage=SimpleNamespace(prompt_tokens=prompt, completion_tokens=completion))
        p, c, total = response_tokens(response)
        assert recorder.record(kind, model="fictional-model", task="daily_writing" if kind == "json" else None,
                               prompt_tokens=p, completion_tokens=c, total_tokens=total, latency_ms=latency)
    day = NOW.astimezone(SHANGHAI).date()
    totals = UsageService(db_path).for_day(day).totals
    assert (totals.calls, totals.prompt_tokens, totals.completion_tokens,
            totals.total_tokens, totals.avg_latency_ms) == (2, 300, 60, 360, 15.0)
    print(f"上海日期={day} calls={totals.calls} prompt={totals.prompt_tokens} "
          f"completion={totals.completion_tokens} total={totals.total_tokens} "
          f"avg_latency_ms={totals.avg_latency_ms:.1f}（均为注入计量值）")
    before = database_snapshot(db_path)
    directory = db_path.parent / "backups"
    # Eight synthetic snapshot dates illustrate retention, not eight days of live operation.
    for offset in range(7, -1, -1):
        result = create_daily_backup(db_path, day=day - timedelta(days=offset), backup_dir=directory)
    assert result["status"] == "created" and result["removed"] == 1
    expected = {f"agent-{(day - timedelta(days=i)).isoformat()}.db" for i in range(7)}
    assert {p.name for p in directory.iterdir()} == expected
    repeated = create_daily_backup(db_path, day=day, backup_dir=directory)
    assert repeated["status"] == "skipped" and repeated["removed"] == 0
    restored = db_path.parent / "restored.db"
    shutil.copyfile(directory / result["file"], restored)
    assert database_snapshot(restored) == before == database_snapshot(db_path)
    with closing(connect(restored)) as con:
        assert migrate(con) == LATEST_VERSION
    assert database_snapshot(restored) == before
    assert not list(db_path.parent.glob("*.bak"))
    print(f"备份: {result['file']} created；同日再执行 skipped；恢复 schema=v{LATEST_VERSION}")
    print(f"保留窗口: {day - timedelta(days=6)}..{day}；8 个虚构日期快照 -> 保留 7、删除 1")
    print("恢复校验: integrity_check=ok foreign_key_check=0；关键表一致，migrate 无操作")


async def run_demo(db_path):
    memory_demo(db_path)
    await outbox_demo(db_path)
    await startup_demo(db_path)
    usage_backup_demo(db_path)


def main():
    print("赛博助手离线 showcase：真实模块、固定时钟、临时数据库")
    with TemporaryDirectory(prefix="offline-showcase-") as directory:
        db_path = Path(directory) / "showcase.db"
        with closing(connect(db_path)) as con:
            assert migrate(con) == LATEST_VERSION
        asyncio.run(run_demo(db_path))
    print("\n演示完成：临时文件已清理；全部为离线虚构数据，不代表真机验收。")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
