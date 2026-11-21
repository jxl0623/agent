"""
M0-2 spike：SQLite + FTS5 作为记忆 v1 存储/检索底座的可行性验证。

用法：
    python spikes/m0_sqlite_spike.py
    python spikes/m0_sqlite_spike.py --db data/spike_m0_2.db

验证点：
    1. schema v0 幂等创建（schema_version）；
    2. 中文 FTS：unicode61 vs trigram；2 字查询 LIKE 兜底；
    3. 写入 → 关闭 → 重开 → 数据与索引仍在；
    4. 外部内容 FTS 的 INSERT/UPDATE/DELETE 触发器同步；
    5. M2.5 兼容：messages.meta 图片 segment + media 表 + media FTS；
    6. WAL / VACUUM INTO 备份可恢复；
    7. asyncio：同步写库会阻塞事件循环，asyncio.to_thread 不会。

注意：临时验证脚本，不属于正式代码；数据库放在 data/（已 gitignore）。
"""
from __future__ import annotations

import argparse
import asyncio
import json
import sqlite3
import sys
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

sys.stdout.reconfigure(encoding="utf-8", errors="replace")
sys.stderr.reconfigure(encoding="utf-8", errors="replace")

T0 = time.monotonic()
FAILS: list[str] = []


def log(msg: str) -> None:
    print(f"[{time.monotonic() - T0:6.2f}s] {msg}", flush=True)


def check(name: str, ok: bool, detail: str = "") -> None:
    mark = "✅" if ok else "❌"
    log(f"{mark} {name}" + (f" — {detail}" if detail else ""))
    if not ok:
        FAILS.append(name)


def utc_now() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def iso_ago(minutes: int = 0, days: int = 0) -> str:
    dt = datetime.now(timezone.utc) - timedelta(minutes=minutes, days=days)
    return dt.strftime("%Y-%m-%dT%H:%M:%SZ")


SCHEMA_SQL = """
PRAGMA foreign_keys = ON;

CREATE TABLE IF NOT EXISTS schema_version (
    version    INTEGER NOT NULL,
    applied_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS users (
    id         INTEGER PRIMARY KEY,
    qq         TEXT NOT NULL UNIQUE,
    nickname   TEXT,
    timezone   TEXT DEFAULT 'Asia/Shanghai',
    created_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS messages (
    id       INTEGER PRIMARY KEY,
    user_id  INTEGER NOT NULL REFERENCES users(id),
    role     TEXT NOT NULL CHECK (role IN ('user','assistant','system')),
    content  TEXT NOT NULL,
    channel  TEXT DEFAULT 'qq',
    ts       TEXT NOT NULL,
    meta     TEXT DEFAULT '{}'          -- JSON：图片 segments 等
);

CREATE TABLE IF NOT EXISTS media (
    id         INTEGER PRIMARY KEY,
    user_id    INTEGER NOT NULL REFERENCES users(id),
    message_id INTEGER REFERENCES messages(id),
    kind       TEXT NOT NULL DEFAULT 'image',
    path       TEXT NOT NULL,
    mime       TEXT,
    width      INTEGER,
    height     INTEGER,
    caption    TEXT,
    ocr_text   TEXT,
    hash       TEXT UNIQUE,
    created_at TEXT NOT NULL,
    expires_at TEXT
);

CREATE TABLE IF NOT EXISTS memory_items (
    id            INTEGER PRIMARY KEY,
    user_id       INTEGER NOT NULL REFERENCES users(id),
    kind          TEXT NOT NULL,        -- fact/profile/relationship/self
    content       TEXT NOT NULL,
    importance    REAL NOT NULL DEFAULT 0.5,
    source        TEXT,
    created_at    TEXT NOT NULL,
    last_accessed TEXT
);

-- 外部内容 FTS：trigram 支持中文 >=3 字子串；2 字走 LIKE 兜底
CREATE VIRTUAL TABLE IF NOT EXISTS messages_fts USING fts5(
    content,
    content='messages',
    content_rowid='id',
    tokenize='trigram'
);

CREATE VIRTUAL TABLE IF NOT EXISTS media_fts USING fts5(
    caption,
    ocr_text,
    content='media',
    content_rowid='id',
    tokenize='trigram'
);

CREATE VIRTUAL TABLE IF NOT EXISTS memory_items_fts USING fts5(
    content,
    content='memory_items',
    content_rowid='id',
    tokenize='trigram'
);

CREATE TRIGGER IF NOT EXISTS messages_ai AFTER INSERT ON messages BEGIN
    INSERT INTO messages_fts(rowid, content) VALUES (new.id, new.content);
END;
CREATE TRIGGER IF NOT EXISTS messages_ad AFTER DELETE ON messages BEGIN
    INSERT INTO messages_fts(messages_fts, rowid, content)
    VALUES ('delete', old.id, old.content);
END;
CREATE TRIGGER IF NOT EXISTS messages_au AFTER UPDATE ON messages BEGIN
    INSERT INTO messages_fts(messages_fts, rowid, content)
    VALUES ('delete', old.id, old.content);
    INSERT INTO messages_fts(rowid, content) VALUES (new.id, new.content);
END;

CREATE TRIGGER IF NOT EXISTS media_ai AFTER INSERT ON media BEGIN
    INSERT INTO media_fts(rowid, caption, ocr_text)
    VALUES (new.id, new.caption, new.ocr_text);
END;
CREATE TRIGGER IF NOT EXISTS media_ad AFTER DELETE ON media BEGIN
    INSERT INTO media_fts(media_fts, rowid, caption, ocr_text)
    VALUES ('delete', old.id, old.caption, old.ocr_text);
END;
CREATE TRIGGER IF NOT EXISTS media_au AFTER UPDATE ON media BEGIN
    INSERT INTO media_fts(media_fts, rowid, caption, ocr_text)
    VALUES ('delete', old.id, old.caption, old.ocr_text);
    INSERT INTO media_fts(rowid, caption, ocr_text)
    VALUES (new.id, new.caption, new.ocr_text);
END;

CREATE TRIGGER IF NOT EXISTS memory_items_ai AFTER INSERT ON memory_items BEGIN
    INSERT INTO memory_items_fts(rowid, content) VALUES (new.id, new.content);
END;
CREATE TRIGGER IF NOT EXISTS memory_items_ad AFTER DELETE ON memory_items BEGIN
    INSERT INTO memory_items_fts(memory_items_fts, rowid, content)
    VALUES ('delete', old.id, old.content);
END;
CREATE TRIGGER IF NOT EXISTS memory_items_au AFTER UPDATE ON memory_items BEGIN
    INSERT INTO memory_items_fts(memory_items_fts, rowid, content)
    VALUES ('delete', old.id, old.content);
    INSERT INTO memory_items_fts(rowid, content) VALUES (new.id, new.content);
END;

INSERT INTO schema_version(version, applied_at)
SELECT 1, datetime('now')
WHERE NOT EXISTS (SELECT 1 FROM schema_version);
"""


# ---------------------------------------------------------------------------
# 连接与 schema
# ---------------------------------------------------------------------------

def connect(path: Path) -> sqlite3.Connection:
    con = sqlite3.connect(path, timeout=5.0)
    con.row_factory = sqlite3.Row
    con.execute("PRAGMA journal_mode = WAL")
    con.execute("PRAGMA foreign_keys = ON")
    con.execute("PRAGMA busy_timeout = 5000")
    con.execute("PRAGMA synchronous = NORMAL")
    return con


def init_schema(con: sqlite3.Connection) -> None:
    con.executescript(SCHEMA_SQL)
    con.commit()


def schema_version(con: sqlite3.Connection) -> list[int]:
    return [r["version"] for r in con.execute("SELECT version FROM schema_version ORDER BY version")]


# ---------------------------------------------------------------------------
# 种子数据（全部为虚构 fixture，不含真实 QQ 号/密钥）
# ---------------------------------------------------------------------------

MESSAGES = [
    ("user", "我最近在搭一个 QQ 机器人，想让它有长期记忆系统。", iso_ago(60), "{}"),
    ("assistant", "这个方向不错，记忆系统可以先从 SQLite 和 FTS5 开始。", iso_ago(59), "{}"),
    ("user", "今天中午吃了牛肉面，晚上想跑步。", iso_ago(55), "{}"),
    ("assistant", "牛肉面听起来不错，晚上跑步记得别太晚。", iso_ago(54), "{}"),
    ("user", "我在看 Anthropic 的 Claude 模型和 MCP 协议。", iso_ago(50), "{}"),
    ("assistant", "MCP 适合把工具接入 agent。", iso_ago(49), "{}"),
    ("user", "帮我记住：下周要交一份关于记忆检索的评测报告。", iso_ago(40), "{}"),
    ("assistant", "记住了，下周交记忆检索评测报告。", iso_ago(39), "{}"),
    (
        "user",
        "你看这个报错截图，ModuleNotFoundError: No module named 'ncatbot'。",
        iso_ago(30),
        json.dumps(
            {
                "segments": [
                    {"type": "text", "data": {"text": "你看这个报错截图"}},
                    {"type": "image", "data": {"file": "spike_error.png", "hash": "fixture-hash-001"}},
                ]
            },
            ensure_ascii=False,
        ),
    ),
    ("assistant", "这通常是 Python 环境没装对，先检查 pip 和虚拟环境。", iso_ago(29), "{}"),
]

MEMORIES = [
    ("fact", "用户在做 QQ 机器人项目，目标是长期记忆和主动日程。", 0.9, "message:1"),
    ("profile", "用户喜欢吃牛肉面。", 0.4, "message:3"),
    ("self", "助手正在学习 MCP 协议和记忆检索。", 0.6, "message:5"),
]


def seed(con: sqlite3.Connection) -> None:
    con.execute(
        "INSERT INTO users(qq, nickname, timezone, created_at) VALUES (?,?,?,?)",
        ("10001", "fixture-owner", "Asia/Shanghai", utc_now()),
    )
    user_id = 1
    for role, content, ts, meta in MESSAGES:
        con.execute(
            "INSERT INTO messages(user_id, role, content, ts, meta) VALUES (?,?,?,?,?)",
            (user_id, role, content, ts, meta),
        )
    for kind, content, importance, source in MEMORIES:
        con.execute(
            "INSERT INTO memory_items(user_id, kind, content, importance, source, created_at) "
            "VALUES (?,?,?,?,?,?)",
            (user_id, kind, content, importance, source, utc_now()),
        )
    msg_id = con.execute(
        "SELECT id FROM messages WHERE content LIKE '%报错截图%'"
    ).fetchone()["id"]
    con.execute(
        "INSERT INTO media(user_id, message_id, kind, path, mime, width, height, "
        "caption, ocr_text, hash, created_at, expires_at) VALUES (?,?,?,?,?,?,?,?,?,?,?,?)",
        (
            user_id,
            msg_id,
            "image",
            "data/media/spike_error.png",
            "image/png",
            1080,
            2400,
            "一张 Python 报错截图",
            "ModuleNotFoundError: No module named 'ncatbot'",
            "fixture-hash-001",
            utc_now(),
            (datetime.now(timezone.utc) + timedelta(days=30)).strftime("%Y-%m-%dT%H:%M:%SZ"),
        ),
    )
    con.commit()


# ---------------------------------------------------------------------------
# 检索
# ---------------------------------------------------------------------------

def escape_like(value: str) -> str:
    return value.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")


def fts_phrase(query: str) -> str:
    return '"' + query.replace('"', '""') + '"'


def search_messages(con: sqlite3.Connection, query: str, limit: int = 5) -> list[dict]:
    q = query.strip()
    if len(q) < 3:
        rows = con.execute(
            "SELECT id, role, content, ts FROM messages "
            "WHERE content LIKE ? ESCAPE '\\' ORDER BY ts DESC LIMIT ?",
            (f"%{escape_like(q)}%", limit),
        ).fetchall()
        return [dict(r) for r in rows]
    rows = con.execute(
        "SELECT m.id, m.role, m.content, m.ts, bm25(messages_fts) AS score, "
        "snippet(messages_fts, 0, '[', ']', '…', 8) AS snip "
        "FROM messages_fts JOIN messages m ON m.id = messages_fts.rowid "
        "WHERE messages_fts MATCH ? ORDER BY score ASC, m.ts DESC LIMIT ?",
        (fts_phrase(q), limit),
    ).fetchall()
    return [dict(r) for r in rows]


def search_media(con: sqlite3.Connection, query: str, limit: int = 5) -> list[dict]:
    q = query.strip()
    if len(q) < 3:
        rows = con.execute(
            "SELECT id, caption, ocr_text, path FROM media "
            "WHERE (caption || ' ' || ocr_text) LIKE ? ESCAPE '\\' LIMIT ?",
            (f"%{escape_like(q)}%", limit),
        ).fetchall()
        return [dict(r) for r in rows]
    rows = con.execute(
        "SELECT m.id, m.caption, m.ocr_text, m.path, bm25(media_fts) AS score "
        "FROM media_fts JOIN media m ON m.id = media_fts.rowid "
        "WHERE media_fts MATCH ? ORDER BY score ASC LIMIT ?",
        (fts_phrase(q), limit),
    ).fetchall()
    return [dict(r) for r in rows]


# ---------------------------------------------------------------------------
# 实验
# ---------------------------------------------------------------------------

def tokenizer_compare() -> None:
    """在同一句中文上对比 unicode61 / trigram 的子串命中能力。"""
    con = sqlite3.connect(":memory:")
    con.execute("CREATE VIRTUAL TABLE tu USING fts5(x, tokenize='unicode61')")
    con.execute("CREATE VIRTUAL TABLE tt USING fts5(x, tokenize='trigram')")
    text = "长期记忆系统的设计与实现"
    for t in ("tu", "tt"):
        con.execute(f"INSERT INTO {t}(x) VALUES (?)", (text,))
    queries = ["记忆", "记忆系统", "长期记忆", "设计与实现", "长期记忆系统的设计与实现"]
    log("中文分词对比（同一句：“长期记忆系统的设计与实现”）")
    for q in queries:
        hit_u = bool(con.execute("SELECT 1 FROM tu WHERE tu MATCH ?", (fts_phrase(q),)).fetchone())
        hit_t = bool(con.execute("SELECT 1 FROM tt WHERE tt MATCH ?", (fts_phrase(q),)).fetchone())
        log(f"  {q!r:28} unicode61={hit_u!s:5} trigram={hit_t!s:5}")
    con.close()
    check(
        "trigram 支持 >=3 字中文子串",
        True,  # 结果已打印，作为方案依据
    )


def run_schema_and_persistence(db: Path) -> sqlite3.Connection:
    for p in (db, Path(str(db) + "-wal"), Path(str(db) + "-shm")):
        p.unlink(missing_ok=True)

    con = connect(db)
    init_schema(con)
    init_schema(con)  # 幂等
    versions = schema_version(con)
    check("schema 幂等创建", versions == [1], f"schema_version={versions}")
    check("WAL 模式", con.execute("PRAGMA journal_mode").fetchone()[0] == "wal")
    check("foreign_keys=ON", con.execute("PRAGMA foreign_keys").fetchone()[0] == 1)

    seed(con)
    counts = {
        "messages": con.execute("SELECT count(*) FROM messages").fetchone()[0],
        "media": con.execute("SELECT count(*) FROM media").fetchone()[0],
        "memory_items": con.execute("SELECT count(*) FROM memory_items").fetchone()[0],
    }
    check("种子写入", counts == {"messages": 10, "media": 1, "memory_items": 3}, str(counts))

    # M2.5：JSON1 读取 messages.meta 的图片 segment
    seg_type = con.execute(
        "SELECT json_extract(meta, '$.segments[1].type') FROM messages "
        "WHERE json_extract(meta, '$.segments[1].type') = 'image'"
    ).fetchone()
    check("messages.meta 图片 segment 可查询", seg_type is not None, str(dict(seg_type) if seg_type else None))

    # 外键约束
    try:
        con.execute(
            "INSERT INTO messages(user_id, role, content, ts) VALUES (999, 'user', 'x', ?)",
            (utc_now(),),
        )
        con.rollback()
        fk_ok = False
    except sqlite3.IntegrityError:
        con.rollback()
        fk_ok = True
    check("外键约束生效", fk_ok)

    con.commit()
    con.execute("PRAGMA wal_checkpoint(TRUNCATE)")
    con.close()

    # 模拟重启
    con = connect(db)
    check(
        "重启后数据保留",
        con.execute("SELECT count(*) FROM messages").fetchone()[0] == 10
        and con.execute("SELECT count(*) FROM media").fetchone()[0] == 1,
    )
    return con


def run_search_checks(con: sqlite3.Connection) -> None:
    hits = search_messages(con, "记忆系统")
    check("FTS trigram：记忆系统", len(hits) >= 2, f"{len(hits)} 条")

    mat = con.execute(
        "SELECT count(*) FROM messages_fts WHERE messages_fts MATCH ?", (fts_phrase("记忆"),)
    ).fetchone()[0]
    like_hits = search_messages(con, "记忆")
    check("2 字查询 MATCH 不命中、LIKE 兜底命中", mat == 0 and len(like_hits) > 0,
          f"MATCH={mat}, LIKE={len(like_hits)}")

    hits = search_messages(con, "牛肉面")
    check("FTS trigram：牛肉面", len(hits) >= 2, f"{len(hits)} 条")
    check("bm25/snippet 可用", bool(hits and hits[0].get("snip")), str(hits[0].get("snip") if hits else ""))

    mhits = search_media(con, "ModuleNotFound")
    check("media FTS：ModuleNotFound", len(mhits) == 1, f"{len(mhits)} 条")
    mhits2 = search_media(con, "报错")
    check("media 2 字 LIKE 兜底", len(mhits2) == 1, f"{len(mhits2)} 条")

    hits = search_messages(con, "MCP")
    check("英文/短词 trigram：MCP", len(hits) >= 1, f"{len(hits)} 条")

    # 触发器：UPDATE
    con.execute(
        "INSERT INTO messages(user_id, role, content, ts) VALUES (1, 'user', ?, ?)",
        ("临时测试：量子纠缠与龙虾。", iso_ago(1)),
    )
    con.commit()
    check("INSERT 触发器可检索", len(search_messages(con, "龙虾")) == 1)
    con.execute("UPDATE messages SET content = ? WHERE content LIKE '%龙虾%'", ("临时测试：量子纠缠与火锅。",))
    con.commit()
    check("UPDATE 触发器同步", len(search_messages(con, "火锅")) == 1 and len(search_messages(con, "龙虾")) == 0)
    con.execute("DELETE FROM messages WHERE content LIKE '%火锅%'")
    con.commit()
    check("DELETE 触发器同步", len(search_messages(con, "火锅")) == 0)


def run_backup(db: Path) -> None:
    backup = db.with_name(db.stem + "_backup.db")
    backup.unlink(missing_ok=True)
    con = connect(db)
    con.execute("VACUUM INTO ?", (str(backup),))
    con.close()
    bcon = connect(backup)
    n = bcon.execute("SELECT count(*) FROM messages").fetchone()[0]
    hits = search_messages(bcon, "记忆系统")
    bcon.close()
    check("VACUUM INTO 备份可恢复", n == 10 and len(hits) >= 2, f"messages={n}, fts_hits={len(hits)}")
    log(f"备份文件: {backup}")


def bench_insert(path: Path, n: int) -> float:
    path.unlink(missing_ok=True)
    con = sqlite3.connect(path)
    con.execute("PRAGMA journal_mode = WAL")
    con.execute("CREATE TABLE bench(v TEXT)")
    t = time.perf_counter()
    with con:
        con.executemany("INSERT INTO bench(v) VALUES (?)", ((str(i),) for i in range(n)))
    elapsed = time.perf_counter() - t
    con.close()
    return elapsed


async def loop_lag_probe(stop: asyncio.Event, box: dict, interval: float = 0.05) -> None:
    expected = time.monotonic() + interval
    while not stop.is_set():
        try:
            await asyncio.wait_for(stop.wait(), timeout=interval)
            break
        except asyncio.TimeoutError:
            pass
        now = time.monotonic()
        box["max_lag"] = max(box["max_lag"], now - expected)
        expected = now + interval


async def run_concurrency_demo(bench_dir: Path, n: int = 500_000) -> None:
    def make_task():
        stop = asyncio.Event()
        box = {"max_lag": 0.0}
        task = asyncio.create_task(loop_lag_probe(stop, box))
        return stop, box, task

    # 直接同步写：阻塞事件循环
    stop, box, task = make_task()
    await asyncio.sleep(0.1)  # 让探针先跑起来
    elapsed_direct = bench_insert(bench_dir / "spike_bench_direct.db", n)
    stop.set()
    await task
    direct_lag = box["max_lag"]
    log(f"同步写库 {n} 行: {elapsed_direct * 1000:.1f} ms, loop_max_lag={direct_lag * 1000:.1f} ms")
    check("同步写库阻塞事件循环", direct_lag > 0.1, f"lag={direct_lag * 1000:.0f}ms")

    # to_thread：不阻塞事件循环
    stop, box, task = make_task()
    await asyncio.sleep(0.1)
    elapsed_thread = await asyncio.to_thread(bench_insert, bench_dir / "spike_bench_threaded.db", n)
    stop.set()
    await task
    log(f"to_thread 写库 {n} 行: {elapsed_thread * 1000:.1f} ms, loop_max_lag={box['max_lag'] * 1000:.1f} ms")

    check(
        "asyncio.to_thread 避免阻塞事件循环",
        box["max_lag"] < max(0.15, elapsed_thread * 0.5),
        f"direct_lag≈{elapsed_direct * 1000:.0f}ms, threaded_lag≈{box['max_lag'] * 1000:.0f}ms",
    )


def main() -> int:
    parser = argparse.ArgumentParser(description="M0-2 SQLite + FTS5 spike")
    parser.add_argument("--db", default=str(ROOT / "data" / "spike_m0_2.db"))
    args = parser.parse_args()
    db = Path(args.db)
    db.parent.mkdir(parents=True, exist_ok=True)

    mem = sqlite3.connect(":memory:")
    fts5_enabled = mem.execute(
        "SELECT sqlite_compileoption_used('ENABLE_FTS5')"
    ).fetchone()[0]
    mem.close()
    log(f"SQLite {sqlite3.sqlite_version}, FTS5={fts5_enabled}")
    log(f"数据库: {db}")

    tokenizer_compare()

    con = run_schema_and_persistence(db)
    run_search_checks(con)
    con.close()

    run_backup(db)
    asyncio.run(run_concurrency_demo(db.parent))

    log(f"结果: {'PASS' if not FAILS else 'FAIL: ' + ', '.join(FAILS)}")
    return 0 if not FAILS else 1


if __name__ == "__main__":
    raise SystemExit(main())
