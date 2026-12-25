# 赛博助手 · PLAN

> 本文档只回答：**接下来做什么、按什么顺序做、什么算做完**。
> 现状见 [`HANDOFF.md`](HANDOFF.md)；设计见 [`docs/DESIGN.md`](docs/DESIGN.md)；决策见 [`docs/DECISIONS.md`](docs/DECISIONS.md)；硬约束见 HANDOFF §4，本文不重复。

| 项 | 值 |
|---|---|
| 版本 | v2.3 |
| 更新 | 2026-12-25 |
| 当前里程碑 | **M1～M4 已部署；M6 自我感知与 T1–T8b、owner 专用 `/qzone post` 开发完成（最新 HEAD `102a8c5`，全量 1925 passed、2 skipped，运行库/开发 schema v14；本地比远端 `fcc126f` 多 2 个提交待 push）；运行中进程尚未加载 `3c0f096`/`fcc126f`/`102a8c5`；M5-3～M5-4 材料已完成；M5-1 `[!]` 等待主机，30 天实验未开始** |
| 当前第一优先 | **内部文档已同步（PLAN/HANDOFF/DESIGN/DECISIONS/SELF_AWARENESS_PLAN）；待 owner 明确批准 push 2 个提交、重启 bot、调整宿舍 `.env` 并做真机验收（含 `/qzone post --dry-run` 与实际发表）；M5-1 继续 `[!]` 等待常开主机，30 天实验未开始** |
| 事实来源 | 任务/顺序/验收：本文档；现状：HANDOFF；设计：DESIGN；决策：DECISIONS |

状态标记：`[ ]` 未开始 · `[~]` 进行中 · `[x]` 已完成 · `[!]` 阻塞。

执行规则：

1. **一次只做一个任务**；每个任务独立验收，不做顺手重构。
2. 完成一个任务：更新本文档状态 + 更新 HANDOFF 状态表；不要把任务进度写进 HANDOFF。
3. 调度、去重、记忆检索相关任务必须先写测试。
4. **commit 只在 owner 明确要求时执行**；不提交 `.env`、`config.yaml`、`data/`、`logs/`。
5. 阻塞时标 `[!]`，写清原因和需要 owner 做什么。

---

## 0. 当前里程碑目标

**M1～M4 已部署到本地运行实例（2026-12-21，运行实例代码 `b6a065e`）；M6 自我感知与人设改造（T1–T5、F1–F3、T6、T8a、T7a、T7b、T8b）与 owner 专用 `/qzone post` 已全部实现并提交（`8678483`–`fcc126f`、`102a8c5`；`fcc126f` 已推送，`301d22e`/`102a8c5` 待 push），全量离线测试 1925 passed、2 skipped。** 运行库与开发均为 schema v14（migration 014 已在上一批应用）；运行中 bot 进程启动于 2026-12-25 11:38，尚未加载之后的 `3c0f096`/`fcc126f`/`102a8c5`（T8b 两项默认关闭；`/qzone post` 尚未加载）。M5-3～M5-4 材料已完成、未对外发布。内部文档已同步；push、重启加载、宿舍 `.env` 调整与真机验收待 owner 明确批准。M5-1 继续 `[!]` 等待常开主机，30 天实验未开始。

**历史记录（M1/M2 验收与 2026-12-19 部署检查点；以下不是当前阶段描述）**：

**M1 已完成；owner 已明确授权进入 M2，一次只做一个任务。** M1-12 入站消息幂等已完成；M1-6/7 的 10 问关键词证据召回验收已完成（受控样本库 10/10，正式库只读快照 1/10；正式库缺完整样本且受 `/clear` 边界约束，两者分别报告，不代表 LLM 最终回答准确率）。M1-8 owner-only `/status` 已通过真机验证；M1-9 `daily_metrics` 离线验收通过，真机已观察到命令计数为 1，成功对话后的消息计数待验证（2026-11-25 普通消息遇到上游 503 并触发兜底）；M1-10 清理死代码与文档指针已完成；M1-11 已获 owner 批准并提交为 `2101d0c`（未推送）。M2-1 新闻源适配器、M2-2 新闻规范化与去重、M2-3 新闻排序与中文摘要、M2-4 outbox、M2-5 调度器已完成；M2-1～M2-5 已提交为 `870058e`（未推送）；M2-6 代码和离线验收完成；2026-12-05、2026-12-06 连续两个早上真实 QQ 自动早报成功（各 3 条中文带链接、outbox sent、无兜底、无手动 `/news`），M2-6 已完成。owner 于 2026-11-27 要求验收期间继续开发；2026-12-19 owner 明确批准部署检查点后，运行实例已从 `130aed9` 部署新代码（到 `beb3380`），正式库升级 v8 并完成真机验收；2026-12-19 M3-1 已获批准并在隔离开发分支完成，开发 schema 升至 v9，正式库仍为 v8，后续部署仍需 owner 批准。2026-11-28 手动 `/news` 与 2026-11-29 单日自动早报只保留为历史观察，不计入验收；M2-6 已于 2026-12-05/06 连续两天完成。

---

## 1. 任务拆解与验收

### M0 — 技术验证（已完成，2026-11-21）

M0-1 调度、M0-2 SQLite + FTS5、M0-3 结构化 JSON、M0-4 新闻源 4 个 spike 已通过；方案定稿见 [`docs/DESIGN.md`](docs/DESIGN.md)。报告在 [`docs/spikes/`](docs/spikes/)。不再展开任务，也不在本文档重复 spike 结论。

### M1 — 记忆 v1 + 对话（已完成）

| ID | 任务描述 | 依赖条件 | 验收标准 | 状态 |
|---|---|---|---|---|
| M1-1 | 建立 `channels/core/providers/storage/jobs` 契约与目录，不接管运行 | M0 | 契约可导入；现有 bot 行为不变；pytest 通过 | `[x]` 2026-11-23 |
| M1-2 | 入口 owner 白名单：`OWNER_QQ` 必填；非 owner 不触发 LLM | M1-1 | 非 owner 私聊无回复、无 LLM；owner 正常；单测 + 真机记录 | `[x]` 2026-11-23 |
| M1-3 | SQLite schema v1 + FTS + 触发器 + 迁移前备份 | M0-2 | 所有表/索引/FTS 创建；迁移可重复；非空库迁移前生成 `.bak`；测试通过 | `[x]` 2026-11-23 |
| M1-4 | 消息存储与检索：按用户写入、最近记录、FTS 短语、<3 字 LIKE | M1-3 | add/recent/search 可用；用户隔离、截断、特殊字符测试通过 | `[x]` 2026-11-23 |
| M1-5 | 对话接入持久记忆：启动迁移；`ConversationService` 用 SQLite；`/clear` 只设召回边界；输入/上下文上限；LLM 失败不写库 | M1-4 | 重启后恢复最近上下文；`/clear` 不删历史；真机至少 1 轮落库；离线测试通过 | `[x]` 2026-11-23（真机 3 轮） |
| M1-12 | 入站消息幂等：migration 002 给 `messages` 加 `channel_message_id` + 部分唯一索引 `(channel, channel_message_id)`；`add_message/add_turn` 接收 message_id；重复投递丢弃；检索在存储当前消息前完成 | M1-5 | 重复投递只 1 行、不触发 LLM/事件/回复；`find_message` 先查重；旧 NULL 行不受影响；迁移可重复；测试通过 | `[x]` 2026-11-24（50 tests） |
| M1-6 | 建立 10 问评测集：问题、期望答案、来源、类别；真实对话优先，不足用 seed/脱敏样本并标注 | M1-5、M1-12 | `tests/eval/recall_cases.json` 10 条；字段完整；仓库内无真实 QQ、密钥、未脱敏私聊 | `[x]` 2026-11-25（3 条脱敏真机测试 + 7 条 seed） |
| M1-7 | 实现召回评测脚本并跑出结果：读取 case、检索上下文、判定答案；只读正式库 | M1-6 | 可重复运行；≥8/10 正确；报告写 `data/eval/results/`（gitignored）；不修改正式库 | `[x]` 2026-11-25（受控样本库 10/10；正式库快照 1/10，样本未完整覆盖） |
| M1-8 | `/status`：owner-only，显示消息总数、最后对话时间、今日计数、调度/outbox 状态（未启用则明确写“未启用”） | M1-12 | owner 可用；非 owner 拒绝；不泄露正文/密钥；单测通过 | `[x]` 2026-11-25（离线及 owner 真机通过） |
| M1-9 | `daily_metrics` v1：user/assistant 消息与命令计数按 `Asia/Shanghai` 日期 upsert | M1-12 | 计数正确；重复执行不重复累加；注入时钟测试通过 | `[x]` 2026-11-25（最终基线 97 passed；真机命令计数已验证，成功对话消息计数待验证） |
| M1-10 | 清理死代码与文档指针：删除 `src/llm/context.py` 及对应测试；更新 README/文档链接 | M1-5 | grep 无运行引用；pytest 全绿；文档链接有效 | `[x]` 2026-11-25（97 tests，引用检查通过） |
| M1-11 | 提交 M1 代码：每个任务验收后请求 owner 批准；至少在本里程碑结束前提交全部 M1 代码 | M1-12、M1-7、M1-8、M1-9、M1-10 | owner 批准；`git status` 仅剩忽略项；HEAD 上 pytest 全绿；不含 `.env`/`config.yaml`/`data/`/`logs/` | `[x]` 2026-11-25（owner 批准并提交至 `2101d0c`，未推送） |

**M1 执行顺序（已全部完成）**：M1-12 → M1-6 → M1-7 → M1-8 → M1-9 → M1-10 → M1-11。M2 已获 owner 授权，继续按当前优先项逐项执行。

### M2 — 早报 + 睡前回顾/日记

> 主动消息/安静时段/上限/outbox 的硬规则见 HANDOFF §4；本表只写任务和验收。
> 本表 `[x]` 表示任务完成并通过测试；M2.5/M2.6 及 M2-7～M2-12 已于 2026-12-19 部署到运行实例（见 HANDOFF 部署与真机验收记录）；M2-6 已完成连续两天真实 QQ 验证。M3/M4 后续已于 2026-12-21 部署到运行实例（见 HANDOFF §0）；M3 检索/整理当时未接线，T8b 已于 2026-12-25 在默认关闭配置下接入（见 M6 节）。

| ID | 任务描述 | 依赖条件 | 验收标准 | 状态 |
|---|---|---|---|---|
| M2-1 | `providers/news.py` 源适配器：量子位、arXiv、Google AI Blog；HF 可选 | M0-4 | 3 源各 ≥1 条；单源失败不影响整体；mock 测试 | `[x]` 2026-11-25（本地 HTTP/RSS/Atom 测试 9 项；真实三源 10/10/20 条；全量 106 passed） |
| M2-2 | 新闻规范化 + 去重：canonical URL、标题指纹、tracking 清理 | M2-1 | URL/标题重复项合并；测试通过 | `[x]` 2026-11-25（新增 20 项测试；全量 126 passed；真实三源 40 条完成规范化，本次无自然重复） |
| M2-3 | 新闻排序 + 中文摘要 JSON：title/summary/why/source/url | M0-3、M2-2 | schema 校验通过；10 次 ≥9 次可解析；URL 逐字接地、无编造 | `[x]` 2026-11-25（新增 24 项测试；全量 150 passed；真实候选 40 条，10/10 首次通过 schema 与接地校验；标题/来源/URL 原样保留） |
| M2-4 | `outbox`：表/迁移（status、attempts）、enqueue/flush、kind-specific 幂等键、社交额度/间隔、提醒例外 | M0-1、M1-3 | 社交类重复 flush 只发一次；不同 `reminder_id` 同日可发且不受 90 分钟间隔；安静时段社交不发、提醒发（关闭时顺延 08:00）；`sent` 才计额度；`missed/skipped/cancelled` 不重发；job_runs 与 outbox 状态分离；单测通过 | `[x]` 2026-11-25（新增 56 项；全量 206 passed；临时库 v1/v2→v3、备份/回滚及本地 HTTP 发送验证通过；尚未接入 QQ） |
| M2-5 | `scheduler`：APScheduler `AsyncIOScheduler` 在 `on_startup` 启动；窗口/jitter；可注入时钟 | M0-1、M2-4 | 测试 job 按计划触发；import 时不启动；窗口边界测试通过 | `[x]` 2026-11-26（新增 31 项；全量 237 passed；真实 APScheduler 触发、窗口/jitter、job_runs 幂等/取消及离线 BotClient 生命周期通过；尚无业务 job） |
| M2-6 | 早报 job + `/news` + `/simulate morning` + dry-run | M2-3、M2-4、M2-5 | 连续 2 天 3–4 条中文带链接；同一 `run_date` 重复触发只发一次；失败兜底；dry-run 不发 QQ | `[x]` 2026-12-06：2026-12-05 09:10:49 与 2026-12-06 08:04:55 两次自动早报均 `job_runs success`、outbox `sent`、attempts=1、各 3 条中文带链接、无兜底；两天命令计数均为 1（仅 `/status`），无手动 `/news`。连续两天真实 QQ 验收完成。 |
| M2-7 | `daily_events` 汇总：消息、知识、新闻、备忘、媒体；migration 加 `ts/dedupe_key` + `UNIQUE(user_id,dedupe_key)`；`knowledge_notes` 加 `source_type/source_id` | M1-12、M2-1 | `record_event(occurred_at)` 写 UTC `ts` + 本地 `date`；重复 event 只 1 行；当天可查；知识来源可追溯；测试通过 | `[x]` 2026-11-27：隔离分支实现，新增 23 项、全量 284 passed；v1/v2/v3→v4、备份/回滚/并发幂等通过。消息与成功发送新闻自动记事件；知识/备忘/媒体复用记录接口，未新增业务入口；2026-12-19 已部署运行实例；真实定时触发待观察 |
| M2-8 | 睡前回顾 job：22:00–23:30 汇总日事件 → outbox | M2-7、M2-4 | 引用 ≥2 条真实事件；问 1–2 个问题；不编造；owner-only | `[x]` 2026-11-27：隔离实现，新增 32 项、全量 316 passed；模型只选 owner 当日事件 ID，正文引用 2–3 条原始记录并固定提 1–2 个问题；少于 2 条有效事件不调用模型/不发送；窗口、跨日、来源校验、失败重试、dry-run 零写库及共享 outbox 轮询通过。仅本地协议验证；2026-12-19 已部署运行实例，真实 LLM/QQ 定时触发待观察 |
| M2-9 | 日记 + 日总结 job：第一人称 200–400 字；`daily_summaries` + `diaries` 加 `UNIQUE(user_id,date)` + `source_event_ids` | M2-8 | 字数/第一人称/事件依据测试；`source_event_ids` 非空且指向当天 events；重复运行不产生第二行；无事件不写虚构 | `[x]` 2026-11-28：隔离实现，新增 45 项、全量 361 passed；23:30 内部生成，AI 第一人称/200–400 非空白字符/同日 owner 来源 ID 与逐字引文校验；两表同事务、默认保留首次、显式 regenerate、dry-run 零写库、无事件不生成；临时库 v1–v4→v5/备份/重复历史报错回滚通过。2026-12-19 已部署运行实例；真实模型叙事事实一致性仍待抽检（定时触发待观察）；未实现自动开机补偿与查看命令 |
| M2-10 | 轻量数字生活：每日阅读笔记/兴趣选择 v0 | M2-1 | 每天 1 条笔记；进入日记；可配置关闭 | `[x]` 2026-11-28：隔离实现，新增 46 项、全量 407 passed；21:00 从既有 RSS/Atom 提要选一条与兴趣相关材料，知识笔记/来源快照/reading 事件/兴趣时间同事务；每日幂等且不覆盖早报字段；日记与日总结必须引用当日 reading 事件；READING_ENABLED=false 关闭且无 I/O；dry-run 零写库。仅本地协议验证；2026-12-19 已部署运行实例；无合格材料不伪造日笔记、全源失败抛错；真实模型事实一致性待抽检（定时触发待观察） |
| M2-11 | 梦 job：从当天事件碎片重组；`dreams` 加 `UNIQUE(user_id,date)` + `source_event_ids`；`/dream` 查看 | M2-9 | 源自当天事件；`source_event_ids` 可追溯；重复运行不产生第二行；`/dream` owner-only；不编造真实经历 | `[x]` 2026-11-28：隔离实现，新增 53 项、全量 460 passed；23:45 内部虚构重组，owner 当日非未来事件 ID/逐字引文校验，落库前复核来源；每日唯一/并发保留首次、dry-run 零写库、无事件不生成；006 迁移临时库 v1–v5→v6/备份/重复历史报错回滚；owner 私聊 `/dream [YYYY-MM-DD]` 只读查看，命令幂等且不进聊天。2026-12-19 已部署运行实例；真实 LLM/QQ 定时触发未验收；自由叙事事实边界仍待抽检，无自动开机补偿 |
| M2-12 | 手动触发 / dry-run / fake clock 统一能力 | M2-5 | 所有 job 支持 `now`/`dry_run`；测试不等待真实时间；dry-run 不发 QQ | `[x]` 2026-11-28：核对早报/睡前回顾/阅读/日记/梦均接收 `now`/`dry_run`，统一经 `SchedulerService.run_job`；修复早报/睡前回顾调度包装丢弃注入时钟的问题；新增 2 项真实 APScheduler 入口 fake clock 测试。相关直接 job 测试均不等待业务时间，dry-run 不发送 QQ；全量 462 passed（2026-11-28 本分支复跑）。未增加其他聊天触发命令；QQ 真实验收仍按 M2-6 单独完成 |

**M2-4 验收矩阵（必须覆盖）**

| 场景 | 期望 |
|---|---|
| 同一 `morning_news` / `run_date` 入队两次 | 只产生 1 行、只发 1 次 |
| 同一用户同一天两个提醒（不同 `reminder_id` 或 `due_at`） | 2 行、各发 1 次 |
| 同一提醒同一 `due_at` 重复入队 | 1 行、只发 1 次 |
| 社交消息到期落在安静时段 | `skipped`，不发 |
| 提醒到期落在安静时段，`REMINDER_ALLOW_QUIET_HOURS=true` | `sent` |
| 提醒到期落在安静时段，开关为 false | 顺延 08:00，之后 `sent` |
| 社交消息达到每日额度或间隔 <90 分钟 | `skipped`，不发 |
| 窗口过期（早报 09:30 后 / 提醒超过 grace） | `missed`，不重发 |
| 发送失败 | `failed`，attempts+1；总计最多 3 次发送尝试（含首次），达到上限后终态 |
| 发送失败且窗口已过期 | `missed`，不再重试 |
| `sent/missed/skipped/cancelled` 再次 flush | 不重发 |
| 社交 `skipped/missed/cancelled` | 不计入每日额度 |
| 任务本身运行记录 | `job_runs` 用 running/success/failed/skipped；`missed` 不写这里 |

### M2.5 — 多模态图片 v1（仅入站）

| ID | 任务描述 | 依赖条件 | 验收标准 | 状态 |
|---|---|---|---|---|
| M2.5-1 | Spike：NcatBot 图片段/下载 + yyapi 视觉输入 | M1-5 | 能收到图片并拿到可下载文件/URL；vision 能返回描述；失败有降级方案 | `[x]` 2026-11-29：NcatBot 5.5.11 图片字段、`filter_image()`/`get_attachments()`、本地文件与 URL mock 下载、≤4 张和图文保留已验证；本轮 yyapi `image_url` 的 data URL 成功（3076.33 ms，193 字符）和远程 HTTPS URL 成功（1766.98 ms，114 字符），均含中文且无错误；真实 QQ 收图另需 owner 验收 |
| M2.5-2 | `media` 存储逻辑：migration 改 `UNIQUE(user_id,hash)`；新增 `message_media` 关联表；本地文件/保留/清理 | M1-12 | 同用户 hash 去重、不同用户不冲突；同图多消息有 links；清理不删有引用的元数据；原图存 `data/media/`；不提交仓库；测试通过 | `[x]` 2026-11-29：v1–v6→v7 迁移、迁移前备份、失败回滚、重复迁移、旧 `media` 行保留及 `message_media` backfill 已验证；同图多消息关联、用户隔离、并发、FTS、过期仅删原图并保留元数据/links、失败回滚均已验证；媒体定向 25 passed、1 skipped，全量 487 passed、1 skipped（Windows symlink 权限跳过） |
| M2.5-3 | 入站图片解析 + 下载：文本+图片混合、多图上限、大小/格式限制 | M2.5-1 | ≤4 张；超限/超大小/下载失败有兜底；测试通过 | `[x]` 2026-11-30：离线实现和验证完成；独立解析/下载并存为未关联 media，file_id 使用 `event.api.get_file(file_id)`，URL 拒绝非 global IP 且最多 5 次重定向逐跳校验，本地路径必须命中显式 `allowed_local_roots`；不写 messages、不接聊天路径。`link_message` 正常/幂等/position 冲突/用户隔离测试通过；全量 514 passed、2 skipped。真实 QQ 收图及 URL 环境验证留待 M2.5-5。 |
| M2.5-4 | `providers/vision.py`：caption + OCR/要点 JSON | M2.5-1 | JSON schema 通过；超时/失败降级；记录延迟/成本 | `[x]` 2026-11-30：新增 `VisionProvider.describe(image, mime, prompt)`；OpenAI 兼容 data URL；严格 Pydantic schema（中文 caption 1–500 字、1–5 条要点、OCR 可空）；解析/schema 失败仅修复重试 1 次，超时/API/非法输出统一 `VisionError`；记录总延迟和可用 token 用量；18 项离线 mock 测试、全量 532 passed/2 skipped、compileall 通过。未调用真实 yyapi，未接聊天或 MediaStore。
| M2.5-5 | 视觉理解接入聊天：结合上下文回复，不机械描述 | M2.5-2、M2.5-3、M2.5-4、M1-5 | 回复结合图片内容；单图失败降级且不影响其他图片/文字；LLM 成功后关联媒体；caption/OCR 仅补写空字段。真机先确认 NapCat 的 `file`/`get_file` 是否给本地路径；只有 URL 时，再由 owner 决定显式使用代理 `127.0.0.1:7890` 或保留降级，不放宽默认公网 IP 校验 | `[x]` 2026-12-01：隔离分支聊天接入及离线验证完成；原始文字/图片占位写入 user turn，视觉结果仅进临时 LLM 上下文与 media 空字段；成功 add_turn 后 link。全量 550 passed、2 skipped，compileall 通过。已于 `ed8fb3e` 提交；2026-12-19 已部署并完成真机图片理解验收（本地路径；URL/Clash TUN 场景待验收）。 |
| M2.5-6 | 图片事件：每个 `message_media` link 写 `daily_event`（`dedupe_key=media:{media_id}:message:{message_id}`）；进入回顾/日记 | M2.5-5、M2-7 | 同图多消息事件不重复；回顾/日记 `source_event_ids` 能追到 media；可检索；不虚构 | `[x]` 2026-12-01：`MediaStore.link_message` 在同一事务写 link 与图片事件；按 caption→OCR→`[图片]` 生成 provenance，UTC 时间及上海日期正确；重复 link 可补写缺失事件，同 message 多 position 幂等；7 项新增离线测试，全量 557 passed、2 skipped，compileall 通过。已于 `ada0f3e` 提交；真实 QQ/URL 验收待 owner。 |
| M2.5-7 | 隐私 / 成本 / 测试：每日上限、降采样、缓存、脱敏 | M2.5-5 | 每日图片上限；原图不入仓库；公开 demo 脱敏；测试通过 | `[x]` 2026-12-02：新增 `MEDIA_DAILY_LIMIT`（默认 20，按用户上海日期统计新建 media 行）；`max_images` 按剩余额度截断，超额不下载/存储/视觉，保留文字并在临时上下文说明。重复 hash 复用 caption/OCR；Pillow 13.0.0 将视觉副本限制为最长边 1568 px、RGB/JPEG，透明处白底，失败回退原图；原图仍存 `data/media/` 且忽略规则未变。新增 20 项离线测试；全量 577 passed、2 skipped，compileall 通过。随本次提交；真实 QQ/URL 验收仍待 owner。

### M2.6 — 工具调用 v1（四个安全模块）

**2026-12-19 已部署到运行实例 `D:\agent`（代码到 `beb3380`；正式库 schema v8）并完成真机验收；回滚点 `backup/pre-m2.7-deploy-130aed9`（`130aed9`）+ `data/agent.db.pre-v8-deploy-20261218-231844.bak`。2026-12-21 第二次部署将运行实例快进到 `b6a065e`、正式库升级 v13（回滚分支 `backup/pre-m3m4-deploy-3332662`，备份与验收见 HANDOFF §0）；M3 检索/整理当时未接线，T8b 已于 2026-12-25 默认关闭接入。**

| ID | 任务描述 | 依赖条件 | 验收标准 | 状态 |
|---|---|---|---|---|
| M2.6-1 | Spike：yyapi `tools`/`tool_calls`/多工具调用 | M0-3、M1-5 | 10 次 ≥9 次返回合法 `tool_calls`；多工具可用；不支持则定 JSON action 降级 | `[x]` 2026-12-03：真实 yyapi 10/10 单工具合法；多工具 2/2 合法；tool 结果回传后得到最终文本；共 12 次请求、无错误。详见 `docs/spikes/M2.6-1_tool_calls_spike.md`。仅 API spike，生产工具循环未实现。 |
| M2.6-2 | 工具注册表 + Pydantic 参数 + 权限/启停契约；一工具一文件 | M1-1 | registry 可注册/查找/启停；参数校验；单测通过 | `[x]` 2026-12-04：新增 `src/tools/{__init__,contracts,registry}.py` 与 36 项注册表测试；全量 613 passed、2 skipped；compileall、diff check 通过。仅契约/注册表，无业务工具或 bot 接入。 |
| M2.6-3 | Agent 工具循环 + owner gate + `tool_calls` 审计 | M2.6-1、M2.6-2、M1-5 | 最多 5 轮；每次调用有审计；工具错误回传；不死循环 | `[x]` 2026-12-04：新增 `src/core/tool_audit.py`、`src/core/tool_loop.py`、provider tool calling 契约及 21 项离线测试；全量 634 passed、2 skipped；compileall、diff check 通过。无业务工具或 bot 接入。 |
| M2.6-4 | 模块 A：备忘/提醒；migration 新增 `reminders` 表（`status ∈ {pending,sent,missed,cancelled,done}`；`UNIQUE(user_id,idem_key)`）；`memo_create` 只写 `memos`；`reminder_create` 写 `reminders` | M2.6-2、M1-12、M2-4 | 创建幂等；到点 outbox；`sent/missed/cancelled/done` 状态正确；outbox `idem_key=reminder_id + due_at`；不占社交额度、不受 90 分钟间隔；受单独提醒上限；安静时段例外/关闭时顺延；owner-only | `[x]` 2026-12-13：4A+4B 的 reminders 表/存储、创建工具、outbox 发送与状态联动完成；本轮新增 23 项测试；全量 687 passed、2 skipped；compileall、diff check 通过。最终聊天接入未完成。|
| M2.6-5 | 模块 B：检索 `search_memory` / `search_knowledge` | M2.6-2、M1-4 | 结果带来源/时间；空结果兜底 | `[x]` 2026-12-13：新增 `src/core/retrieval.py`、两个 owner-only 检索工具及 20 项离线测试；全量 707 passed、2 skipped；compileall、diff check 通过。只读检索，未接入聊天。 |
| M2.6-6 | 模块 C：链接总结 `summarize_url` + `providers/web.py` | M2.6-2、M0-3 | 只允许 http/https；禁内网；3 重定向/2MB/10s；正文提取；失败兜底 | `[x]` 2026-12-17：新增安全 `WebFetcher`、`WebSummarizer`、owner-only `summarize_url` 工具及 46 项离线测试；逐跳固定 DNS/SSRF 校验、3 次重定向、2MB/10s 限制、HTML 正文提取、提示注入隔离和 dry-run 均通过；全量 753 passed、2 skipped；compileall 通过。未接入聊天或 bot。 |
| M2.6-7 | 模块 D：新闻筛选 `get_news` | M2.6-2、M2-1、M2-3 | 按主题/时间只读筛选 `news_items`；最多 3–4 条带链接；无新闻时固定提示使用 /news、不自动抓取 | `[x]` 2026-12-17：新增 `src/core/news_query.py`、`src/tools/get_news.py` 和两份测试文件，共 43 项离线测试；覆盖主题多词/LIKE 转义、UTC 闭区间、排序/限额、非法行过滤、来源/上海时间/截断、owner gate 和 dry-run 零写入；全量 796 passed、2 skipped；compileall、diff check 通过。未接入聊天/bot；已提交为 `c8b69fa`。 |
| M2.6-8 | 工具动作进入 `daily_events` / 回顾 + 安全测试/demo | M2.6-3..7、M2-7 | 注入/SSRF/超时/循环上限测试通过；demo 通过 | `[x]` 2026-12-17：owner 文字私聊接入六工具，4 类成功动作进入 daily_events/回顾，注入/SSRF/超时/循环上限安全测试与 `scripts/demo_tools.py` 离线 demo 完成；新增 63 项测试（四份新增文件 48 项、原 loop/bot 测试追加 15 项）；全量 859 passed、2 skipped；新增文件定向 48 passed；compileall、demo（退出码 0）、diff check 通过。已提交为 `e970bb2`；2026-12-19 已部署到运行实例并完成真实 QQ 验收（备忘、提醒送达、链接总结、图片；`get_news` 因正式库无近期新闻返回固定提示后由模型用 `summarize_url` 查官网，`search_*` 与图片 URL 路径未真机验）。 |

### M3 — 记忆 v2

> 本表为历史验收记录；M3-1～M3-5 代码与 migrations 009–011 已于 2026-12-21 部署进入运行实例，但检索/记忆整理尚未接入聊天/工具/夜间调度。

| ID | 任务描述 | 依赖条件 | 验收标准 | 状态 |
|---|---|---|---|---|
| M3-1 | 本地 embeddings + `sqlite-vec`（BGE-small-zh） | M1-3、M1-4 | 写入/检索可用；模型与依赖固定 | `[x]` 2026-12-19：本地 `BAAI/bge-small-zh-v1.5`（revision `7999e1d`，`model.safetensors` SHA-256 `354763b9…5a026`）以 CPU、CLS pooling、L2 归一化、`local_files_only=True` 运行；固定 `sqlite-vec 0.1.9`、`transformers 5.27.1`、`tokenizers 0.23.3`、`safetensors 0.8.0`、`huggingface-hub 2.8.0`；新增 migration 009、向量存储/服务、回填与离线冒烟脚本。真实模型冒烟：512 维、有限、范数约 1、相近句 0.6551 > 无关句 0.3847、临时库相似检索命中；新增 71 项测试，全量 930 passed、2 skipped。仅开发/临时库 schema v9；正式库仍 v8，未接聊天/工具、未部署；已提交为 `00f32e5`。 |
| M3-2 | 混合检索：FTS + vector + recency/importance/relevance | M3-1、M1-4 | 接口可切换；排序可解释；核心/归档分层 | `[x]` 2026-12-19：新增只读 `HybridRetriever`，支持 fts/vector/hybrid 三模式及逐次覆盖；按 FTS/向量/30 天半衰期 recency/importance/core bonus 解释分数，`memory_items` 为 core，`messages`/`knowledge_notes` 为 archive；尊重 `/clear`、过滤 stale vector、用户/模型/来源隔离，提供常驻核心记忆读取。新增 59 项离线测试，全量 989 passed、2 skipped；无新 migration，未改 M3-1 文件，未接工具/聊天，未部署；已提交为 `a49cc9f`。 |
| M3-3 | 50 问评测 + 消融 | M3-2 | recall@k/正确率；hybrid vs FTS-only 有数据；报告可复现 | `[x]` 2026-12-19：新增 92 条全虚构语料/50 题受控数据集与 `scripts/eval_memory_v2.py`，固定参考时间、临时 schema v9 SQLite、本地 BGE、fts/vector/hybrid 三模式消融、安全计数和无原文报告。digest `853dbed1…033e`；真实结果 fts accuracy@1/recall@5/MRR=`0.48/0.70/0.5850`，vector=`0.78/0.94/0.8483`，hybrid=`0.58/0.90/0.7167`；hybrid 相对 fts 为 `+0.10/+0.20/+0.1317`，三模式跨用户泄漏与 `/clear` 违规均为 0，两次运行除时间/文件名外完全一致。新增 26 项离线测试，全量 1015 passed、2 skipped；仅开发分支完成，未改权重、未接工具/聊天、未部署；已提交为 `5646d0d`。 |
| M3-4 | 夜间 consolidation / 冲突处理 / 保留策略 | M3-2 | add/update/delete/冲突/作用域；7d/60d 保留；测试通过 | `[x]` 2026-12-19：新增 migration 010，为 memory_items 增加 scope/topic/status、替代链、概要/淡出/更新时间与作用域/active-topic 索引；新增 MemoryManager 的 add/update/delete/get/list、同话题替代与 embedding 失效；HybridRetriever 仅返回指定 scope 的 active 记忆，memory backfill 仅处理 active。新增严格接地的 LLM 抽取/经历概要契约与 23:50 夜间 job：单日 ledger 幂等，experience 7 天概要、60 天淡出，其它 kind 长期保留，所有写入原子提交，dry-run 零写入。新增 71 项离线测试，全量 1086 passed、2 skipped；仅开发分支 schema v10，未注册调度器/bot，未调用真实 LLM，未部署；已提交为 `2ce1da1`。 |
| M3-5 | 记忆 provenance | M3-4 | 每条记忆可追溯到 message/event/news | `[x]` 2026-12-20：新增 migration 011 `memory_sources`，以多来源事件 + 逐字引文保存记忆来源；`MemoryManager.add(..., sources=...)` 在写库前校验事件归属、逐字引文和规范来源，created/superseded 同事务写来源，unchanged 追加缺失来源且保留首次引文，update 保留来源、delete 显式清理。夜间整理写入抽取引文；新增只读 `MemoryProvenanceResolver.resolve/audit`，可沿 daily_event 追到 message/media/news/knowledge/tool_call/memo/reminder，并区分 resolved/partial/broken/unlinked/not_found。新增 29 项离线测试，全量 1115 passed、2 skipped；仅开发分支 schema v11，未接聊天/工具/调度器/bot，未部署；已提交为 `5fa6893`（未推送）。 |

### M4 — 可靠性（开发完成：M4-1～M4-5；2026-12-21 已部署）

> 本表测试数字为历史验收记录；M4-1～M4-5 已于 2026-12-21 随 `b6a065e` 部署到运行实例（见 HANDOFF §0）。

| ID | 任务描述 | 依赖条件 | 验收标准 | 状态 |
|---|---|---|---|---|
| M4-1 | `job_runs` / outbox 幂等 + 重试 | M2-4 | 重复触发不重复发送；失败可重试 | `[x]` 2026-12-20：新增 migration 012 `outbox.sending_since`；SchedulerService 删除跨任务全局 running 检查，保留 `(job,run_date)` 原子认领、同进程 `_owner_lock` 串行与 failed 再触发重试。Outbox 在认领时记录 sending_since，非 dry-run flush 先把满 300 秒或无有效时间戳的 sending 回收为终态 failed/attempts=3/`StaleSending`，提醒同步 missed，结果未知不重发并解除同用户队列阻塞。新增 11 项离线测试，全量 1126 passed、2 skipped；仅开发分支 schema v12，未做 M4-2 启动补偿；已提交为 `252bcce`（未推送），未部署。 |
| M4-2 | 启动补偿 / 跨天恢复 | M4-1 | 模拟关机；只补内部任务；不补过期主动消息 | `[x]` 2026-12-20：新增 `SchedulerService.recover_stale_runs()`，启动阶段将遗留 running 原子回收为 failed/`StaleRunning`；新增仅负责编排、不直接写业务表的 `StartupCompensator`，只按顺序补偿上海昨天一天的 `daily_writing`、`daily_dream`，经 `run_job` 保留幂等回执，单任务异常隔离且不阻止启动。不补早报、睡前回顾、提醒、阅读、记忆整理或任何 outbox/主动消息。新增 21 项离线测试，全量 1147 passed、2 skipped；无 migration，开发 schema 仍 v12；已提交为 `54f35f5`（未推送），未部署。 |
| M4-3 | 故障注入测试：断网、超时、重复、跨天 | M4-2 | 全部通过；断言不重复发送、补偿正确 | `[x]` 2026-12-20：新增 11 项离线、确定性故障注入测试，覆盖 outbox 断网重试/三次终态、发送取消与 300 秒 stale 回收、内部任务连接失败/超时后启动补偿、调度与入站/命令/入队/flush 重复、上海跨午夜启动与执行、主动消息过期不补发及提醒顺延。逐项断言发送/产物/回执/指标不重复、异常仅存类型、补偿日期正确；未发现业务实现缺陷，未改业务代码。全量 1158 passed、2 skipped；无 migration，开发 schema 仍 v12；已提交为 `f28ba88`（未推送），未部署。 |
| M4-4 | 监控 / 成本 / 每日备份 | M4-1 | 成本可查；每日 DB 备份保留 7 天；恢复演练通过 | `[x]` 2026-12-20：migration 013 / 开发 schema v13；记录四种 LLM 调用的 token/次数/耗时（不内置单价），扩展只读 /status 并新增 usage_report；每日 04:00 上海时间备份 + 启动补做当天，经 job_runs 幂等，不进入 M4-2 内部补偿。VACUUM INTO 临时文件，完整性/外键/schema 校验后原子替换，仅清理自身命名且早于最近 7 天的备份；临时库恢复演练通过。新增 68 项离线测试，全量 1226 passed、2 skipped；正式库仍 v8，009–013 未部署；已提交为 `3b63178`（未推送），未部署。 |
| M4-5 | 回归测试 + 文档更新 | M1–M4 | pytest 全绿；HANDOFF 状态表更新 | `[x]` 2026-12-21：全量回归 1226 passed、2 skipped；compileall 与 git diff --check 通过。清理 PLAN/HANDOFF/README 过时的当前状态、迁移规则、基线与下一步，保留历史说明；DESIGN 补收尾边界，DECISIONS 新增 D57。无业务代码/测试/接口/状态/schema/migration 改动，开发 schema 保持 v13；已提交为 `de1dbbc`（未推送），未部署。 |

### M5 — 简历材料 + 30 天实验（M5-3～M5-4 材料已完成；M5-1 `[!]` 等待主机，30 天实验未开始；下一步由 owner 决定）

| ID | 任务描述 | 依赖条件 | 验收标准 | 状态 |
|---|---|---|---|---|
| M5-1 | 常开部署（等待主机）：自启/保活/监控 | M4 | 重启自动登录并上线；30 天计时开始 | `[!]` 等待 owner 提供常开主机 |
| M5-2 | 30 天留存实验 | M5-1 | ≥20/30 天使用；每周复盘；第 7 天检查点有结论 | `[ ]` |
| M5-3 | README / demo / 简历 bullets | M2–M4 | 3–5 分钟 demo；README 脱敏；数字真实 | `[x]` 2026-12-21：README 公开版脱敏重写，新增 scripts/demo_showcase.py + docs/DEMO.md（离线 showcase 与既有 demo_tools 均退出码 0），docs/RESUME.md 含 6 条中文 bullet；数字仅引用已验证事实，区分未部署能力。仅文档与演示脚本改动，无业务代码/测试/接口/状态/schema/migration 改动；测试仍 1226 passed、2 skipped；已提交为 `67590af`（已推送 `docs/reference-mapping`）；材料未对外发布，文档任务不涉及部署。 |
| M5-4 | 面试问答准备 | M5-3 | 10 个问题有具体答案 | `[x]` 2026-12-21：新增 docs/INTERVIEW_QA.md，10 问 10 答，逐题附可追问点/诚实边界；数字与 README/DEMO/RESUME 一致。仅文档改动，无代码/测试/接口/状态/schema/migration 改动，测试仍 1226 passed、2 skipped；已提交为 `8993463`（已推送 `docs/reference-mapping`）；材料未对外发布，文档任务不涉及部署。 |

### M6 — 自我感知与人设改造（开发完成，待重启验收）

任务规格、验收与真机进展见 [`docs/SELF_AWARENESS_PLAN.md`](docs/SELF_AWARENESS_PLAN.md)。

- T1–T5（时间/自我上下文、QQ 资料/头像/空间只读缓存、`/diary`、人设 `src/prompts/chat.md`）与 F1–F3（截断顺序、夜间定时、早报窗口配置）已提交：`8678483`、`043a030`、`294a757`。
- T6 日记 mood/`read_diary`：`fdb0524`；T8a 睡前回顾自然文案：`56e31f4`；T7a 阅读源与主题扩展：`984704c`；T7b-1 阅读提示：`c833656`；T7b-2 主动阅读分享：`5f0445e`；T8b-1 夜间记忆整理与 embedding 回填：`3c0f096`；T8b-2 混合记忆检索接入聊天/工具：`fcc126f`。
- QQ 空间发表：owner-only `/qzone post [--dry-run] [--private|--friends|--public] <正文>` 已完成并提交 `102a8c5`（默认 `ugc_right=64` 仅自己可见，支持权限选择与 dry-run，复用命令收据，失败/超时结果未知不自动重试，不提供模型发布工具）；新增 77 项离线测试，全量 1925 passed、2 skipped；尚未被运行进程加载、未实际发表。
- 状态：离线全量 1925 passed、2 skipped；`fcc126f` 已推送，`301d22e`（文档同步）/`102a8c5`（`/qzone post`）待 push；运行库/开发 schema v14；内部文档同步完成（2026-12-25）。`READING_SHARE_ENABLED`、`MEMORY_CONSOLIDATION_ENABLED`、`MEMORY_EMBEDDING_ENABLED`、`MEMORY_RETRIEVAL_ENABLED` 默认关闭。
- 待办（需 owner 明确批准）：push 2 个本地提交、重启 bot 加载最新代码、按宿舍作息调整 `.env`（如 `DAILY_WRITING_TIME=22:45`、`DAILY_DREAM_TIME=23:00`，早报窗口起点不得早于 08:00）、真机验收（含 `/qzone post --dry-run` 与实际发表）。

---

## 2. 阻塞项与风险

| 阻塞/风险 | 影响 | 当前应对 | 需要谁 |
|---|---|---|---|
| 部分真机验收未覆盖；M6/T8b/`/qzone post` 待重启验收 | 运行库/开发 schema v14；最新 HEAD `102a8c5`，本地比远端 `fcc126f` 多 2 个提交待 push；运行中 bot 进程启动于 2026-12-25 11:38，尚未加载 `3c0f096`/`fcc126f`/`102a8c5`（T8b 两项默认关闭；`/qzone post` 未加载）；M6 新功能、`/qzone post`、夜间定时、早报窗口内触发、T7/T8b 尚缺完整真机验收；历史遗留的图片 URL、M4 300 秒回收/7 天保留/正式恢复仍缺真机记录 | 经 owner 明确批准后 push、重启 bot 并记录结果；`/qzone post` 先 dry-run 再决定实际发表；T8b 保持默认关闭，先验收默认路径；不自动开始 M5 或新迁移 | owner/AI |
| 正式库尚无完整 10 问样本 | 不能把正式库分数等同完整样本库验收 | 受控样本库已验收；正式库只读评测、尊重清空边界，两种结果分开记录 | owner/AI |
| 真机环境非常驻 | 无法保证定时触发与长期复验；2026-12-25 只读检查时 bot 与 NapCat 在线（bot 进程启动于 11:38），但此前存在断线停跑记录 | 保持单实例、记录启动与断线时间；常开部署属 M5-1 | owner |
| LLM 上游失败的历史风险（2026-11-25：503） | 当次对话失败，成功消息计数真机验证仍待补足；不代表当前上游持续故障 | 保留 LLMError 兜底，由 owner 按需复验；未经指示不更换模型或凭据 | owner/上游 |
| 每日备份已上线，但正式恢复与 7 天保留未真机验证 | 2026-12-21 首份 `data/backups/agent-2026-12-21.db` 已生成并通过校验；04:00 Cron 与保留周期尚未经历完整运行 | 继续观察每日备份；正式恢复仅 owner 批准后按 HANDOFF §6 停机执行；部署前手动备份保留 | AI / owner |
| 30 天常开主机未提供 | M5 阻塞 | 保持本地开发；M5-1 标 `[!]` | owner |
| `webui_token` 与 NapCat 不一致 | WebUI 登录失败（不影响 WS） | 修正 `config.yaml` 或 NapCat `webui.json` | owner |
| 2026-12-19 已部署 | 运行分支 `docs/reference-mapping` 快进到 `beb3380`；旧版本保留本地分支 `backup/pre-m2.7-deploy-130aed9`（`130aed9`）；正式库已迁移 v8 | 历史记录；回滚到该点见 HANDOFF §0 | owner |
| 2026-12-21 已部署 | 运行分支 `docs/reference-mapping` 快进到 `b6a065e`；旧版本保留本地分支 `backup/pre-m3m4-deploy-3332662`（`3332662`）；正式库 v8→v13，部署前手动备份 `data/agent.db.pre-v13-deploy-20261221-224538.bak`，迁移自动备份 `agent.db.a997eaecd1044f49b41759ca3c42f216.bak` | 回滚到部署前：停 bot 后用部署前备份覆盖正式库并删除 `-wal`/`-shm`，再 `git reset --hard backup/pre-m3m4-deploy-3332662`；会丢失部署后新增消息/回执/用量等数据；后续迁移/合并/恢复仍需 owner 批准 | owner |
| M3 已接线但默认关闭；M4 部署后验收有限 | T8b 已把记忆整理、embedding 回填和混合检索接入，但 `MEMORY_CONSOLIDATION_ENABLED`/`MEMORY_EMBEDDING_ENABLED`/`MEMORY_RETRIEVAL_ENABLED` 默认关闭，`memory_items` 仍为空、`memory_retrieval_mode` 默认 hybrid；M4 夜间定时触发、300 秒回收、7 天保留与正式恢复无真机记录；离线通过不代表线上保障 | 全量 1925 passed、2 skipped；开启前先跑 embedding 回填与离线/临时库核对，后续真机验证由 owner 决定；不把一次核对写成长期运行结论 | owner/AI |
| QQ 风控/封号 | 机器人离线 | 低频主动、安静时段、不公开账号、小号测试 | owner |

---

## 3. 废弃 / 暂缓任务

以下现在**绝对不做**；解冻条件写在括号里。

- 合并或部署（2026-12-19、2026-12-21 已完成两次 owner 明确批准的部署；2026-12-25 已完成开发，最新 2 个本地提交 `301d22e`/`102a8c5` 待 push，最新代码尚未走 owner 批准的部署/重启，后续合并/迁移/部署/重启仍须逐次 owner 明确批准并先备份，见 HANDOFF 部署记录）。
- 常开部署 / VPS / 30 天实验（等 owner 提供常开主机；M5-1）。
- 独立 App、多用户、群聊 AI、语音、表情包、文件、出站图片、图像生成。
- 工具 v2：shell、任意文件写、浏览器、代码执行（必须先有沙箱 + 审批）。
- 更多工具：`save_note`、日历、天气、翻译、绘图等（等 v1 四个模块稳定）。
- X 直采（先做中文媒体/增强源；X 以后再说）。
- Web demo、多通道抽象（QQ/Telegram/Web，P2）。
- 高级 RAG / 知识图谱（等记忆 v2 评测有结论）。
- NcatBot 插件系统（`load_plugin`/`hot_reload` 保持关闭；业务模块在 `src/`）。

---

## 维护规则

- 任务完成：`[ ]` → `[x]`，行末加日期；同步更新 HANDOFF 状态表。
- 任务开始：`[ ]` → `[~]`；阻塞：`[!]` + 原因 + 需要谁做什么。
- 本文档只写任务/顺序/验收；架构写 DESIGN，决策写 DECISIONS，现状写 HANDOFF。
- 不写开发日志、测试运行日志、变更记录；这些由 git log、CI 和 HANDOFF 状态表负责。
