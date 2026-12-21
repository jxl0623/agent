# 赛博助手（Cyber Assistant）

> 一个运行在 QQ 上的主动式 AI 伴侣：长期记忆、主动日程、夜间反思与数字生活。

**当前状态：M2 已在运行实例完成部署与真机验收；M1～M4（含 M3-1～M3-5、M4-1～M4-5）已在隔离开发分支完成。** 开发 schema v13，运行实例仍为 M2（HEAD `3332662`）、正式库仍 schema v8，migration 009–013 未部署。M4-5 回归与文档收尾已完成，已提交 `de1dbbc`（未推送），未部署；M4-1～M4-4 已提交（M4-4 `3b63178`，未推送）。真机验收范围与尚缺路径见 [HANDOFF.md](HANDOFF.md)。

---

## 这是什么

大多数 QQ 机器人是「你问一句，它答一句」。这个项目想做的是一个**有连续性的角色**：

- 它记得你之前说过什么；
- 它有自己的日程：早上推 AI 新闻，晚上陪你回顾今天；
- 它会写日记、做梦，有自己的阅读和长期项目；
- 它不要求你每天在线；消息可以异步处理。

项目同时是一个**个人实验**：先做到自己每天愿意打开，再把真实留存数据和工程实现写成简历项目。所以这里既关心「好不好用」，也关心「记忆召回、调度可靠性、成本」这些可度量的东西。

---

## 当前能力

> 详细状态（代码已写 / 测试通过 / 已接入运行 / 真机验证 / 已提交）见 [`HANDOFF.md`](HANDOFF.md)。README 不再维护第二份状态表。

- **可演示**：QQ 私聊对话、owner 白名单、`/help`、`/clear`、`/status`（已真机验证，命令计数为 1）、每日消息/命令指标（离线通过，命令计数真机已验证）、SQLite 持久化上下文与有限历史召回。
- **已完成真机验收**：新闻抓取/去重/摘要 → news_items → outbox → owner QQ；`/news`、`/simulate morning [--dry-run]`。2026-12-05、2026-12-06 连续两个早上自动早报成功，各 3 条中文带链接，outbox 均 sent、无兜底、无手动 `/news`。
- **调度器已接入生命周期**：窗口/jitter、job_runs 幂等；已注册早报与 30 秒 outbox 轮询；`/status` 显示实际启用状态与下次早报。
- **日事件与夜间功能**：日事件与知识来源追溯（schema v8）；睡前回顾引用 2–3 条 owner 当日原始事件、提出 1–2 个回忆问题，经 outbox 幂等发送；少于两条有效事件不发送。睡前回顾 32 项、日记/日总结 45 项本地测试通过；后者 23:30 内部生成、200–400 字 AI 第一人称、来源引文可追溯，不主动发送；每日阅读 21:00 从三源提要选一条、记录兴趣与可追溯笔记，进入当日日记；READING_ENABLED=false 可关闭。阅读/配置新增 46 项测试通过；梦在 23:45 基于当日事件虚构重组，明确标注并保存来源，`/dream [YYYY-MM-DD]` 仅 owner 私聊查看，新增 53 项测试通过。M2-12 已统一 `now`/`dry_run` 调用；M2.5-1 已验证 yyapi data URL 与远程 HTTPS URL 图片输入，M2.5-2 已完成 media 存储；M2.5-3 入站解析/下载、M2.5-4 视觉 provider 与 M2.5-5 图片聊天接入均已离线验证；M2.5-5 新增 18 项测试，M2.5-6 新增 7 项测试；M2.5-7 新增 20 项测试（额度、媒体缓存、降采样）；当时全量 577 passed、2 skipped（2026-12-02）。2026-12-19 已部署运行实例并完成图片理解真机验收（NapCat 本地路径）；图片 URL 路径仍待验收。
- **下一步**：M4 已完成开发（M1～M4 开发完成），下一步 M5 由 owner 决定；M5-1 等待常开主机，不要自动开始。运行实例/正式库仍 M2 / schema v8，未经 owner 批准不得应用 migration 009–013，不部署、不补过期主动消息。
- **工具离线完成**：M2.6-1～8 已完成六工具及 owner 纯文字聊天接入、审计、四类成功动作进入 daily_events/回顾、安全测试和离线 demo；图片不启用工具。M2.6-8 已于 `e970bb2` 提交；全量 859 passed、2 skipped（新增 63 项，四份新增文件 48 项）；compileall、demo 和 diff check 通过。2026-12-19 已部署并经真实 QQ/LLM 验收（范围见 HANDOFF 部署记录）。

---

## 工具离线 demo

```bat
python scripts/demo_tools.py
```

脚本只用 tempfile 临时 SQLite、固定虚构数据与 fake 工具调用 provider/JSON LLM/网页抓取；演示备忘/提醒、摘要成功与私网/超时安全提示、四条本地新闻、tool_calls 审计、daily_events 工具动作，以及五轮上限（只执行四轮工具）。不读写 data/，不联网、不启动 bot/NapCat/QQ；退出码 0。该 demo 不代替 owner 真机验收。

---

## M3-1 本地 embedding 准备

依赖已精确固定在 `requirements.txt`：`sqlite-vec 0.1.9`、`transformers 5.27.1`、`tokenizers 0.23.3`、`safetensors 0.8.0`、`huggingface-hub 2.8.0`；运行环境沿用既有 `torch 2.14.1+cpu` 与 `numpy 2.5.4`。

模型使用 `BAAI/bge-small-zh-v1.5` revision `7999e1d3359715c523056ef9478215996d62a620`，放在 `data/models/bge-small-zh-v1.5/`，只保留运行必需的 config/tokenizer/vocab/model.safetensors 文件。模型目录在 gitignore 中，不进入仓库；运行时强制 `local_files_only=True`。可通过 `.env` 的 `EMBEDDING_MODEL_PATH` 指向其他本地绝对路径。

```bat
python scripts/embedding_smoke.py --model-path "D:\agent\data\models\bge-small-zh-v1.5"
python scripts/backfill_embeddings.py --db <SQLite路径> --user <QQ> --dry-run
```

回填脚本要求显式 `--db` 与 `--user`，不会隐式选择正式库，也不会自动迁移目标库；目标库必须已升级到最新 schema（v13），否则拒绝执行。`--dry-run` 不加载模型、不写库。当前不得对 `data/agent.db` 执行该命令。

### M3-2 混合检索

`HybridRetriever` 支持 `fts`、`vector`、`hybrid` 三模式和单次模式覆盖；默认 hybrid 综合 FTS、向量、30 天半衰期 recency、importance，并给 `memory_items` 核心层 0.05 bonus。`messages` 与 `knowledge_notes` 属于归档层，消息严格尊重 `/clear` 边界；旧向量通过正文 SHA-256 校验排除。返回值包含各分数组件与命中来源，检索和核心记忆读取均不写库。当前模块未接 `search_memory`/`search_knowledge`、聊天或工具。

### M3-3 记忆 v2 评测

```bat
python -m scripts.eval_memory_v2 --seed --model-path "D:\agent\data\models\bge-small-zh-v1.5"
```

评测使用 92 条全虚构文档、50 道题、固定参考时间和临时 SQLite（当前迁移到 schema v13；已记录的真实结果生成于当时 v9），不读取正式库、不联网、不调用 LLM。真实本地模型结果：fts accuracy@1/recall@5/MRR 为 `0.48/0.70/0.5850`，vector 为 `0.78/0.94/0.8483`，hybrid 为 `0.58/0.90/0.7167`；hybrid 相比 fts 提升 `+0.10/+0.20/+0.1317`。两次运行的 digest、指标与逐题结果一致，三模式跨用户泄漏和 `/clear` 违规均为 0。报告写入 gitignored 的 `data/eval/results/`，且不包含语料、query、答案或用户标识；这衡量证据召回，不是 LLM 回答准确率。

### M3-4 记忆整理与保留

migration 010 将开发 schema 升至 v10，为 `memory_items` 增加 scope/topic/status、替代链、概要/淡出/更新时间及索引。`MemoryManager` 提供按用户和 scope 隔离的 add/update/delete/get/list，同话题新内容替代旧 active 并保留 superseded 行，正文变化或删除同步清理 embedding。混合检索只返回当前 scope 的 active 记忆，embedding 回填只扫描 active 记忆。

未注册的 `MemoryConsolidationJob` 在上海 23:50 后整理 owner 当日事件：严格校验 LLM 抽取的来源事件与逐字引文；experience 满 7 天概要、满 60 天淡出，其他 kind 长期保留；LLM 调用在事务外，记忆变更与单日 ledger 原子提交，dry-run 零写入。本阶段全部测试使用假 LLM 和临时库，不联网、不调用真实 LLM，不改聊天、工具、scheduler 或 bot。

### M3-5 记忆来源追溯

migration 011 将开发 schema 升至 v11，新增 `memory_sources`，为一条记忆保存多个来源事件和逐字引文；旧记忆不回填未知引文。`MemoryManager.add(..., sources=...)` 在写库前校验事件归属、引文和规范来源，created/superseded 同事务写入，unchanged 可跨天追加来源且不覆盖首次引文；update、概要和淡出保留来源，delete 显式清理。

夜间整理现把抽取候选的事件 ID 和 quote 写入来源表。只读 `MemoryProvenanceResolver` 可从新来源表或旧 `memory_items` link 沿 daily_event/knowledge 追到 message、media、news、knowledge、tool_call、memo 或 reminder，并明确报告 resolved/partial/broken/unlinked/not_found；audit 只返回 ID 与计数，不返回正文或引文。新增 29 项离线测试，全量 `1115 passed, 2 skipped`；未接聊天/工具/调度器/bot，未部署；已提交 `5fa6893`（未推送）。

---

## M4-1 调度与 outbox 可靠性

migration 012 将开发 schema 升至 v12，为 outbox 增加可空 `sending_since`。发送认领时记录时间，成功、已知失败或取消 pending/failed 时清空；每次非 dry-run flush 先回收无有效时间戳或已满 300 秒的 sending，写成终态 `failed`、`attempts=3`、`last_error=StaleSending`。这类发送结果未知，因此不自动重发、不补写 sent/pushed_at/事件/社交指标；提醒仅把仍 pending 的 reminder 同步为 missed，并解除同用户队列阻塞。

SchedulerService 已删除全表 running 锁，只按 `(job,run_date)` 在 `BEGIN IMMEDIATE` 中原子认领；同一任务仍不重复执行，failed 可由再次触发重跑，同进程不同任务仍由 `_owner_lock` 串行。不同 SchedulerService 实例可执行不同任务；进程硬退出遗留 running 现由 M4-2 在启动阶段回收。本阶段新增 11 项离线测试；未新增自动调度重试；已提交 `252bcce`（未推送），未部署。

## M4-2 启动补偿与跨天恢复

`SchedulerService.recover_stale_runs()` 在启动阶段把崩溃遗留的所有 running 原子更新为 `failed/StaleRunning`，保留其他终态；随后 `StartupCompensator` 只计算上海昨天，并按 `daily_writing`、`daily_dream` 顺序经现有 `run_job` 补偿。已有 success/skipped 不重跑，failed 可重试；单项异常仅记录类型并继续下一项，无事件时不调用模型但回执为 success。

`bot_main.on_startup` 会等待补偿完成后再注册并启动调度器。补偿不包含早报、睡前回顾、提醒、share、proactive_chat、每日阅读或 memory_consolidation，不调用 outbox/send_text，不追补更早日期，也不为今天预建回执。本轮新增 21 项离线测试，全量 `1147 passed, 2 skipped`；无 migration，开发 schema 仍 v12；已提交 `54f35f5`（未推送），未部署。

## M4-3 离线故障注入

新增 11 项确定性故障注入测试：断网覆盖 outbox 失败重试、三次终态和内部任务连接失败后的次日补偿；超时覆盖发送取消、300 秒 stale 回收和内部任务 TimeoutError；重复覆盖调度认领、QQ 文本/命令、连续启动补偿、idem_key 与并发 flush；跨天覆盖上海日界线、UTC 00:05、任务执行跨午夜、过期主动消息不补发和夜间提醒顺延。

测试同时核对发送次数、attempts/终态、job_runs、日记/总结/梦、指标、事件和 pushed_at，确保不重复发送、补偿日期正确，注入异常文本不入库。全部使用临时 SQLite、假发送器/假 LLM、事件和注入时钟，不访问真实网络/LLM/QQ；未发现业务实现缺陷，未改业务代码。全量 `1158 passed, 2 skipped`；无 migration，schema 仍 v12；已提交 `f28ba88`（未推送），未部署。

## M4-4 用量监控与每日备份

migration 013 / 开发 schema v13 新增 `llm_usage`：统计 chat、tool_chat、json、vision 的调用次数、token 与单次请求耗时；JSON/vision 修复响应分别计量，API 失败不记。记录侧异常不影响原调用，不保存 prompt/响应正文，不内置金额单价。owner `/status` 新增今日 LLM、outbox 队列、近 24 小时失败任务/运行中任务和最近成功备份日期，并保留原调度信息。

只读报告要求显式指定已连续迁移到最新 schema v13 的库，不自动迁移，不输出正文：

```text
python scripts/usage_report.py --db <已迁移临时库路径> --days 7 --end-date 2026-12-20
```

DailyBackupJob 每日上海 04:00 运行，启动时经 job_runs 独立补做当天；不加入仅补昨天 writing/dream 的 StartupCompensator，不发送消息。默认数据库同级 `backups/`（部署后即 `data/backups/`），命名 `agent-YYYY-MM-DD.db`；VACUUM INTO 临时文件，完整性/外键/schema 校验后原子替换。合法同日备份 skipped 不重写；仅清理自身命名、日期合法且早于最近 7 天的普通文件，忽略迁移 .bak、其他文件与目录。dry-run 零文件系统改动。

**手动恢复仅限 owner 批准后**：停 bot 并关闭全部库连接、保留故障现场 → 只读校验所选备份及 schema 与运行代码兼容 → 将 `data/backups/agent-日期.db` 复制覆盖 `data/agent.db`，删除旧库 `-wal` / `-shm` → 离线核对后启动并检查 /status。当前 v13 开发备份不得直接覆盖 v8 正式库。此次仅在临时目录完成恢复演练，未操作运行库。

M4-4 当时新增 68 项离线测试，全量 `1226 passed, 2 skipped`；migration 009–013 未部署；已提交 `3b63178`（未推送），未部署。

## M4-5 回归与文档收尾

2026-12-21 全量回归 `1226 passed, 2 skipped`，compileall 与 git diff --check 通过；本轮仅更新五份指定文档，不改业务代码、测试、接口、状态、schema 或 migration，开发 schema 保持 v13。M4-1～M4-5 开发完成，M4-5 已提交 `de1dbbc`（未推送），未部署；下一步 M5 由 owner 决定，M5-1 等待常开主机，不自动开始。

## 目标架构

```
QQ（手机/PC）
   │ 私聊
   ▼
NapCat（OneBot v11 WebSocket）
   │
   ▼
NcatBot 5.5.11（事件接入）
   │
   ▼
channels/qq.py  →  core/agent.py  →  providers/llm.py
                        ├─ core/memory.py      SQLite + FTS
                        ├─ core/persona.py     人格 / 状态 / 长期项目
                        ├─ core/scheduler.py   窗口 / 幂等 / 补偿
                        └─ jobs/               早报 / 回顾 / 日记 / 兴趣
```

设计约定：

- 接入层只做解析和发送，不直接调 LLM；
- 业务编排在 `core/`，不依赖 NcatBot 事件对象；
- LLM、新闻、embedding 都是可替换的 provider；
- 所有主动消息走 outbox，所有定时任务幂等；
- owner 白名单在入口强制执行。

---

## 设计亮点（部分仍在实现）

- **三层记忆**：事实（备忘/知识/新闻）、关系（用户画像/共同经历）、自我（心情/项目/日记/梦）。M3-1 已完成本地 BGE + sqlite-vec，M3-2 已完成可切换、可解释的 FTS/vector/hybrid 只读检索与 core/archive 分层，M3-3 已完成 50 问真实本地模型消融，M3-4 已完成 scope/status、冲突处理和 7d/60d 保留，M3-5 已完成多来源 provenance 写入与只读审计；尚未接入聊天。
- **主动日程**：早报、睡前回顾、少量自发分享；有安静时段、每日上限、时间窗口抖动、幂等和停机补偿。
- **夜间反思**：日事件总结 → 记忆提炼 → 第一人称日记 → 梦境生成 → 状态更新。日记和梦都基于当天真实事件，不凭空编造。
- **数字生活**：它自己读新闻/论文、写阅读笔记、推进长期项目；这些内容会进入日记和聊天，而不是每天现编。
- **多模态输入**：你发图片/截图，它下载、去重、视觉理解（caption/OCR），结合上下文回应，并作为当天事件进入回顾/日记；原始图只存本地。
- **工具调用（离线开发）**：注册表、参数校验、owner gate、工具循环与 `tool_calls` 审计已完成；备忘/提醒、检索、安全链接总结及新闻筛选已接入 owner 纯文字私聊，图片不启用工具；2026-12-19 已部署运行实例并完成真机验收。get_news 服务仅筛选已收录新闻、不联网，成功查询的工具动作由编排层记录事件。链接抓取逐跳校验公网地址，限制 3 次重定向、2MB、10 秒，不执行 JavaScript。v1 不做 shell/文件写。
- **可评测**：50 问记忆召回测试、FTS-only vs 混合检索消融、调度故障注入、留存指标（打开天数/消息数/主动响应率）。

---

## 快速开始（当前版本）

> 运行目录 `D:\agent` 已于 2026-12-19 部署 M2.5/M2.6 与 M2-7～M2-12 代码（正式库 schema v8）并完成真机验收，NapCat 使用无头运行时（`start_napcat.bat` → `napcat_manual\start_headless.bat`）；隔离开发分支 `codex/m2-7-events` / `D:\agent\temp\m2-7-events` 继续用于后续离线开发，不要再从隔离目录启动第二个 bot。图片 URL 路径及夜间定时任务仍待观察。

### 1. 环境

- Windows 11（当前开发环境）
- Python 3.14+
- QQ NT + 手动版 NapCat
- Windows Terminal（NapCat 二维码需要）

### 2. 安装依赖

```bat
pip install -r requirements.txt
```

### 3. 配置

```bat
copy config.yaml.example config.yaml
copy .env.example .env
```

在 `.env` 中填写密钥与 owner；图片额度默认 20 张/用户/上海日，可用 `MEDIA_DAILY_LIMIT` 修改（0 表示停用图片处理）：

```env
OWNER_QQ=your_qq
OPENAI_API_KEY=your_api_key
OPENAI_BASE_URL=https://www.yyapi.cloud/v1
OPENAI_MODEL=gpt-6.3-astra
```

> `OPENAI_BASE_URL` 必须带 `www`。不要提交 `.env` 或 `config.yaml`。

### 4. 启动

```bat
start_napcat.bat   :: UAC → Windows Terminal → 扫码登录机器人 QQ
start_bot.bat      :: python bot_main.py
```

验证：

```bat
netstat -ano | findstr :3001
python -m pytest -q
```

看到 `Bot 已就绪` 即成功；当前开发分支离线测试为 `1226 passed, 2 skipped`（2026-12-21 M4-5 回归复跑；两个 skipped 为 Windows symlink 权限测试）。运行实例仍未部署 M3 与 M4。用另一个 QQ 私聊机器人测试。

离线召回评测：

```bat
python -m scripts.eval_recall --seed
python -m scripts.eval_recall --db data/agent.db
python -m scripts.eval_memory_v2 --seed --model-path "D:\agent\data\models\bge-small-zh-v1.5"
```

前两条是 M1 关键词证据召回：受控样本库 10/10，正式库只读快照 1/10（样本未完整覆盖且受 `/clear` 边界约束）。第三条是 M3-3 全虚构 50 问三模式消融，只使用临时库与本地模型。两者都不等于模型最终回答准确率；样本来源、指标口径和报告隐私约束见 [评测文档](tests/eval/README.md)。

### 5. 关闭

先关 bot，再关 NapCat / QQ。

---

## 路线图

| 阶段 | 内容 | 状态 |
|---|---|---|
| M0 | 技术验证：NcatBot 调度、SQLite、结构化输出、新闻源 | ✅ 完成（4 个 spike + 方案定稿） |
| M1 | 持久记忆 v1 + owner 白名单 + 对话 | ✅ M1 收尾完成（召回评测、`/status`、每日指标、死代码清理与 M1 代码提交） |
| M2 | 早报 + 睡前回顾 + 日记/梦 + 轻量数字生活 | 已部署（2026-12-19，正式库 v8；M2-1～M2-12 代码上线，早报真机验收完成，回顾/日记/梦/阅读待自然触发观察） |
| M2.5 | 多模态图片 v1（入站）：图片理解/存储/进回顾 | 已部署并完成真机图片理解验收（2026-12-19，本地路径；媒体关联与图片事件通过；URL 路径待验） |
| M2.6 | 工具调用 v1：备忘/提醒、检索、链接总结、新闻筛选 + 审计 | 已部署并完成真机验收（2026-12-19：备忘、提醒送达、链接总结、get_news 空结果→summarize_url、图片；search_* 与 get_news 命中路径未真机验） |
| M3 | 记忆 v2：本地 embedding、混合检索、50 问评测、夜间整理/保留、provenance | 开发完成：M3-1～M3-5 已完成，当时 schema v11（当前开发 v13）；未部署，M3-5 已提交 `5fa6893`（未推送） |
| M4 | 调度可靠性 + 故障注入 + 监控/备份 | 开发完成：M4-1～M4-5 已完成，开发 schema v13；未部署；M4-4 已提交 `3b63178`（未推送），M4-5 已提交 `de1dbbc`（未推送） |
| M5 | 30 天常开实验 + 留存分析 + 简历材料 | 待开始（等待 owner 提供常开主机，由 owner 决定；不自动开始） |

> 30 天实验暂缓：M1～M4 开发已完成；M5-1 仍等待 owner 提供常开主机，获准常开部署后才开始计时。M3/M4 尚未部署，不能将开发完成视为运行验收。

---

## 目录结构

```
.
├─ HANDOFF.md               # 现状/运行/红线/索引（事实来源）
├─ PLAN.md                  # 任务/顺序/验收
├─ bot_main.py              # 当前入口：NcatBot 事件 + 私聊 AI
├─ config.yaml.example      # 脱敏配置模板
├─ .env.example             # 环境变量模板
├─ requirements.txt
├─ src/
│  ├─ config.py             # 应用配置 / owner 白名单 / NapCat YAML 读取
│  ├─ core/
│  │  ├─ conversation.py    # 当前对话编排（SQLite 持久上下文；开发分支文字工具路径）
│  │  ├─ tooling.py         # 六工具注册表/循环工厂
│  │  ├─ tool_events.py     # 成功动作事件与审计来源链
│  │  ├─ memory.py          # 消息存储 / FTS + LIKE 检索 / 事件记录
│  │  ├─ embedding_service.py # embedding 索引、检索与回填编排
│  │  ├─ vector_store.py    # sqlite-vec 元数据与 KNN 存储
│  │  ├─ events.py          # 日事件与去重（隔离分支）
│  │  ├─ outbox.py          # 主动消息队列
│  │  ├─ scheduler.py       # 调度与 job_runs
│  │  ├─ startup.py         # 启动 running 回收与昨天内部任务补偿
│  │  ├─ usage.py           # LLM 用量记录/只读聚合
│  │  ├─ backup.py          # 校验/原子备份/7 天保留
│  │  ├─ news.py            # 新闻排序/摘要
│  │  ├─ review.py          # 睡前回顾选材（隔离分支）
│  │  ├─ daily_writing.py   # 日总结/日记生成（隔离分支）
│  │  ├─ reading.py         # 阅读笔记选材（隔离分支）
│  │  ├─ dreams.py          # 梦生成与校验（隔离分支）
│  │  ├─ dream_commands.py  # /dream 只读查看（隔离分支）
│  │  └─ agent.py           # 目标编排接口（契约）
│  ├─ storage/              # db.py + migrations/001–013（开发 v13；正式库仍 v8，009–013 未部署）
│  ├─ channels/             # QQ DTO/发送契约（未接管运行）
│  ├─ providers/            # 新闻 / JSON LLM / vision / 本地 BGE embeddings
│  ├─ jobs/                 # morning / bedtime / daily_writing / reading / dreams / backup
│  ├─ llm/                  # 当前 LLM 客户端
│  └─ utils/                # logger / napcat_sync
├─ tests/                   # pytest 离线用例
├─ docs/                    # DESIGN / DECISIONS / references / spikes
└─ start_*.bat              # 启动脚本
```

---

## 文档

- **[HANDOFF.md](HANDOFF.md)**：现状、启动/验证、红线、关键决策索引。当前事实来源。
- **[PLAN.md](PLAN.md)**：M0–M5 任务、顺序、依赖、验收标准。
- **[docs/DESIGN.md](docs/DESIGN.md)**：产品/架构/数据模型/关键流程/接口契约。
- **[docs/DECISIONS.md](docs/DECISIONS.md)**：决策日志与理由。
- **[docs/references.md](docs/references.md)**：MaiWeave/dafeiyu/LangBot/Letta/Generative Agents 等项目的「借什么、用在哪」。
- **[Spike 报告](docs/spikes/)**：M0-1 调度、M0-2 SQLite + FTS5、M0-3 结构化 JSON、M0-4 新闻源。

---

## 安全与合规

- `.env`、`config.yaml`、`data/`、`logs/`、`napcat_manual/` 均不提交仓库。
- 本项目通过第三方协议端 NapCat 接入 QQ，存在账号风控/封号风险。**不要使用主号**，并遵守相关服务条款。
- 当前只计划服务一个 owner；不做多用户、不做公开机器人。
- 原始图片仅写入被 `.gitignore` 忽略的 `data/media/`，不得提交仓库；公开演示/截图前还须脱敏图片内容、caption、OCR、QQ 号、token、API key 与聊天内容。

---

## 为什么做这个

想验证一个想法：**AI 助手能不能不只是工具，而是一个有连续记忆和自己的生活节奏的伙伴？**

第一阶段不追求「像人」，而是追求「记得住、有节奏、可度量」：

- 记得住：跨会话记忆、夜间整理、可召回；
- 有节奏：早报、回顾、日记、安静时段；
- 可度量：记忆评测、调度可靠性、留存和成本。

如果这条路线跑通，它会成为一个每天愿意打开的 QQ 伴侣，也会成为一份有真实数据的工程作品。

## 早报验证

`/news` 与 `/simulate morning` 遵守上海时间 08:00–09:30 窗口、每日幂等与额度。`/simulate morning --dry-run` 全天可验证生成，不发送 QQ；命令入口仍记录命令计数与幂等收据。

本地查看真实源/LLM 预览（只使用临时数据库，不启动机器人）：

```bat
python -m scripts.eval_morning
```

报告保存到 `data/eval/results/`，包含预览、原始链接及数据库零改动检查。M2-6 连续两天真实 QQ 投递已于 2026-12-05/06 完成；当前离线测试不代替该验收。
