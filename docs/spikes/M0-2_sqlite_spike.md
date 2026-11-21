# M0-2 Spike 报告：SQLite + FTS5 记忆底座

| 项 | 值 |
|---|---|
| 日期 | 2026-11-21 |
| 状态 | 通过 |
| 环境 | Windows 11 / Python 3.14.7 / SQLite 3.50.4（FTS5 已编译） |
| 脚本 | `spikes/m0_sqlite_spike.py` |
| 数据库 | `data/spike_m0_2.db`（已 gitignore） |
| 结论 | **采用 SQLite + WAL + FTS5 `trigram`；2 字查询用 LIKE 兜底** |

---

## 1. 问题与验收

M1 记忆 v1 需要持久化消息与记忆，并在重启后仍可检索。M0-2 要验证：

1. schema 能否幂等创建、可迁移；
2. 中文能否检索（FTS5 分词是主要风险）；
3. 写入 → 关闭 → 重开 → 数据与索引是否保留；
4. FTS 索引能否随增删改自动同步；
5. 能否兼容 M2.5 的入站图片（`media` 表、图片 segment）；
6. WAL 与备份是否可用；
7. 在 asyncio 机器人里，同步 SQLite 会不会卡事件循环。

验收：**写入 / 检索 / 重启保留**。

---

## 2. Schema v0

脚本创建的最小 schema（生产版在 M1-3 落地）：

| 表 | 关键字段 | 说明 |
|---|---|---|
| `schema_version` | version, applied_at | 迁移版本 |
| `users` | id, qq, nickname, timezone, created_at | 用户 |
| `messages` | id, user_id, role, content, channel, ts, meta | `meta` 存 JSON segments（图片） |
| `media` | id, user_id, message_id, kind, path, mime, width, height, caption, ocr_text, hash, created_at, expires_at | M2.5 入站图片 |
| `memory_items` | id, user_id, kind, content, importance, source, created_at, last_accessed | 长期记忆 |
| `messages_fts` | content | 外部内容 FTS，`trigram` |
| `media_fts` | caption, ocr_text | 图片 caption/OCR 检索 |
| `memory_items_fts` | content | 记忆检索 |

FTS 同步方式：外部内容表 + `AFTER INSERT/UPDATE/DELETE` 触发器；更新/删除使用 FTS5 的 `'delete'` 特殊命令。

连接 PRAGMA：

```sql
PRAGMA journal_mode = WAL;
PRAGMA foreign_keys = ON;
PRAGMA busy_timeout = 5000;
PRAGMA synchronous = NORMAL;
```

---

## 3. 实验结果

### 3.1 中文分词（本机实测）

同一句：`长期记忆系统的设计与实现`

| 查询 | unicode61 | trigram |
|---|---|---|
| `记忆`（2 字） | ❌ | ❌ |
| `记忆系统`（4 字） | ❌ | ✅ |
| `长期记忆` | ❌ | ✅ |
| `设计与实现` | ❌ | ✅ |
| 完整句子 | ✅ | ✅ |

结论：**`unicode61` 把连续汉字当成整词，不能做中文子串检索；`trigram` 支持 ≥3 字子串；2 字查询两种 MATCH 都不行，必须 LIKE 兜底。**

### 3.2 功能与持久化

| 检查项 | 结果 |
|---|---|
| schema 幂等创建 | ✅ `schema_version=[1]` |
| WAL / `foreign_keys=ON` | ✅ |
| 种子写入（10 messages / 1 media / 3 memory） | ✅ |
| `messages.meta` 图片 segment 可查询（JSON1） | ✅ |
| 外键约束 | ✅ 非法 user_id 被拒绝 |
| 关闭 → 重开 → 数据保留 | ✅ |
| FTS `记忆系统` | ✅ 2 条 |
| 2 字 `记忆`：MATCH=0，LIKE=4 | ✅ 符合预期 |
| FTS `牛肉面` + bm25 + snippet | ✅ 2 条，高亮正常 |
| `media_fts`：`ModuleNotFound` / 2 字 `报错` | ✅ 1 条 |
| `MCP`（英文 3 字符） | ✅ 2 条 |
| INSERT / UPDATE / DELETE 触发器同步 | ✅ |
| `VACUUM INTO` 备份并重开检索 | ✅ |
| `PRAGMA integrity_check` / `foreign_key_check` | ✅ ok |
| 三个 FTS 表 `integrity-check` | ✅ |

### 3.3 asyncio 阻塞实验

在事件循环里插入 500,000 行：

| 方式 | 总耗时 | 事件循环最大延迟 |
|---|---|---|
| 直接同步写 | 442.6 ms | **484.2 ms** |
| `await asyncio.to_thread(...)` | 434.0 ms | **13.7 ms** |

结论：**长事务不能直接在事件循环里跑；短事务可以直接跑，长/批量操作必须 `asyncio.to_thread`。**

---

## 4. 对 M1-3 / M1-4 的建议

1. **分词**：`messages_fts` / `memory_items_fts` / `media_fts` 统一用 `tokenize='trigram'`。
2. **短查询**：`len(query) < 3` 时走 `LIKE '%...%' ESCAPE '\'`；必须转义 `%`、`_`、`\`。
3. **FTS 查询**：用户输入不要直接拼进 MATCH；包成带引号的短语并转义内部 `"`，避免语法错误/注入。
4. **时间**：统一存 UTC ISO8601（`YYYY-MM-DDTHH:MM:SSZ`），展示时转 `Asia/Shanghai`；避免本地时间排序问题。
5. **连接**：一个线程一个连接；不要在事务里 `await`；批量写入/重建索引用 `asyncio.to_thread`，在线程内新开连接。
6. **迁移**：`schema_version` 表 + 幂等 SQL；改表前先 `VACUUM INTO` 备份。
7. **备份**：每日 `VACUUM INTO`，保留 7 天；备份后可重开并跑 FTS 查询验证。
8. **M2.5 兼容**：schema 直接带 `media` 表与 `media_fts`；`messages.meta` 用 JSON 存图片 segment；原图放 `data/media/`、30 天保留，不进仓库。
9. **排序 v1**：FTS `bm25` + 时间衰减 + `importance`；接口返回 `source`，为 provenance 留字段。
10. **索引体积**：trigram 索引比 unicode61 大；M1-4 记录 DB 大小，若增长过快再评估。

---

## 5. 已知限制

- 2 字中文查询的 LIKE 是**全表扫描**；消息保留 90 天，量级可接受，但要在 M3 评测中观察。
- `trigram` 不是语义检索；同义词/近义表达仍会漏，M3 用 embeddings 补。
- SQLite 同一时刻只有一个写者；长事务会阻塞其他写。
- FTS 外部内容表依赖触发器；异常恢复后可执行 `INSERT INTO ... VALUES('rebuild')`。
- 本 spike 只验证 schema 与检索，不含 consolidation / provenance / 90 天清理。

---

## 6. 复现方式

```bash
python spikes/m0_sqlite_spike.py
# 指定数据库
python spikes/m0_sqlite_spike.py --db data/spike_m0_2.db
```

预期最后一行：`结果: PASS`。

---

## 7. 对后续任务的影响

- **M1-3** 可直接把本报告的 schema v0 扩成完整 `schema.sql`，加入 `knowledge_notes`、`daily_events`、`outbox` 等表。
- **M1-4** 的检索接口按“最近 + FTS + 重要性”实现；短查询兜底逻辑复用本 spike。
- **M2.5-2** 的 `media` 表与 `media_fts` 已在 schema v0 中预留。
- **M3** 在 trigram/FTS 之上加 embeddings；评测对比 FTS-only 与 hybrid。

---

## 8. 变更记录

| 日期 | 变更 |
|---|---|
| 2026-11-21 | 初版：schema v0、中文分词对比、持久化/触发器/备份/asyncio 实验全部通过 |
