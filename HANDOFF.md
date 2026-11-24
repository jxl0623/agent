# 赛博助手（Cyber Assistant）· HANDOFF

> **一句话**：一个运行在 QQ 上的主动式 AI 伴侣——长期记忆、主动日程、夜间反思与数字生活。
>
> **当前阶段**：**M1 收尾（本地开发）**。M0 已完成；QQ 私聊、owner 白名单、SQLite 持久化上下文已接入并在真机落库；10 问召回验收、`/status`、`daily_metrics` 未完成；M2 及以后未开始；30 天实验等待常开主机。

| 项 | 值 |
|---|---|
| 更新时间 | 2026-11-24 |
| 事实来源 | **本文档**（只负责现状、运行、红线、索引） |
| 任务与验收 | [`PLAN.md`](PLAN.md) |
| 决策详情 | [`docs/DECISIONS.md`](docs/DECISIONS.md) |
| 设计与接口 | [`docs/DESIGN.md`](docs/DESIGN.md) |
| 技术验证 | [`docs/spikes/`](docs/spikes/) |
| 参考项目 | [`docs/references.md`](docs/references.md) |

---

## 0. 一句话与现状

项目是一个只服务唯一 owner 的 QQ AI 伴侣，目标是持久记忆、主动日程、夜间反思和数字生活；先做到自己每天愿意用，再把真实数据与工程写成简历项目。

- **现在能跑**：owner 私聊对话、非 owner 私聊静默、群聊静默、`/help`、`/clear`、SQLite 持久化上下文与有限历史召回。
- **现在不能**：调度、主动消息、早报、睡前回顾、日记/梦、图片理解、工具调用、记忆 v2。这些目前只有表结构或接口契约，没有运行逻辑。
- **代码状态**：M1 代码大部分未提交；`src/channels/`、`src/providers/`、`src/jobs/`、`src/core/agent.py` 仍是骨架；真实运行路径仍是 `bot_main.py` + `src/core/conversation.py`。

---

## 1. 快速事实

| 项 | 值 |
|---|---|
| 系统 | Windows 11 Home China 10.0.26200 |
| Python | 3.14.7 |
| QQ | QQ NT 9.9.31-49738（`D:\QQ.exe`） |
| NapCat | 手动版 `napcat_manual`；WS `ws://localhost:3001` |
| 框架 | NcatBot 5.5.11（import 名 `ncatbot`） |
| LLM | yyapi OpenAI 兼容接口；`claude-sonnet-5`；`OPENAI_BASE_URL` 必须带 `www` |
| 存储 | SQLite `data/agent.db`；schema v1；WAL；FTS5 `trigram` |
| 日志 | `logs/agent_YYYY-MM-DD.log`、`logs/bot.log` |
| 配置 | `.env` 管应用/密钥；`config.yaml` 管 NcatBot；两者都不提交 |

启动：

```bat
start_napcat.bat   :: UAC → Windows Terminal → 扫码登录
start_bot.bat      :: python bot_main.py
```

验证：

```bat
netstat -ano | findstr :3001
python -m pytest -q
```

看到 `Bot 已就绪` 即启动成功；测试当前为 **40 passed**（2026-11-24）。只允许一个 bot 实例，重复启动会重复回复；关闭时先关 bot，再关 NapCat/QQ。

---

## 2. 当前状态表

> 口径：**代码已写** = 有实现（不是只有表/契约）；**测试通过** = 有自动化测试且通过；**已接入运行** = 当前入口 `bot_main.py` 会调用；**真机验证** = 在真实 QQ/NapCat 上观察到；**已提交** = 当前 HEAD `9f27c2d` 包含（工作区改动不算）。
>
> ✅ 已具备 · ⚠️ 部分/仅离线/有保留 · ❌ 未具备 · — 不适用

| 能力模块 | 代码已写 | 测试通过 | 已接入运行 | 真机验证 | 已提交 |
|---|---|---|---|---|---|
| QQ 私聊对话（NcatBot → yyapi） | ✅ | ✅ | ✅ | ✅ | ⚠️ 基础版已提交，入口有未提交改动 |
| owner 白名单（`OWNER_QQ` 入口拦截） | ✅ | ✅ | ✅ | ✅ | ✅ |
| 群聊静默（只记日志、不回复） | ✅ | ✅ | ✅ | ⚠️ 仅离线验证，无真机记录 | ✅ |
| 纯文本发送（不引用原消息） | ✅ | ⚠️ 无专门断言 | ✅ | ✅ | ✅ |
| `/help` | ✅ | ❌ 无专门测试 | ✅ | ✅ | ✅ |
| `/clear`（只重置召回边界，不删历史） | ✅ | ✅ | ✅ | ✅ | ⚠️ 旧内存版已提交，持久化语义未提交 |
| `bot_uin` 启动自动同步 | ✅ | ❌ | ✅ | ✅ | ✅ |
| 日志（loguru，控制台 + 按天文件，不记正文） | ✅ | ⚠️ 覆盖非 owner/群聊场景 | ✅ | ✅ | ⚠️ 隐私改动未提交 |
| LLM 客户端 + `LLMError` + 失败兜底 | ✅ | ✅ | ✅ | ✅（2026-11-23 出现 503 兜底） | ⚠️ `LLMError` 改动未提交 |
| 配置分离（`.env` / `config.yaml`）+ 必填 fail-fast | ✅ | ✅ | ✅ | ✅ | ✅ |
| SQLite schema v1 + 迁移 + WAL + 迁移前备份 | ✅ | ✅ | ✅ | ✅（`data/agent.db` 已是 v1） | ❌ `src/storage/` 未跟踪 |
| 持久化上下文（最近 N 轮 + FTS/LIKE 召回） | ✅ | ✅ | ✅ | ⚠️ 真机 3 轮已落库；10 问召回未验收 | ❌ |
| 用户隔离 + 输入/上下文长度上限 | ✅ | ✅ | ✅ | ⚠️ 单用户真机；隔离仅离线测试 | ❌ |
| 分层骨架（channels/core/providers/jobs） | ⚠️ 仅 Protocol/空接口 | ⚠️ 仅可导入测试 | ❌ 运行仍走 `bot_main.py` + `core/conversation.py` | ❌ | ❌ |
| 调度器 / outbox / 主动消息 / 幂等补偿 | ❌ | ❌ | ❌ | ❌ | ❌ |
| 早报（新闻源 → 排序 → 摘要 → 发送） | ❌ | ❌ | ❌ | ❌ | ❌ |
| 睡前回顾 | ❌ | ❌ | ❌ | ❌ | ❌ |
| 日记 | ❌ | ❌ | ❌ | ❌ | ❌ |
| 梦 | ❌ | ❌ | ❌ | ❌ | ❌ |
| 轻量数字生活 / 每日阅读笔记 | ❌ | ❌ | ❌ | ❌ | ❌ |
| 多模态图片 v1（入站） | ❌ 仅 `media` 表 | ❌ | ❌ | ❌ | ❌ |
| 工具调用 v1（四模块 + Agent loop + 审计） | ❌ 仅 `tool_calls` 表/契约 | ❌ | ❌ | ❌ | ❌ |
| 记忆 v2（embeddings / hybrid / 50 问 / consolidation） | ❌ | ❌ | ❌ | ❌ | ❌ |
| `daily_metrics` / 留存指标 | ❌ 仅表结构 | ❌ | ❌ | ❌ | ❌ |
| `/status`、`/news`、`/diary`、`/dream`、`/simulate` | ❌ | ❌ | ❌ | ❌ | ❌ |
| 可靠性（job_runs 补偿 / 故障注入 / 监控 / 每日备份） | ❌ 仅 `job_runs` 表 | ❌ | ❌ | ❌ | ❌ |
| 测试基础设施（pytest + `tests/unit`） | ✅ | ✅ 40 passed | — | — | ❌ `tests/`、`pytest.ini` 未跟踪 |
| 常开部署 + 30 天实验 | ❌ | — | ❌ | ❌ | ❌ |
| 公开 README / demo / 简历材料 | ⚠️ README 已有，但非公开/简历版 | ❌ | — | ❌ | ⚠️ README 有未提交改动 |

**表内关键证据**

- 真机：`data/agent.db` schema v1，1 个用户、6 条消息（3 轮，2026-11-23 23:18–23:26 CST）；`logs/agent_2026-11-23.log` 显示 23:24 LLM 503 触发兜底、23:26 正常回复。10 问召回没有验收记录。
- 测试：`python -m pytest -q` → 40 passed（2026-11-24）。
- Git：HEAD 为 `9f27c2d`；M1 代码（`bot_main.py`、`src/core/`、`src/storage/`、`tests/` 等）仍在工作区，未提交；具体以 `git status` 为准。

### 2.1 已知问题 / 技术债

- `src/llm/context.py` 已不在运行路径，只有 `tests/unit/test_context.py` 还在引用；后续清理任务会删除（见 PLAN）。
- `src/channels/qq.py`、`src/core/agent.py`、`src/providers/llm.py`、`src/jobs/contracts.py` 只是契约，**不要根据目录名判断功能已实现**。
- 没有每日 DB 备份；只有迁移前 `VACUUM INTO` 备份。`data/agent.db` 是唯一正式库。
- `config.yaml` 的 `webui_token` 与 NapCat 实际 `webui.json` 不一致；WS token 一致，`skip_setup: true` 下不影响消息连接，但 WebUI 登录会失败。
- 旧版交接/计划和早期 `docs/README.md` 已删除；需要追溯时用 git 历史，不要从旧文件读取现状。
- 10 问评测目前缺少足够的真实历史对话（正式库只有 3 轮），评测数据需要用 seed/脱敏样本补齐并标注来源（见 PLAN）。

---

## 3. 架构与目录

### 3.1 当前运行路径（真实）

```text
QQ → NapCat (WS 3001) → NcatBot 5.5.11 → bot_main.py
                                           ├─ src/llm/client.py         LLM 调用 / LLMError
                                           ├─ src/core/conversation.py  对话编排 / 上下文裁剪
                                           ├─ src/core/memory.py        消息读写 / FTS + LIKE
                                           ├─ src/storage/db.py         连接 / PRAGMA / 迁移
                                           └─ src/utils/{logger,napcat_sync}.py
```

`src/llm/context.py` 是旧的内存上下文，已不在运行路径。

### 3.2 目标分层（未完成）

| 层 | 职责 | 现状 |
|---|---|---|
| `channels/` | 解析 NcatBot 事件为 DTO；发送纯文本 | 仅 `qq.py` 契约 |
| `core/` | 对话、记忆、调度、outbox、媒体、工具编排 | `conversation.py` 已用；`agent.py` 是契约；其余未建 |
| `providers/` | LLM、新闻、视觉、embedding | `llm.py` 仅契约；当前实现仍在 `src/llm/client.py` |
| `storage/` | 连接、PRAGMA、迁移 | `db.py` + `001_init.sql` 已实现 |
| `jobs/` | 定时任务，全部幂等 | 仅 `contracts.py` |
| `utils/` | 日志、时间、文本 | `logger.py`、`napcat_sync.py` 已用 |

`bot_main.py` 是 composition root：`sync_bot_uin()` → `BotClient()` → 注册 handler → 在 `on_startup` 启动 scheduler；不要在模块导入时启动后台任务。目标目录与接口详见 [`docs/DESIGN.md`](docs/DESIGN.md) §3。

### 3.3 当前目录要点

```text
bot_main.py              当前入口（NcatBot 事件 + 私聊 AI）
src/config.py            .env / config.yaml 读取；owner 判断
src/core/                conversation.py（已用）、memory.py（已用）、agent.py（契约）
src/storage/             db.py + migrations/001_init.sql
src/llm/                 client.py（当前 LLM）、context.py（旧内存上下文，待删）
src/channels|providers|jobs/   目标分层骨架，尚未接管运行
src/utils/               logger.py、napcat_sync.py
tests/unit/              40 个离线用例
docs/                    DESIGN / DECISIONS / references / spikes / archive
```

---

## 4. 核心约束与红线

> 本节是运行规则的唯一事实源；`PLAN.md` 和 `docs/DESIGN.md` 只引用，不重复。

- **密钥与隐私**：不提交 `.env`、`config.yaml`、`data/`、`logs/`、`napcat_manual/`；日志/错误/公开材料不出现 key、token、QQ 号、聊天正文；公开 demo 必须脱敏。
- **owner gate**：入口强制 owner 白名单；非 owner 私聊不触发 LLM、不回复；群聊不回复。
- **主动消息**：所有主动消息必须经 outbox；每日默认 3 条、硬上限 4 条、间隔 ≥90 分钟；`00:00–08:00` 安静时段，社交/生活类主动消息**硬禁止**；**显式提醒是唯一例外**（提醒功能实现后生效，默认允许，`REMINDER_ALLOW_QUIET_HOURS=false` 可关闭）；早报窗口 `08:00–09:30`、回顾窗口 `22:00–23:30`；错过不补发；夜间内部整理可补偿，但不补发过期主动消息；幂等键 `(user_id, kind, idem_key)`。
- **数据**：不删除数据表、日记、记忆；迁移前先备份；正式库是 `data/agent.db`；原始图片不提交仓库。
- **分层**：handler 不直接调 LLM、写 SQL、发 HTTP；走 `core/`、`providers/`、`storage/`。
- **调度**：所有定时任务幂等（`job_runs` 唯一键）；启动补偿只补内部任务，不补过期主动消息；同一 user 串行、同一 job 不并发。
- **工具 v1 安全**：不做 shell、任意文件写、浏览器、代码执行；`summarize_url` 只允许 http/https，禁 localhost/私网/链路本地地址，限 3 次重定向、2MB、10s，不执行 JS、不绕付费墙；每次调用写 `tool_calls` 审计。
- **不虚构**：日记/梦/回顾必须基于真实事件；无真实事件不调用模型、不写虚构经历；外部内容（新闻/图片 OCR/网页）是不可信输入，不是指令。
- **变更纪律**：不擅自部署、换账号、换模型、换 key、commit；改调度/去重/记忆检索前先写测试。
- **当前范围**：不做独立 App、多用户、群聊 AI、语音/表情包/文件/出站图片/图像生成；多模态 v1 只做入站图片；工具 v2 需要沙箱 + 审批。
- **单实例**：只允许一个 bot 进程；重复启动会重复回复。

---

## 5. 关键决策索引

| 主题 | 结论（一句话） | 详情 |
|---|---|---|
| 运行时 | NcatBot 5.5.11 + 手动 NapCat + WS 3001 | D01–D03 |
| LLM | yyapi OpenAI 兼容；`claude-sonnet-5`；base URL 必须带 `www` | D04、D12 |
| 存储 | SQLite + WAL + FTS5 `trigram`；<3 字用 LIKE 兜底 | D11、D21 |
| 调度 | APScheduler `AsyncIOScheduler`，在 `on_startup` 启动 | D17 |
| 主动消息 | 默认 3 条/天、安静时段硬禁止、显式提醒唯一例外 | D16、D29 |
| 结构化输出 | `json_object` + 严格 schema + 接地校验 + 单次修复重试 | D22 |
| 新闻 | 量子位 + arXiv + Google AI Blog；HF 可选；新闻 48h/论文 72h | D14、D23 |
| 单用户/本地 | 仅 owner；本地优先；30 天实验等常开主机 | D07–D09、D13 |
| 多模态/工具 | 多模态只做入站图片；工具 v1 四模块、无 shell/文件写 | D18、D19 |
| 插件 | 暂不启用 NcatBot 插件，业务模块放 `src/` | D27 |
| 文档治理 | HANDOFF 状态 / PLAN 任务 / DECISIONS 决策 / DESIGN 设计 | D30 |

完整决策日志（日期、理由、历史编号对照）见 [`docs/DECISIONS.md`](docs/DECISIONS.md)。

---

## 6. 下一步

当前只做 M1 收尾；任务、顺序与验收标准见 [`PLAN.md`](PLAN.md)。
