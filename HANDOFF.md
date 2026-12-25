# 赛博助手（Cyber Assistant）· HANDOFF

> **一句话**：一个运行在 QQ 上的主动式 AI 伴侣——长期记忆、主动日程、夜间反思与数字生活。
>
> **当前阶段**：**M1～M4 已部署（运行实例代码 `b6a065e`，运行库已升级 schema v14）；M6 自我感知与人设改造（T1–T5、F1–F3、T6、T8a、T7a、T7b、T8b）与 owner 专用 `/qzone post` 已开发完成并提交（最新 HEAD `102a8c5`，含文档同步 `301d22e`；本地比远端 `fcc126f` 多 2 个提交，待 push），全量离线 1925 passed、2 skipped；运行中 bot 进程启动于 2026-12-25 11:38，尚未加载 `3c0f096`/`fcc126f`/`102a8c5`。** 下一步需 owner 明确批准 push、重启与真机验收，不自动开始；M5-1 `[!]` 等待常开主机，30 天实验未开始；M5-3/M5-4 已推送（未对外发布）。部署与回滚记录见 §0 与 D60。
>
> **给 Codex**：先读下方「给 Codex 的交接协议」，再读 §2、§4。任务只在 `PLAN.md`，不要从本文件推断 TODO。

| 项 | 值 |
|---|---|
| 更新时间 | 2026-12-25 |
| 事实来源 | **本文档**（只负责现状、运行、红线、索引） |
| 任务与验收 | [`PLAN.md`](PLAN.md) |
| 决策详情 | [`docs/DECISIONS.md`](docs/DECISIONS.md) |
| 设计与接口 | [`docs/DESIGN.md`](docs/DESIGN.md) |
| 技术验证 | [`docs/spikes/`](docs/spikes/) |
| 参考项目 | [`docs/references.md`](docs/references.md) |

---

## 给 Codex 的交接协议（先读）

> 你是接手本项目的编码代理。本文档只负责现状/运行/红线/索引；任务只在 [`PLAN.md`](PLAN.md)；设计只在 [`docs/DESIGN.md`](docs/DESIGN.md)；决策只在 [`docs/DECISIONS.md`](docs/DECISIONS.md)。不要从旧文档、归档或 git 历史里推断“现状”。

### 每次任务开始

1. 读本协议、§2 当前状态表、§4 核心约束。
2. 读 `PLAN.md` §0 和当前任务行；只做该任务，不提前做下一阶段。任务为 `[x]` 不要重做；为 `[!]` 先报告阻塞。
3. 读 `docs/DESIGN.md` 对应章节；表结构以 `src/storage/migrations/*.sql` 为准。
4. 跑 `python -m pytest -q` 确认基线（当前为 1925 passed、2 skipped）；跑 `git status --short` 确认工作区状态。
5. 文档/代码冲突时，以代码、测试、正式库现状为准；先报告，不要猜。

### 当前执行边界（2026-12-25）

- 开发状态：`docs/reference-mapping` HEAD 为 `102a8c5`（`Add owner-only QQ Zone post command`，其前 `301d22e` 为内部文档同步）；本地比远端 `fcc126f` 多 2 个提交，待 owner 批准 push。M6（T1–T5、F1–F3、T6、T8a、T7a、T7b、T8b）与 `/qzone post` 已全部实现并提交；工作区仅余未跟踪 `docs/LEARNING_NOTES.md`。全量基线 1925 passed、2 skipped；开发与运行库均为 schema v14。
- 运行与开发状态：运行实例目录为 `D:\agent`，当前 bot 进程启动于 2026-12-25 11:38（NapCat WS 3001 当时在线），加载的代码早于 `3c0f096`/`fcc126f`/`102a8c5`；`3c0f096`/`fcc126f` 均默认关闭（`MEMORY_CONSOLIDATION_ENABLED`/`MEMORY_EMBEDDING_ENABLED`/`MEMORY_RETRIEVAL_ENABLED=false`），未加载不改变默认行为；`/qzone post` 代码尚未被进程加载。T1–T7b 代码已随该进程启动加载。M3 检索/记忆整理已接入但默认关闭；M4 的 outbox 回收、启动补偿、用量、扩展 `/status` 与每日备份已进入运行实例。历史部署验收与回滚见 §0、D60。
- 下一步：内部文档已同步；待 owner 明确批准 push 2 个提交、重启 bot 加载最新代码、按宿舍作息调整 `.env`（如 `DAILY_WRITING_TIME=22:45`、`DAILY_DREAM_TIME=23:00`，早报窗口起点不得早于 08:00）并做真机验收（含 `/qzone post --dry-run` 与实际发表）；M5-1 常开部署继续 `[!]` 等待 owner 提供主机，30 天实验未开始。其余工作由 owner 决定，不自动开始、部署、迁移、恢复或 push。
- 真机缺口：`/qzone post` 尚未加载到运行进程、未实际发表；M6 的 T8a/T6 mood 新文案、夜间定时与早报窗口内触发、T7a/T7b 阅读/分享、T8b 默认关闭功能尚未完整真机验收；历史遗留的 search_*、get_news 命中路径、图片 URL/Clash TUN、M4 300 秒回收与 7 天保留/正式恢复仍待验；本地实例非常驻。
- 后续 commit、合并、部署、正式库迁移或重启均须 owner 明确批准；先备份并给出回滚方案，迁移先在临时库/副本演练。不要用 git reset --hard / git checkout -- / git clean 丢弃改动。
- 不从开发目录或为开发测试启动 bot_main.py/NapCat；未经 owner 批准不读写正式库、运行配置或运行数据。只允许单个 bot 运行实例。

**历史记录（部署与回滚检查点）**：2026-12-19 owner 批准后，运行分支 `docs/reference-mapping` 从 `130aed9` 快进到 `beb3380`，随后以 `3332662` 记录部署与真机验收，正式库迁移至 v8。旧代码保留于 `backup/pre-m2.7-deploy-130aed9`；迁移前手动备份为 `data/agent.db.pre-v8-deploy-20261218-231844.bak`，自动备份与校验见 §0。2026-12-21 第二次部署见 §0 与 D60；2026-12-25 完成 M6 开发并推送 `docs/reference-mapping` 到 `fcc126f`，最新两项提交尚未被运行进程加载。更早阶段、测试数字和验收观察仅为历史记录，不能作为当前执行边界。

### 编码流程

1. 先写/改测试（核心逻辑），再实现最小垂直切片；不做顺手重构。
2. 只改当前任务相关文件；新增依赖先问 owner。
3. 跑测试；如果是迁移改动，必须在临时库/获准副本上验证旧版本→最新版本、重复迁移、旧行保留和备份。
4. 只更新 `PLAN.md` 任务状态 + `HANDOFF.md` §2 状态表（能力变化时）；测试数量变化同步 §1/§2 和 README；新增 migration 同步 `docs/DESIGN.md` 的迁移归属。不写开发日志/测试运行日志。
5. 汇报：改动、测试结果、风险/未完成、下一步；只有 owner 明确授权当前提交时才 commit，默认不提交、不推送。
6. 阻塞：标 `[!]`，写清原因和需要 owner 做什么；不要绕过 §4 的红线。

### 代码边界

- `bot_main.py` 是 composition root；handler 不写 SQL、不直接调 LLM、不发 HTTP。
- 当前对话路径：`bot_main.py` → `src/core/conversation.py` → `src/core/memory.py` → `src/storage/db.py`；状态查询走 `src/core/status.py` 的 SQLite 只读连接；消息与命令的每日计数走 `src/core/metrics.py`，命令入口调用 `ConversationService.apply_command`。
- `src/channels/`、`src/core/agent.py` 与 `src/jobs/contracts.py` 仍是契约；`src/jobs/morning.py` 已串联新闻抓取、结构化排序摘要与 outbox，并接入机器人入口；开发分支 owner 文字路径由 tooling/ToolLoop 调用 ToolCallingProvider，图片和未启用工具的旧路径仍用 `src/llm/client.py`。
- 旧内存上下文 `src/llm/context.py` 及专属测试已在 M1-10 删除；当前持久上下文实现位于 `src/core/conversation.py`。
- 入站消息必须带 `(channel, channel_message_id)`；重复投递丢弃；检索发生在写入当前消息之前；写入用 `add_turn` 原子完成。
- 不要移除或弱化 owner gate、`channel_message_id` 查重、检索先于写入、`LLMError` 兜底；它们是 M1 验收点。
- 对话写入必须走 `MemoryStore.add_turn`；不要在 handler/conversation 里另写 messages SQL。
- 用 `send_private_plain_text`，不要用 `event.reply()`。
- 日志只记录 user_id、长度、错误类型；不记录正文、key、token。
- owner gate 在入口；非 owner 私聊不触发 LLM、不回复；群聊不回复。
- 主动消息/outbox、工具安全、隐私红线**按 §4**，不在本协议重复。

### 数据库/迁移规则

- migration 001–008 已于 2026-12-19 部署正式库（schema v8）；009 embeddings、010 memory lifecycle、011 memory_sources、012 sending_since、013 llm_usage 已于 2026-12-21 经 owner 批准部署正式库（v8→v13，备份与核对见 §0）；014 outbox 历史消息回填与每日指标重算已随上一批应用到运行库（2026-12-24 只读核对 `schema_version=14`）。当前运行库与开发最新 schema 均为 v14；不要修改已发布的 migration。
- 后续经批准的新 migration 从 `015_...sql` 起编号，注册到 `src/storage/db.py::MIGRATIONS` 并同步 LATEST_VERSION、迁移测试和 DESIGN。
- 迁移必须可重复执行；非空库迁移前备份，保留旧行，验证旧版本到最新版本的升级与失败回滚；旧数据没有可信来源时不得编造回填。
- 任务需要 DESIGN 未定义的表/字段时，先停并报告；不要自行发明 schema。
- 测试只用临时 SQLite，读取正式库副本须另经 owner 明确批准；未经 owner 批准不得对正式库执行迁移、恢复或写入。部署后的只读核对仅在 owner 批准的部署/验收范围内进行（见 §0）。

### 验证命令

```bat
python -m pytest -q
python -m compileall -q src scripts tests
git diff --check
git status --short
```

当前基线为 **1925 passed、2 skipped**（2026-12-25 `/qzone post` 全量回归通过；2026-12-25 文档同步未改代码/测试），两个 skipped 为 Windows symlink 权限测试；更早数字仅见历史记录，不作为当前基线。测试只用临时 SQLite/目录、假 LLM/发送器或本地回环协议服务，不调用真实 QQ/LLM，不加载本地 BGE 模型。迁移验证只在临时库或另获批准的副本进行，开发测试不读取或复制正式库；正式库只读核对仅在 owner 批准的部署/验收中使用（见 §0），真机验证与运行实例重启由 owner 批准操作。失败时报告测试名和异常类型，不贴正文或敏感日志。

### 完成定义（DoD）

- [ ] 任务验收标准全部满足
- [ ] 新增/修改测试通过；`python -m pytest -q` 全绿
- [ ] 没有越界改动、没有未批准依赖
- [ ] `PLAN.md` 状态更新；`HANDOFF.md` §2 状态表更新（如能力变化）
- [ ] 没有 commit/push；没有提交 `.env`、`config.yaml`、`data/`、`logs/`
- [ ] 汇报包含：改动、测试、风险、未完成

### 常见误判（不要做）

- 目录存在 ≠ 功能实现；`channels/providers/jobs/core/agent.py` 是契约。
- 旧文档/归档已删除；不要从 git 历史里的旧文档复制“现状”。
- 旧 schema v1 副本没有 `channel_message_id`；评测脚本只在临时快照上迁移后读取。
- 不要用内容/时间做去重；用 `channel_message_id`。
- 不要让测试绕过 §4 的红线；先报告冲突，不要自行放宽。

### 给 owner 的最小提示词

> 读 HANDOFF.md 的「给 Codex 的交接协议」、§2、§4；读 PLAN.md §0 和当前任务；读 docs/DESIGN.md 对应章节。只做当前任务，先写测试，不 commit，完成后按协议汇报。

---

## 0. 一句话与现状

项目是一个只服务唯一 owner 的 QQ AI 伴侣，目标是持久记忆、主动日程、夜间反思和数字生活；先做到自己每天愿意用，再把真实数据与工程写成简历项目。

- **现在能跑**：owner 私聊对话（含工具/图片路径与系统上下文注入）、非 owner 私聊静默、群聊静默、`/help`、`/clear`、owner-only `/status`、`/diary [YYYY-MM-DD]`、`/dream [YYYY-MM-DD]`、owner-only `/qzone post`（提交 `102a8c5`，待重启加载）、每日消息/命令计数；真机已观察到时间/自我资料与头像/空间、`/diary`、`read_diary` 审计、窗口外 `/news` 拒绝与 `/status` 正常；SQLite 持久化上下文、日期回忆与默认关闭的混合记忆检索。
- **运行与开发状态（2026-12-25）**：开发分支 `docs/reference-mapping` HEAD 为 `102a8c5`，本地比远端 `fcc126f` 多 2 个提交（`301d22e` 文档同步、`102a8c5` `/qzone post`），待 owner 批准 push；全量基线 1925 passed、2 skipped；运行库与开发均为 schema v14。当前 bot 进程启动于 2026-12-25 11:38（NapCat WS 3001 当时在线），未加载 `3c0f096`/`fcc126f`/`102a8c5`；T1–T7b 代码已随该进程加载。历史 2026-12-21 部署为 `b6a065e`/v13；2026-12-05/06 连续两天自动早报、2026-12-19 既定范围真机验收与 2026-12-21 部署后核对分别记录。尚未完整真机验收：`/qzone post`、M6 新功能与夜间定时/早报窗口内触发、search_*、get_news 命中路径、图片 URL/Clash TUN、M4 300 秒回收/7 天保留/正式恢复；本地实例非常驻。
- **M6 自我感知与人设改造（开发完成 2026-12-25）**：T1–T5（时间与自我上下文、QQ 资料/头像/空间只读缓存、`/diary`、人设 `src/prompts/chat.md`）、F1–F3（截断顺序、夜间定时与早报窗口可配置）、T6（日记 mood + `read_diary`）、T8a（睡前回顾自然文案）、T7a（阅读源与主题扩展）、T7b（阅读提示 + 默认关闭的每周阅读分享）、T8b（默认关闭的夜间记忆整理/embedding 回填 + 混合检索接入）全部完成并提交 `8678483`–`fcc126f`；owner 专用 `/qzone post` 随后提交 `102a8c5`（默认仅自己可见、支持 `--private/--friends/--public` 与 `--dry-run`，失败或超时不自动重试，不提供模型发布工具）；全量离线 1925 passed、2 skipped；无新 migration，默认配置行为不变；当前 `.env` 未设置新增配置项，默认开关均关闭、默认时间不变。内部文档已同步；待 owner 批准 push、重启、调整宿舍 `.env` 与真机验收。
- **部署与核对（2026-12-21）**：owner 明确批准后，`D:\agent` 的 `docs/reference-mapping` 从 `3332662` 快进到 `b6a065e`（旧版本保留本地分支 `backup/pre-m3m4-deploy-3332662`）。迁移前手动备份 `data/agent.db.pre-v13-deploy-20261221-224538.bak`（434176 bytes，sha256 `4be24ef765fc201ac21860069294cd43ea7add63c24f2486593a701799415b21`，integrity ok、schema v8）；迁移自动备份 `data/agent.db.a997eaecd1044f49b41759ca3c42f216.bak`（434176 bytes，integrity ok、schema v8）。正式库 v8→v13 迁移完成（versions 1–13，`integrity_check` ok、`foreign_key_check` 无异常；原有 users 1/messages 156/outbox 6/reminders 1/daily_events 26/job_runs 9/memos 3 等行数不变；新增 `embeddings`/`embedding_vectors`/`memory_sources`/`llm_usage` 空表，`memory_items` 新列与 `outbox.sending_since` 已生效）。运行实例 compileall/imports、只读 `usage_report.py` 冒烟（TOTAL calls=0）与 `/status` 渲染冒烟通过。owner 启动 bot/NapCat 后两次 `/status`：messages 156→158、今日 1 user/1 bot、命令 2、`今日 LLM：调用 1 次，提示 1869 / 补全 15 tokens`、outbox pending 0/sending 0/failed 1、任务 failed 0/running 0、`最近备份 2026-12-21`；只读核对 `daily_backup` 2026-12-21 success，`daily_writing`/`daily_dream` 2026-12-20 启动补偿 success（当日无日事件，未生成产物、未调用模型），`llm_usage` 记录 1 次 `tool_chat`（`gpt-6.3-astra`，提示 1869/补全 15/总计 1884，耗时 3391.6 ms），`data/backups/agent-2026-12-21.db`（544768 bytes，integrity ok、foreign_key_check 无异常、schema v13）。outbox 失败 1 为 2026-12-20 旧 `morning_news`（attempts=3、`APIError`，部署前终态，不重发）。M3 记忆检索/整理在 2026-12-21 部署时未接线、`memory_items` 为空；2026-12-25 已在开发分支接入但默认关闭；M4 夜间定时触发与长期表现尚未真机观察。
- **后续观察（2026-12-22 12:19，历史）**：NapCat 于 2026-12-21 23:13 WebSocket 断线后 bot 停止，之后无进程、无新日志/回执；12-21 23:30/23:45 内部任务、12-22 04:00 备份与早报均未运行（实例未运行，不是代码报错）。重启后启动补偿只补上海昨天内部任务（daily_writing→daily_dream），过期主动消息不补发；常开部署属 M5-1。
- **运行观察（2026-12-25）**：只读进程检查显示 bot 进程启动于 2026-12-25 11:38，NapCat（node）监听 3001 且与 bot 连接已建立；本次未读取正式库。当前进程加载的代码早于 `3c0f096`/`fcc126f`/`102a8c5`（T8b 两项默认关闭；`/qzone post` 尚未加载）。
- **部署与真机验收（2026-12-19 历史）**：owner 明确批准部署检查点后，`D:\agent` 的 `docs/reference-mapping` 从 `130aed9` 快进到 `beb3380`（旧版本保留为本地分支 `backup/pre-m2.7-deploy-130aed9`）；正式库迁移前手动备份 `data/agent.db.pre-v8-deploy-20261218-231844.bak`（sha256 校验通过），迁移代码自动备份 `data/agent.db.54cee33958e745d59e1446a6ad97c0d2.bak`；正式库 v3→v8 迁移完成（versions 1–8，integrity_check ok、foreign_key_check 无异常，仅新增空表 `message_media`/`reminders`，原有 users 1/messages 134/outbox 4/news_items 7 行数不变）。运行配置：旧 yyapi key 失效（403），新 key 仅写入 `.env`（不进仓库），模型由 `claude-sonnet-5` 换为 `gpt-6.3-astra`（实测工具调用、普通对话、JSON 输出与 follow-up 通过；备选 `gpt-6.2-sol`）。
- **NapCat 运行方式（2026-12-19 起）**：QQ 于 2026-12-06 自动升级到 9.9.37-54395 后，旧注入方式（NapCatWinBootMain→QQ.exe）报“QQ 文件已损坏，请重新安装 QQ”，而 QQ 本身可正常登录；NapCat 上游已停止维护。改用 `D:\agent\napcat_manual` 根目录的无头运行时（`node.exe index.js`，`start_headless.bat`；`start_napcat.bat` 已改为在 Windows Terminal 启动它），配置仍在 `napcat_manual\napcat\config`（账号 2175108084 的 3001 WS 配置正常）。同账号有其他 PC QQ 在线时 quick login/QR 会报“当前账号(2175108084)已登录,无法重复登录”，必须先退出所有 PC QQ 客户端（含托盘进程）。
- **真机验收（2026-12-19，owner 私聊）**：`/status` 正常；备忘创建成功（`tool_calls` success，memo id=1/2/3）；提醒首次因模型传无时区时间被 `invalid_args` 安全拒绝，改正后创建成功（reminder id=1，due 00:34 +08:00，outbox sent attempts=1，sent_at 00:34:05 上海时间，提醒准时送达）；`summarize_url` 成功（example.com HTTPS 超时/network_error，HTTP example.com 与 iana.org 成功，后续 HTTPS 官网也成功，返回中文摘要）；`get_news` 3 次均按预期返回“没有找到符合条件的新闻……”（正式库新闻仅 12-06），模型随后用 `summarize_url` 抓 9 个官网/新闻页面（7 成功、2 http_error）生成带“未交叉验证”说明的新闻整理，耗时约 1 分钟并产生 7 条工具事件；图片理解成功（media id=1、message_media 1 条、image 事件 `media:1:message:149`、caption/OCR 写入，回复结合图片内容）。未真机验证项：`search_memory`/`search_knowledge`、`get_news` 有近期新闻时的命中路径、图片 URL 路径与 Clash/TUN 场景、睡前回顾/日记/梦/每日阅读在新模型下的真实定时触发。
- **验收后账本**（只读核对）：messages 134→152，tool_calls 21 条（20 success + 1 invalid_args），memos 3，reminders 1（sent），outbox reminder sent，media 1，message_media 1，daily_events 含 message/image/tool 事件。
- **数据完整性**：入站消息幂等（`channel_message_id` + 部分唯一索引）已实现；`daily_events.ts/dedupe_key` 和知识来源字段、日记/总结唯一约束与 `source_event_ids`（005）、梦唯一约束与来源字段（006）、media 去重及多消息关联（007）、reminders 表与幂等创建（008）均已实现，并已于 2026-12-19 随正式库 v8 迁移应用。
- **代码状态**：最新 HEAD `fcc126f` 已推送 `docs/reference-mapping`；`bot_main.py` 仍是 composition root，对话路径为 `bot_main.py` + `src/core/conversation.py`；`src/providers/news.py`、`src/providers/llm.py`、`src/core/news.py`、`src/jobs/morning.py` 组成早报链路；channels/agent 仍是契约。

---

## 1. 快速事实

| 项 | 值 |
|---|---|
| 系统 | Windows 11 Home China 10.0.26200 |
| Python | 3.14.7 |
| QQ | QQ NT 9.9.37-54395（2026-12-06 自动升级；NapCat 改用无头运行时） |
| NapCat | 无头运行时 `napcat_manual`（`node.exe index.js` / `start_headless.bat`；`start_napcat.bat` 已切换）；配置在 `napcat_manual\napcat\config`；WS `ws://localhost:3001` |
| 框架 | NcatBot 5.5.11（import 名 `ncatbot`） |
| LLM | yyapi OpenAI 兼容接口；`gpt-6.3-astra`（2026-12-19 起；旧 Claude key 失效，新 key 仅 GPT）；`OPENAI_BASE_URL` 必须带 `www` |
| 存储 | SQLite `data/agent.db`；2026-12-21 已迁移到 schema v13（备份与核对见 §0），2026-12-24 只读核对运行库 schema v14（014 outbox 历史消息回填）；开发同步为 schema v14（versions 1–14）；WAL；FTS5 `trigram` |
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

看到 `Bot 已就绪` 即启动成功；当前开发分支离线测试为 **1925 passed、2 skipped**（2026-12-25 `/qzone post` 全量回归；最新提交 `102a8c5`，本地比远端 `fcc126f` 多 2 个提交待 push；运行中进程启动于 11:38，尚未加载 `3c0f096`/`fcc126f`/`102a8c5`）。NapCat 使用无头方式启动（更新后的 `start_napcat.bat` → `napcat_manual\start_headless.bat`）时必须先退出所有登录同一账号的 PC QQ 客户端，否则会报“当前账号已登录，无法重复登录”。只允许一个 bot 实例，重复启动会重复回复；关闭时先关 bot，再关 NapCat/QQ。

---

## 2. 当前状态表

> 口径：**代码已写** = 有实现（不是只有表/契约）；**测试通过** = 有自动化测试且通过；**已接入运行** = 已部署实例实际会调用（仅开发入口接线不算部署）；**真机验证** = 在真实 QQ/NapCat 上观察到；**已提交** = 对应提交包含（工作区改动不算）。现状（2026-12-25）：运行库与开发均为 schema v14；代码仓库 HEAD 为 `102a8c5`（本地比远端 `fcc126f` 多 2 个提交 `301d22e`/`102a8c5`，待 push），当前运行中 bot 进程启动于 11:38，早于 `3c0f096`/`fcc126f`/`102a8c5`。下表历史行保留当时验收证据；M6/T8b 与 `/qzone post` 新增能力见下方新增行。当前全量为 1925 passed、2 skipped。
>
> ✅ 已具备 · ⚠️ 部分/仅离线/有保留 · ❌ 未具备 · — 不适用

| 能力模块 | 代码已写 | 测试通过 | 已接入运行 | 真机验证 | 已提交 |
|---|---|---|---|---|---|
| QQ 私聊对话（NcatBot → yyapi） | ✅ | ✅ | ✅ | ✅ | ✅ |
| owner 白名单（`OWNER_QQ` 入口拦截） | ✅ | ✅ | ✅ | ✅ | ✅ |
| 群聊静默（只记日志、不回复） | ✅ | ✅ | ✅ | ⚠️ 仅离线验证，无真机记录 | ✅ |
| 纯文本发送（不引用原消息） | ✅ | ⚠️ 无专门断言 | ✅ | ✅ | ✅ |
| `/help` | ✅ | ✅ 含 `/status` 帮助项 | ✅ | ✅ | ✅ |
| `/clear`（只重置召回边界，不删历史） | ✅ | ✅ | ✅ | ✅ | ✅ |
| `bot_uin` 启动自动同步 | ✅ | ❌ | ✅ | ✅ | ✅ |
| 日志（loguru，控制台 + 按天文件，不记正文） | ✅ | ⚠️ 覆盖非 owner/群聊场景 | ✅ | ✅ | ✅ |
| LLM 客户端 + `LLMError` + 失败兜底 | ✅ | ✅ | ✅ | ✅（2026-11-25 上游 503 兜底；2026-12-19 模型换为 gpt-6.3-astra） | ✅ |
| 配置分离（`.env` / `config.yaml`）+ 必填 fail-fast | ✅ | ✅ | ✅ | ✅ | ✅ |
| SQLite schema v1–v14 迁移 + WAL + 迁移前备份 | ✅ 含 001–014 | ✅ 临时库升级/回滚/重复迁移；012–014 保留旧数据；全量 1925 passed、2 skipped | ✅ 2026-12-19 正式库 v3→v8、2026-12-21 正式库 v8→v13；014 已随上一批应用到运行库（schema v14）；迁移前备份/完整性/外键/原有行数核对通过 | ✅ 2026-12-24 只读核对运行库 schema v14（versions 1–14） | ✅ 003 `870058e`；007 `1f99bc9`；008 `2f30211`；009–013 已提交；014 `8678483`；部署见 §0 |
| 10 问关键词证据召回评测 | ✅ 样本 + 离线脚本 | ✅ 受控样本库 10/10 | — 离线工具 | ⚠️ 正式库快照 1/10；样本未完整覆盖 | ✅ |
| 持久化上下文（最近 N 轮 + FTS/LIKE 召回） | ✅ | ✅ | ✅ | ✅ owner 手测召回/重启；受控样本库 10/10；正式库快照 1/10 | ✅ |
| 用户隔离 + 输入/上下文长度上限 | ✅ | ✅ | ✅ | ⚠️ 单用户真机；隔离仅离线测试 | ✅ |
| 入站消息幂等（`channel_message_id` 唯一） | ✅ | ✅ | ✅ | ⚠️ 未专门做重复投递真机 | ✅ |
| 数据模型硬化（事件幂等键、日记/梦/总结唯一+来源、media 多消息关联、reminders） | ✅ 002/004/005/006/007/008 已实现 | ✅ 002–008 临时库测试 | ✅ 2026-12-19 随正式库 v8 部署 | ✅ schema v8 已在正式库生效（新表 reminders/message_media） | ✅ 002/003 已提交；004–006 随隔离提交；007 于 `1f99bc9`；008 于 `2f30211` |
| 分层骨架（channels/core/providers/jobs） | ⚠️ channels/agent/jobs contracts 仍为契约；早报链路已实现 | ✅ 导入及新闻链路测试 | ✅ 早报已接入；私聊仍走 `bot_main.py` + `core/conversation.py` | ❌ | ✅ 新闻链路 `870058e` |
| outbox（幂等 / 7 状态 / 社交和提醒策略） | ✅ `core/outbox.py` + migration 003/012；sending_since 300 秒终态回收 | ✅ 正常发送时间戳、失败/取消、299.999999/300 秒边界、legacy NULL、提醒 missed、队列解阻、dry-run 零写入 | ✅ 2026-12-21 已随 `b6a065e` 部署（M4-1 回收进入运行实例） | ✅ 早报连续两天真机送达；2026-12-19 提醒真机验收；⚠️ 300 秒回收仅离线验证 | ⚠️ 基础实现与 M4-1 `252bcce` 已提交（未推送）；已部署 |
| 调度器（窗口/jitter/job_runs 幂等） | ✅ `core/scheduler.py`；M4-1 去全局 running 锁，M4-2 启动回收 StaleRunning | ✅ 按 `(job,run_date)` 原子认领；启动回收只改 running，重复调用幂等 | ✅ 2026-12-21 已部署（M4-1～2 进入运行实例） | ✅ 自动早报真机；⚠️ 启动补偿有 2026-12-21 实际回执（无事件）；夜间触发与回收仅离线/启动核对 | ⚠️ M4-1 `252bcce`、M4-2 `54f35f5` 已提交（未推送）；已部署 |
| 统一 job 手动执行 / dry-run / fake clock（M2-12） | ✅ SchedulerService.run_job + 5 个业务 job 均接收 `now`/`dry_run` | ✅ 固定时钟、不等待真实业务时段；dry-run 不发 QQ、不写业务结果 | ✅ 早报/回顾定时入口保留注入时钟 | ⚠️ 仅离线验证 | ✅ 随 M2-12 隔离提交 |
| 日事件记录与知识来源 | ✅ `core/events.py`、`MemoryStore.record_event`、004 | ✅ UTC/上海日界线、并发/重启去重、事务/迁移回滚、来源链 | ✅ 已部署；消息/新闻/媒体与四类成功工具动作自动记录 | ✅ 2026-12-19 真机产生消息/图片/工具事件（tool_call 来源链） | ✅ 基础能力随 M2-7 隔离提交；M2.6-8 工具事件 `e970bb2` |
| 其余主动消息 jobs / 启动补偿 | ⚠️ M4-2 仅实现内部启动补偿：上海昨天 daily_writing→daily_dream | ✅ 21 项离线测试；部分完成、失败/遗留 running、跨午夜、主动消息隔离、bot 启动顺序 | ✅ 2026-12-21 已部署；启动时实际执行过 2026-12-20 补偿回执 | ⚠️ 启动补偿有实际 success 回执（当日无事件，未生成产物）；夜间定时触发未验证 | ⚠️ 不补主动消息/reading/memory_consolidation；已提交 `54f35f5`（未推送）；已部署 |
| 新闻三源适配器（量子位 / arXiv / Google AI Blog） | ✅ | ✅ 9 项离线测试 | ✅ 早报调用 | — 独立在线抓取 10/10/20 条，非 QQ 真机 | ✅ `870058e` |
| 新闻规范化 / 去重（canonical URL、标题指纹、tracking 清理） | ✅ | ✅ 20 项新增测试；保留较新条目与原始 URL | ✅ 早报调用 | — 真实三源 40 条；本次无自然重复 | ✅ `870058e` |
| 新闻排序 / 中文摘要 JSON | ✅ `core/news.py` + `providers/llm.py` | ✅ 24 项新增测试 | ✅ 早报调用 | — 40 条真实候选，10/10 首次通过 schema 与接地校验 | ✅ `870058e` |
| 早报（新闻源 → 排序 → 摘要 → 发送） | ✅ `jobs/morning.py`；固定 3 条或诚实兜底 | ✅ 模拟连续两天 + 本地 HTTP/SQLite 端到端 | ✅ 已接入早报调度/命令/outbox | ✅ 2026-12-05 09:10:49、2026-12-06 08:04:55 连续两天自动早报成功，各 3 条带链接 | ✅ M2-6 实现提交；连续两天真机验收完成 |
| 睡前回顾 | ✅ `core/review.py` + `jobs/bedtime.py`；抽取式引用 | ✅ 32 项：owner/日期/来源校验、窗口、跨日、重试、dry-run、本地 HTTP | ✅ 运行实例已注册 22:00–23:30 调度/共享 outbox 轮询及状态 | ❌ 无真实 LLM/QQ 验收（待自然触发） | ✅ 随 M2-8 隔离提交 |
| 日记/日总结 | ✅ `core/daily_writing.py`、`jobs/daily_writing.py`、005 | ✅ 45 项：字数/第一人称、来源/引文、跨日、原子/并发、迁移、dry-run | ✅ 运行实例已注册 23:30 内部任务及状态；不主动发送 | ❌ 真实 LLM 叙事事实一致性待抽检（待自然触发） | ✅ 随 M2-9 隔离提交 |
| 梦 | ✅ `core/dreams.py` + `jobs/dreams.py` + `core/dream_commands.py`；明确标注虚构重组 | ✅ 新增 53 项：来源/并发/跨日/dry-run/迁移/命令权限 | ✅ 运行实例已注册 23:45 内部任务、`/dream [YYYY-MM-DD]` 只读查看与状态 | ❌ 真实 LLM/QQ 待验收（待自然触发） | ✅ 随 M2-11 隔离提交 |
| 轻量数字生活 / 每日阅读笔记 | ✅ `core/reading.py` + `jobs/reading.py`；仅据 RSS/Atom 提要 | ✅ 阅读/配置新增 46 项：来源引文/兴趣隔离、幂等/原子、跨日、开关、日记引用 | ✅ 运行实例已注册 21:00 内部任务与状态；READING_ENABLED 可关闭 | ❌ 真实源/模型待验收（待自然触发） | ✅ 随 M2-10 隔离提交 |
| 多模态图片 v1（入站） | ✅ M2.5-1～7 离线能力完成：聊天/媒体关联与图片事件已接入隔离入口；新增每日额度、描述缓存和视觉缩略图，代码已部署运行实例 | ✅ M2.5-7 当时全量 577 passed、2 skipped；额度/上海日期/用户隔离/缓存/缩略图/原图保留均覆盖 | ✅ 已部署运行实例；2026-12-19 真机图片入站/描述/事件通过 | ✅ 2026-12-19 真机发图理解通过（媒体关联 + 图片事件）；URL 路径与 Clash/TUN 场景未验 | ⚠️ M2.5-1/2 于 `1f99bc9`；M2.5-3 于 `fba9d72`；M2.5-4 于 `0f17c05`；M2.5-5 于 `ed8fb3e`；M2.5-6 于 `ada0f3e`；M2.5-7 于 `0b994a8` |
| 工具调用 v1（四模块 + Agent loop + 审计） | ✅ M2.6-1～8 已部署运行实例；六工具接入 owner 纯文字私聊，4 类成功动作进入 daily_events/回顾；图片不启用工具 | ✅ M2.6-8 当时全量 859 passed、2 skipped；当时新增 63 项（四份新增文件 48 项 + loop/bot 追加 15 项）；安全测试和离线 demo 通过 | ✅ 运行实例已部署并接入 | ✅ 2026-12-19 真机验收：备忘、提醒送达、链接总结、图片、get_news 空结果→summarize_url；search_* 与 get_news 命中路径未验 | ✅ M2.6-1～8 已提交（M2.6-8 `e970bb2`）；未推送 |
| 记忆 v2（embeddings / hybrid / 50 问 / consolidation / provenance） | ✅ M3-1～M3-5 已完成；T8b-1/2 已接入夜间整理/回填与聊天/工具混合检索（默认关闭）；开发 schema v14 | ✅ M3-5 历史新增 29 项；T8b 离线测试与全量 1925 passed、2 skipped；多来源引文、整理写入、只读解析/audit、迁移/隔离/回滚均覆盖 | ⚠️ M3 代码与 migrations 009–011 已于 2026-12-21 部署；T8b 默认关闭且当前进程未加载 `3c0f096`/`fcc126f`；`memory_items` 仍为空 | ⚠️ T8b 默认关闭未验收；M3 本身无真机路径 | ✅ M3-5 `5fa6893`；T8b `3c0f096`/`fcc126f`（已推送）；M3 已随 `b6a065e` 部署 |
| `daily_metrics` v1（user/assistant 消息与命令计数） | ✅ | ✅ | ✅ | ⚠️ 命令计数已见 1；成功对话消息计数待验证 | ✅ |
| `/status`（状态、上海今日消息/命令数） | ✅ | ✅ | ✅ | ⚠️ 已真机看到命令计数 1；消息计数待成功对话验证 | ✅ |
| `/news`、`/simulate morning [--dry-run]` | ✅ owner-only + 命令收据幂等 | ✅ 含重投递/拒绝/dry-run 异常不发 QQ | ✅ 入口接入 | ✅ 2026-12-05/06 自动早报连续两天送达；手动 `/news` 另见历史记录 | ✅ M2-6 实现提交 |
| `/diary [YYYY-MM-DD]`（只读查看，含 mood） | ✅ `core/diary_commands.py` | ✅ 日期/格式/权限/幂等/不调模型/不写库 | ✅ 随 11:38 启动进程加载 | ✅ 已真实 QQ 查看 | ✅ `043a030`；mood 显示 `fdb0524` |
| `/simulate night` | ❌ | ❌ | ❌ | ❌ | ❌ |
| `/dream [YYYY-MM-DD]`（只读查看） | ✅ `core/dream_commands.py` | ✅ 命令权限/幂等/日期边界 | ✅ 运行实例已接入 | ❌ 无真实 QQ 验收 | ✅ 随 M2-11 隔离提交 |
| 可靠性（job_runs / outbox / 补偿 / 故障注入 / 监控 / 每日备份） | ✅ M4-1～M4-5 开发完成，含回归与文档收尾 | ✅ 当前全量 1925 passed、2 skipped；幂等/重试/跨天/恢复演练保留 | ✅ 2026-12-21 已随 `b6a065e` 部署 | ⚠️ 部署后核对启动补偿回执、1 次 tool_chat 计量、/status 与首份每日备份；故障注入/300 秒回收/7 天保留仍仅离线验证 | ⚠️ M4-1 `252bcce`、M4-2 `54f35f5`、M4-3 `f28ba88`、M4-4 `3b63178`、M4-5 `de1dbbc` 已提交（已推送）；已部署 |
| 成本 / 监控 / 每日备份（M4-4） | ✅ llm_usage、UsageRecorder/Service、/status、usage_report、DailyBackupJob | ✅ 用量故障隔离、只读计数、7 天保留/重建/失败清理/恢复演练；M4-5 全量回归通过 | ✅ 2026-12-21 已部署（正式库 v13）；启动时生成首份每日备份 | ⚠️ 已核对 1 次 tool_chat 计量、/status 新字段、`agent-2026-12-21.db` 完整性/外键/schema；7 天保留与正式恢复未真机验证 | ⚠️ 不内置金额单价；已提交 `3b63178`（未推送）；已部署 |
| 测试基础设施（pytest + `tests/unit`） | ✅ | ✅ 1925 passed、2 skipped（2026-12-25 `/qzone post` 全量回归；文档同步未改测试） | — | — | ✅ 最新提交 `102a8c5`，本地比远端多 2 个提交待 push；文档同步未改代码/测试 |
| M4-5 回归 / 文档收尾 | ✅ 五份指定文档已同步 | ✅ 全量 1226 passed、2 skipped；compileall / git diff --check 通过 | — 不改变运行实例 | — | ⚠️ 已提交 `de1dbbc`（未推送）；当时未部署，后续随 2026-12-21 `b6a065e` 部署进入运行实例；无代码/接口/状态/schema/migration 改动 |
| 常开部署 + 30 天实验 | ❌ | — | ❌ | ❌ | ❌ |
| 公开 README / demo / 简历材料 | ✅ README 脱敏；showcase、DEMO.md、RESUME.md（6 条 bullet）、INTERVIEW_QA.md（10 问 10 答）完成 | ✅ 两个离线 demo 已验证退出码 0；M5-4 回归 1226 passed、2 skipped，无新增或修改测试 | — 材料准备，不改运行入口 | — 未对外发布，离线 demo 不代替真机验收 | ⚠️ M5-3 `67590af`、M5-4 `8993463` 已提交并推送（未对外发布）；公开材料中的部署/基线口径待下次同步 |
| 日期回忆 / outbox 历史（migration 014） | ✅ `dated_evidence` 优先、已发送 outbox 回填为 `channel='outbox'` 消息并重算每日指标 | ✅ 离线测试与全量 1925 passed、2 skipped | ✅ 随 11:38 启动进程加载；运行库 schema v14 | ⚠️ 照片/回顾/outbox 历史未完整真机验收 | ✅ `8678483`（已推送） |
| 系统上下文与自我资料（T1–T5、F1–F3） | ✅ 时间/自我资料/头像/空间缓存、人设 `src/prompts/chat.md`、截断顺序、可配置定时与早报窗口 | ✅ 时间/边界/隔离/头像安全/配置校验等离线测试；全量 1925 passed、2 skipped | ✅ 随 11:38 启动进程加载；`.env` 未覆盖新配置，默认值生效 | ⚠️ 时间/资料/头像/空间已观察到；T8a/T6 mood 文案、定时与窗口内触发待验收 | ✅ `043a030`、`294a757`（已推送） |
| 日记 mood + `read_diary` + 睡前回顾自然文案（T6/T8a） | ✅ mood、`diary_event_ids`、owner-only 只读 `read_diary`、两步回顾与逐字 evidence | ✅ 结构/引文/只读/审计/owner 隔离/预算等离线测试；全量 1925 passed、2 skipped | ✅ 随 11:38 启动进程加载 | ⚠️ `/diary` 与 `read_diary` 审计已观察到；T8a 新文案与 T6 mood 待自然触发/抽检 | ✅ `fdb0524`、`56e31f4`（已推送） |
| 阅读源扩展 + 阅读提示 + 主动分享（T7a/T7b） | ✅ 6 个阅读源/6 主题、最低优先级提示（720 字/24h/note 与日各一次）、默认关闭 `reading_share`（周上限 2） | ✅ 离线 feed/绑定/预算/周窗口/幂等/安静时段等测试；全量 1925 passed、2 skipped | ✅ 源扩展与提示随 11:38 进程加载；主动分享默认关闭未注册 | ❌ 真机未验收 | ✅ `984704c`、`c833656`、`5f0445e`（已推送） |
| 夜间记忆整理 / embedding 回填（T8b-1） | ✅ `MemoryConsolidationJob`、`MemoryEmbeddingJob` 接入调度，默认关闭，时间可配 | ✅ 配置/接线/惰性 provider/回填离线测试；全量 1925 passed、2 skipped | ❌ 未加载（`3c0f096` 晚于进程启动）；默认关闭 | ❌ 未验收 | ✅ `3c0f096`（已推送） |
| 混合记忆检索接入聊天/工具（T8b-2） | ✅ `search_memory`/`search_knowledge` 与聊天上下文接入 `HybridRetriever`，日期证据优先、失败回退，默认关闭 | ✅ 定向 + 全量 1925 passed、2 skipped；owner 隔离/`/clear`/回退/预算覆盖 | ❌ 未加载（`fcc126f` 晚于进程启动）；默认关闭 | ❌ 未验收 | ✅ `fcc126f`（已推送） |
| QQ 空间发表（`/qzone post`，owner-only） | ✅ 默认 `ugc_right=64`，支持 `--private/--friends/--public`、`--dry-run`、8 秒超时、失败/超时无自动重试、无模型发布工具 | ✅ 新增 77 项离线用例；全量 1925 passed、2 skipped | ❌ 未加载（`102a8c5` 晚于 11:38 进程启动） | ❌ 未真机发表 | ✅ `102a8c5`（本地，待 push） |

**表内关键证据**

> 以下为各任务当时的验收/提交记录；部署状态以 §0 与 §2 表为准（M3/M4 代码与迁移已于 2026-12-21 部署；M6/T8b 与 `/qzone post` 已于 2026-12-25 开发完成，其中 T8b 默认关闭且尚未被当前进程加载；`301d22e`/`102a8c5` 待 push）。历史条目中的“未推送”为当时状态；`fcc126f` 及之前提交已推送到 `origin/docs/reference-mapping`（公开材料仍未对外发布）。

- M6 自我感知与人设改造（2026-12-25）：T1–T5、F1–F3、T6、T8a、T7a、T7b、T8b 全部实现并提交 `8678483`–`fcc126f`，`fcc126f` 已推送 `docs/reference-mapping`；当时全量 1848 passed、2 skipped，`compileall` 与 `git diff --check` 通过。新增能力均在默认配置下保持原行为：`READING_SHARE_ENABLED`、`MEMORY_CONSOLIDATION_ENABLED`、`MEMORY_EMBEDDING_ENABLED`、`MEMORY_RETRIEVAL_ENABLED=false`（检索模式默认 hybrid）；运行库与开发 schema v14，无新 migration。内部文档已同步；当前运行进程启动于 11:38，尚未加载 `3c0f096`/`fcc126f`；重启加载、宿舍 `.env` 调整与真机验收待 owner 批准。
- `/qzone post`（2026-12-25）：owner-only 命令，默认 `ugc_right=64`，支持 `--private(64)/--friends(4)/--public(1)` 与 `--dry-run`；保留正文换行与内部空格，正文上限 2000 字；复用命令收据防重，单次 `send_qzone_msg` 8 秒超时、失败/超时绝不自动重试并提示结果未知；不注册模型发布工具，不写 `messages`/`outbox`。新增 77 项离线测试，全量 1925 passed、2 skipped，`compileall`/`git diff --check` 通过；提交 `102a8c5`，与文档同步 `301d22e` 一起待 push；当前运行进程未加载，未实际发表说说，待真机验收。

- M3-4（2026-12-19）：新增 migration 010、`memory_manager.py`、`memory_consolidation.py` 与未注册的 `jobs/memory_consolidation.py`。`memory_items` 新增 scope/topic/status、superseded_by、condensed_at/faded_at/updated_at 和作用域/active-topic 索引；MemoryManager 提供用户+scope 隔离的 add/update/delete/get/list，同话题新记忆替代旧 active 并保留 superseded 行，正文变更/替代/删除会清理全部模型 embedding。HybridRetriever 只返回指定 scope 的 active memory，EmbeddingService backfill 只扫描 active memory。夜间任务只处理 owner 的 `scope=user`：当日合格 daily_events 经严格 schema、来源 ID 与逐字引文校验抽取；experience 满 7 天单次概要、满 60 天淡出，非 experience 永不自动压缩/淡出；LLM 在事务外，所有记忆变更与 `memory_consolidation:YYYY-MM-DD` ledger 在单个 `BEGIN IMMEDIATE` 中提交，dry-run 完全不写库。新增 71 项离线测试，全量 1086 passed、2 skipped；未注册 scheduler/bot，未调用真实 LLM/网络，开发 schema v10、正式库 v8，未部署；已提交 `2ce1da1`（未推送）。

- M4-1（2026-12-20）：新增 migration 012 `outbox.sending_since`，v11→v12 保留旧 outbox 行且旧 sending 的时间戳为 NULL。SchedulerService 删除全局 `status=running` 查询，仅以 `BEGIN IMMEDIATE` 原子认领 `(job,run_date)`；同进程不同任务继续由 `_owner_lock` 串行，不同 SchedulerService 实例可执行不同任务，同一任务仍只能认领一次。Outbox 认领 sending 时写时间戳，成功、已知失败和取消 pending/failed 时清空；每次非 dry-run flush 先在单事务回收无有效时间戳或满 300 秒的 sending 为 `failed/attempts=3/last_error=StaleSending`，提醒仅把仍 pending 的 reminder 同步 missed，不调用发送成功副作用，也不重发结果未知的消息。新增 11 项离线测试，全量 1126 passed、2 skipped；开发 schema v12，未做启动补偿或崩溃 job_runs running 恢复；已提交 `252bcce`（未推送），未部署。

- M4-2（2026-12-20）：`SchedulerService.recover_stale_runs()` 在启动阶段将所有遗留 running 原子更新为 `failed/StaleRunning`；`StartupCompensator` 随后只计算上海昨天，按 `daily_writing`、`daily_dream` 顺序经现有 `run_job` 补偿，已有 success/skipped 不重跑，failed 可重试，单任务异常隔离后继续。`bot_main.on_startup` 等待补偿完成再注册/启动调度器；不补早报、睡前回顾、提醒、share、proactive_chat、每日阅读或 memory_consolidation，不调用 outbox/send_text，不追补更早日期。新增 21 项离线测试，全量 1147 passed、2 skipped；无 migration，开发 schema 仍 v12；已提交 `54f35f5`（未推送），未部署。

- M4-3（2026-12-20）：新增 `tests/unit/test_fault_injection.py` 的 11 项离线确定性故障注入测试。断网覆盖 outbox 连接失败后重试成功、三次失败终态，以及真实 DailyWritingJob/DreamJob 模型连接失败后次日补偿；超时覆盖发送中取消、299.999999/300 秒边界、提醒 missed/队列解阻和内部任务 TimeoutError 重试；重复覆盖同任务并发、QQ 文本/命令重投、连续启动补偿、并发重复入队/flush；跨天覆盖 UTC 表示的上海 00:05 启动、任务执行跨午夜、过期社交消息不补发和关闭夜间提醒顺延 08:00。逐项验证发送、产物、job_runs、outbox、指标和事件不重复，异常标记文本不入库。未发现业务实现缺陷，未改业务代码；全量 1158 passed、2 skipped；无 migration，schema v12；已提交 `f28ba88`（未推送），未部署。

- M4-4（2026-12-20）：migration 013 新增 llm_usage（chat/tool_chat/json/vision 的 UTC ts、上海 date、内部 task/model、token 和单次请求耗时），不存 prompt/响应正文、不内置单价；四类 provider 每个成功 API 响应单独计量，修复重试也计，记录失败不影响主调用。UsageService、/status 与 usage_report 均只读。DailyBackupJob 启动时独立补做上海当天，再注册 04:00 Cron，经 job_runs 幂等；不进入 StartupCompensator，不新增发送。VACUUM INTO 临时文件，完整性/外键/schema 校验通过后原子替换，合法同日备份不重写；仅清理自身命名、日期合法且超出 7 天的文件，失败保留旧备份并清理临时文件。临时库恢复演练验证关键表、schema、完整性和 migrate 无操作。新增 68 项测试，全量 1226 passed、2 skipped；开发 schema v13，009–013 未部署；已提交 `3b63178`（未推送），未部署。

- M4-5（2026-12-21）：全量回归复跑 1226 passed、2 skipped；compileall 与 git diff --check 通过。只更新 PLAN、HANDOFF、README、DESIGN、DECISIONS 五份文档，清理过时的当前阶段/基线/迁移规则/下一步与暂缓条目，保留历史任务数字及部署/回滚证据；新增 D57。无业务代码、测试、接口、状态、schema 或 migration 改动；开发仍 v13，正式库仍 v8，009–013 未部署。M4-1～M4-4 已提交（未推送）；M4-5 已提交 `de1dbbc`（未推送），未部署。下一步 M5 由 owner 决定，不自动开始。

- M5-3（2026-12-21）：README 重写为公开脱敏版，区分运行 M2/v8 与开发 M3/M4/v13，保留两天自动早报、50 问三模式与 1226 passed、2 skipped 的真实证据及限制；不链接内部 PLAN/HANDOFF。新增 scripts/demo_showcase.py，真实模块演示多来源/audit、失败重试与 300 秒终态回收/队列解阻、昨天内部补偿、计量/7 天备份/临时恢复；固定虚构数据、假发送器/任务与注入时钟，仅临时目录，无网络/真实模型/QQ/BGE，退出码 0，既有 demo_tools 退出码 0。新增 docs/DEMO.md（约 4 分 30 秒讲稿）与 docs/RESUME.md（6 条中文 bullet）。无业务代码/测试/接口/状态/schema/migration 改动；schema 仍 v13，009–013 未部署；M5-3 已提交 `67590af`（未推送），未部署、未对外发布。

- M5-4（2026-12-21）：新增 docs/INTERVIEW_QA.md，10 问 10 答，覆盖定位/分层、记忆/50 问指标/来源、幂等与补偿/四类故障、工具安全、计量备份和工程局限；每题附可追问点/诚实边界，区分 M2/v8 已部署与 M3/M4/v13 未部署，不虚构留存、上线范围或成本比例。同步 PLAN/HANDOFF 状态、README 文档链接与目录、第 9 节公开材料契约及 D59；README 其余公开内容不变。本轮无新增或修改测试，全量复跑 1226 passed、2 skipped，compileall 与 git diff --check 通过；仅文档，无代码/接口/状态/schema/migration 改动。M5-1 仍等待主机，30 天实验未开始；已提交 `8993463`（未推送），未部署、未对外发布。

- 部署检查点（2026-12-21）：owner 批准后将运行实例 `docs/reference-mapping` 从 `3332662` 快进到 `b6a065e`（回滚分支 `backup/pre-m3m4-deploy-3332662`）；正式库 v8→v13，部署前手动备份 `data/agent.db.pre-v13-deploy-20261221-224538.bak` 与自动备份 `data/agent.db.a997eaecd1044f49b41759ca3c42f216.bak` 校验通过；部署后 owner 两次 `/status` 与只读核对确认 messages 156→158、1 次 `tool_chat` 计量（1869/15 tokens）、`daily_backup` 2026-12-21 success（`data/backups/agent-2026-12-21.db`，schema v13）、`daily_writing`/`daily_dream` 2026-12-20 启动补偿回执 success；outbox 失败 1 为部署前旧 `morning_news`；2026-12-22 只读检查发现实例自 12-21 23:13 断线后停止，夜间任务未运行。详见 §0 与 D60。

- M3-5（2026-12-20）：新增 migration 011 `memory_sources`（一条记忆可关联多个 daily_event，并保存逐字引文，不回填旧数据）、`MemorySource` 与 `MemoryManager.add(..., sources=...)` 的归属/引文/规范来源校验；created/superseded 同事务写来源，unchanged 追加新事件且不覆盖首次引文，update/概要/淡出保留来源，delete 显式清理。夜间整理把候选 quote 落库，ledger 与返回仍只含计数。新增只读 `provenance.py`，按 owner+scope 解析 memory_source 或 legacy link，沿 daily_event 与 knowledge 二级来源追到 message/media/news/knowledge/tool_call/memo/reminder，并提供不含正文/引文的 audit。新增 29 项离线测试，全量 1115 passed、2 skipped；开发 schema v11，未接聊天/工具/调度器/bot，未调用真实网络/LLM，未部署；已提交 `5fa6893`（未推送）。
- M3-3（2026-12-19）：新增 `tests/eval/memory_v2_dataset.json`、`scripts/eval_memory_v2.py`、`tests/unit/test_memory_v2_eval.py`。数据集含 92 条全虚构文档、50 题（关键词 10、语义 15、短查询/知识/核心/时效/重要性各 5），digest `853dbed13a16e441df08da507e04a4bea7d5bc719e870f7a42b68f50fe26033e`；固定 `2026-01-01T00:00:00Z`，每次创建临时 schema v9 库并为两个虚构用户回填本地向量。真实命令 `python -m scripts.eval_memory_v2 --seed --model-path "D:\agent\data\models\bge-small-zh-v1.5"` 连续两次结果一致：fts accuracy@1/recall@1/3/5/MRR=`0.48/0.48/0.68/0.70/0.5850`，vector=`0.78/0.78/0.92/0.94/0.8483`，hybrid=`0.58/0.58/0.82/0.90/0.7167`；hybrid-minus-fts=`+0.10/+0.10/+0.14/+0.20/+0.1317`。三模式跨用户泄漏和清空边界违规均为 0；报告位于 `data/eval/results/20261219T135001Z_memory_v2_seed_1a7ee761.json` 与 `20261219T135254Z_memory_v2_seed_96ab5a3c.json`（gitignored）。新增 26 项测试，全量 1015 passed、2 skipped；未改权重、未接工具/聊天、未部署；已提交 `5646d0d`（未推送）。

- M3-2（2026-12-19）：新增 `src/core/hybrid_retrieval.py`，以 `memory_items` 为 core、`messages`/`knowledge_notes` 为 archive；支持 fts/vector/hybrid 三模式，默认 hybrid 权重为 FTS 0.35、vector 0.45、recency 0.10、importance 0.10，30 天半衰期并给 core 0.05 bonus。FTS 使用 trigram phrase/<3 字 LIKE，向量候选校验当前正文 SHA-256 并排除 stale vector；message 尊重 `conversation_clear_after`，检索和 core memories 均只读。新增 59 项测试，全量 989 passed、2 skipped；无新 migration，未改 M3-1 文件，未接工具/聊天、未部署；已提交 `a49cc9f`（未推送）。

- M3-1（2026-12-19）：安装并固定 `sqlite-vec 0.1.9`、`transformers 5.27.1`、`tokenizers 0.23.3`、`safetensors 0.8.0`、`huggingface-hub 2.8.0`；既有 `torch 2.14.1+cpu`、`numpy 2.5.4`、OpenAI/NcatBot 版本未变。模型位于 `D:\agent\data\models\bge-small-zh-v1.5`，revision `7999e1d3359715c523056ef9478215996d62a620`，权重 SHA-256 `354763b9b1357bc9c44f62c6be2276321081ed2567773608c0d0785b61d5a026`，config SHA-256 `3853a7979202c348751b753e36f579c41d8da7d36af617d3d907e1fc9b441f2a`。migration 009、provider/vector store/service、回填与 smoke 脚本完成；新增 71 项测试，全量 930 passed、2 skipped。真实模型 smoke：512 维、全部有限、L2 范数约 1、重复差 `8.94e-08`、相近句 `0.6551` > 无关句 `0.3847`、临时 sqlite-vec 检索命中。开发/临时库 schema v9；正式库仍 v8，未接聊天/工具、未部署；已提交 `00f32e5`（未推送）。回填脚本不自动迁移目标库，要求 `--db` 已升级到最新 schema；`--dry-run` 不加载模型、不写库。

- M2.6-2（2026-12-04 复核；实现于 2026-12-03）：纯内存 ToolRegistry、ToolContext/ToolSpec/ToolResult/ToolError 契约完成；严格 Pydantic 参数 schema 校验、owner/启停过滤和安全错误码由 36 项新增测试覆盖。全量 613 passed、2 skipped；无业务工具或 bot 接入。
- M2.6-3（2026-12-04）：新增 provider 工具调用适配、最多 5 次请求的串行工具循环及 `tool_calls` 审计；非法参数/未知/停用/越权拒绝执行，handler 错误仅回传安全错误类别。21 项离线审计/循环测试，全量 634 passed、2 skipped，compileall 与 diff check 通过；业务工具/最终聊天接入未完成；未访问正式库/QQ；代码未提交。
- M2.6-4A/4B（2026-12-13）：migration 008、MemoStore、ReminderStore、owner-only `memo_create`/`reminder_create`、ReminderService 和 outbox reminder 状态同步已完成；创建幂等、pending→sent/missed/cancelled/done、failed 取消、sending 拦截、skipped→missed、dry-run 和重复入队保护均由定向测试覆盖。提醒/outbox/工具定向测试 94 passed；全量 687 passed、2 skipped；compileall、diff check 通过。实现已于 `05ffcae` 提交，正式库/QQ 未访问。
- M2.6-5（2026-12-13）：新增只读 `SearchService`、`search_memory`/`search_knowledge` owner-only 工具和 20 项测试；messages 检索复用 `MemoryStore.search` 并应用 `conversation_clear_after`，knowledge_notes 按长度走 FTS phrase 或转义 LIKE；返回 UTC aware 来源命中，工具以上海时间展示，内容最多 500 字符。定向测试 20 passed；全量 707 passed、2 skipped；compileall、diff check 通过。未接工具循环、ConversationService 或 bot，未访问正式库/QQ，未提交。
- M2.6-6（2026-12-17）：新增 `WebFetcher`、`WebSummarizer` 与 owner-only `summarize_url`；仅允许 http/https，逐跳解析并固定全部已校验 global 地址，限制 3 次重定向、2MB、10 秒和文本类 MIME，HTML 跳过非正文标签并截断到 8000 字符；摘要提示把网页视为不可信数据，复用 JsonLLMProvider 的一次结构化修复。定向测试 46 passed；全量 753 passed、2 skipped；compileall 通过。未接工具循环、ConversationService 或 bot，未调用真实网络/LLM，未访问正式库/QQ，未提交。
- M2.6-8（2026-12-17，已提交 `e970bb2`）：开发分支 owner 纯文字私聊经工厂组装六工具进入 ToolLoop，图片保持无工具路径；成功审计后仅四类非空成功动作记 tool 事件，UTC/上海日期、审计来源链、500 字符截断、去重和回顾引用均验证。新增 63 项测试：四份新文件定向 48 passed，原 loop/bot 文件只追加 15 项；全量 859 passed、2 skipped；compileall 与离线 demo（退出码 0）通过，diff check 通过。注入隔离、私网/DNS/重定向/mapped IPv6 拦截、resolver/fetch 超时、5 次 provider/4 次执行/4 success+1 limit、敏感异常脱敏和事件故障隔离通过。运行实例保持 130aed9；未访问正式库，未启动真实 QQ/NapCat/bot，未联网/调用真实 LLM。
- M2.6-8 边界：写操作不二次确认（仅提示词要求意图/内容/时间明确，不明确先问）；工具事件尽力而为，失败只记异常类型；审计 message_id 仍为 NULL；链接/多轮工具可能变慢；工具动作与最终消息不在同一事务，回答失败不撤销已成功动作。未部署能力不等于真机已验收。
- M2.6-7（2026-12-17）：新增只读 `NewsQueryService` 与 owner-only `get_news`，仅查询 news_items 七个字段；主题多词 AND、LIKE 字面转义、UTC 时间闭区间、发布时间/score/id 降序、非法行过滤和 3–4 条上限均通过；按上海时间展示来源与链接，标题/摘要各最多 200 字符。定向测试 43 passed；全量 796 passed、2 skipped；compileall、diff check 通过。正常与 dry-run 结果一致，全表行数与内容不变；无结果仅返回固定提示，不自动抓取。未接工具循环、ConversationService 或 bot，未联网/调用真实 LLM，未访问正式库/QQ；已提交为 `c8b69fa`。
- M2.6-1 spike（2026-12-03）：yyapi `claude-sonnet-5` 10/10 单工具调用合法；多工具返回 2 个且均合法；对应 `role=tool` 结果回传后返回最终文本；共 12 次请求，无错误。API 平均延迟 2215.82 ms（单工具），token/费用未记录。仅验证兼容接口，不代表生产工具或 QQ 已接入；脚本和报告已于 `dd7bab4` 提交。详见 `docs/spikes/M2.6-1_tool_calls_spike.md`。

- 真机：owner 已在 2026-11-24 提供旧内容召回、`/clear` 隔离、新内容召回与重启后召回的手测结果；清空后的误导性“首次对话”提示已修复并手测通过。2026-11-25 只读核对正式库 schema v2、1 个用户、46 条消息；旧消息仍在，清空边界生效。
- 召回：`data/eval/results/20261125T042846Z_seed_1614a293.json` 为受控样本库 10/10；`20261125T042845Z_database_61f52ae0.json` 为正式库快照 1/10。前两条代号在清空边界之前，第三条可召回；其余合成样本未完整进入正式库。报告不含正文/账号，正式库文件哈希未变化；口径见 `tests/eval/README.md`。
- 测试：`python -m pytest -q` → 1925 passed、2 skipped（2026-12-25 `/qzone post` 全量回归；文档同步无新增或修改测试）。两个 skipped 为 Windows symlink 权限测试；compileall 与 git diff --check 通过。
- 早报验收（已完成）：2026-12-05 自动早报 09:10:49 开始、09:10:55 outbox sent，3 条中文带链接；2026-12-06 自动早报 08:04:55 开始、08:05:01 outbox sent，3 条中文带链接。两次 `job_runs` 均 success、attempts=1、无兜底；两天命令计数均 1（仅 `/status`），无手动 `/news`。2026-11-28 手动 `/news` 与 2026-11-29 单日自动兜底只保留历史观察，不计入验收。
- 隔离分支核对（2026-11-30）：基线 HEAD `1f99bc9`；M2.5-3 阻塞修复后全量 pytest 514 passed、2 skipped，compileall 通过。NcatBot file_id 路径改用 `event.api.get_file(file_id)`；URL 仅允许解析到 global IP，最多 5 次重定向且每跳复验；本地路径须位于显式 `allowed_local_roots`。正式库未访问或迁移。隔离分支未合并、未部署；真实 QQ 收图及 get_file 对真实 image file_id 的支持仍待 owner 真机验收。
- M2.5-1 spike（2026-11-29）：NcatBot 5.5.11 的 Image 字段、filter_image()、异步 event.get_attachments()、本地文件/URL mock 下载、图文保留和 4 图上限通过离线自检；本轮 yyapi data URL 成功（3076.33 ms，193 字符），远程 HTTPS URL 成功（1766.98 ms，114 字符），均有中文且无错误。M2.5-1 标记 [x]，真实 QQ 收图仍由 owner 验收；详见 docs/spikes/M2.5-1_vision_spike.md。
- M2.5-2 media 存储（2026-11-29）：migration 007 完成 v1–v6→v7、迁移前备份、失败回滚、重复迁移、旧 `media` 行保留及 `message_media` backfill；同图多消息关联、用户隔离、并发、FTS、过期仅删原图且保留 `media` 元数据/links、失败回滚均通过。媒体定向 25 passed、1 skipped，全量 487 passed、1 skipped；仅在临时 SQLite 验证，未迁移正式库；Windows symlink 权限测试跳过。
- 早报：新闻 48 小时/论文 72 小时，排除无时间和未来条目，至少 3 个候选才调用 LLM；保存恰好 3 条中文摘要、原始标题/来源/URL。`news_items.pushed_at` 与 outbox sent 在同一事务更新；失败复用首次 payload，避免重试重新生成。预览脚本 `python -m scripts.eval_morning` 仅访问真实源/LLM及临时库，报告在 `data/eval/results/20261126T142205Z_morning_preview.json`（gitignored），3 条且库内容不变；此证据不代表摘要事实准确率或连续两天 QQ 投递。
- 早报命令：`/news`、`/simulate morning` 只在 08:00–09:30 发送；`/simulate morning --dry-run` 全天可验证生成，不发任何 QQ（含异常回复），不写新闻/outbox/job_runs，但入口仍写命令幂等收据和计数。直接 job dry-run 连命令收据也不写。QQ 命令 dry-run 不返回预览；查看实际预览使用本地评测脚本报告。
- 调度器：`SchedulerService.start(bot)` 在 `bot.on_startup` 调用，在 `on_close` 取消并等待任务清理；上海时区、可注入业务时钟、窗口内 Cron jitter，执行前复查窗口。默认 coalesce=True/max_instances=1/misfire_grace_time=30；M4-1 起不再用全表 running 锁，同进程任务由 `_owner_lock` 串行，job_runs 按 `(job,run_date)` 原子认领，success/skipped 去重、failed 可重试，异常只存类型并原样抛出。SQLite 在线程中执行；正常取消落 failed。M4-2 在启动调度器前回收全部遗留 running 为 failed/`StaleRunning`，再只补上海昨天的 daily_writing 与 daily_dream；不补主动消息、reading 或 memory_consolidation。 M4-4 另经 run_job 独立启动补做当天 daily_backup，再注册上海 04:00 Cron，不进入 M4-2 outcomes；失败仅记录异常类型，不阻止启动。
- outbox：`enqueue` 保留首次 payload、kind-specific 幂等键；`flush` 用 SQLite 原子认领并按用户串行，只有成功 `sent` 计额度；社交默认 3/硬上限 4 条与 90 分钟间隔，提醒独立 20 条，关闭夜间提醒时顺延 08:00 并重算宽限。迁移 003 新增 `attempts/last_error`，错误仅存类型且原样抛出；migration 012 新增 `sending_since`。发送中断先保留 `sending`，非 dry-run flush 对无有效时间戳或满 300 秒的行按结果未知回收为终态 `failed/attempts=3/StaleSending`，不重发、不补写成功副作用；提醒同步 missed。端到端 exactly-once 仍无法保证。M4-1 已于 2026-12-21 随 `b6a065e` 部署到运行实例；300 秒回收目前仅离线验证，2026-12-05/06 连续两天真实 QQ 自动投递验收完成。
- `/status`：owner 于 2026-11-25 的真机截图显示命令计数为 1，证明命令计数已在真机运行；入口先记录本次命令，因此该数包含本次 `/status`。user/assistant 计数只包含成功写入的对话；同日普通消息遇到 `503 - No available accounts` 并触发兜底，故成功对话计数尚未得到真机验证，这不是本地计数代码故障的证据。`/status` 现按内存运行状态显示业务调度/outbox 是否启用及下次早报时间；M4-4 新增今日 LLM 次数/token、outbox 队列、近 24 小时失败/运行中任务、最近成功备份与下次备份；状态查询仅只读 SQL，不调用 LLM、不展示正文/错误文本/密钥。
- `daily_metrics` v1：消息写入与当天消息数 upsert 同一事务，按已保存记录重算，重复刷新不累加；已触达日期会包含该日旧消息，不批量回填其他历史日期。支持 `/help`、`/帮助`、`/clear`、`/status` 命令计数，自启用后记录，不追算过去命令。agent_state 的 metrics_command 收据按 channel/message_id 去重，重复投递不再执行/回复，重启与跨日仍有效；`/clear` 边界更新与命令收据/计数同事务。系统消息、命令文本及命令回复不计为 user/assistant 聊天数，LLM 失败不计数。无需新增 migration，正式库未手动修改。
- 新闻摘要：`python -m scripts.eval_news_digest` 对 40 条真实公开候选做 10 次调用，首次 10/10 通过 schema/标题来源URL 接地校验；报告 `data/eval/results/20261125T143910Z_news_digest.json`；另存同名前缀 `_source_audit.json` 的二次抓取来源快照，抽查首末轮的主要数字均可对应源摘要。摘要依据 feed 内容，不抓取全文；程序接地校验不等于语义真实性校验。
- M1-10：删除 `src/llm/context.py` 及 `tests/unit/test_context.py`；README 目录和 HANDOFF 架构/技术债指针已同步。
- Git：M1 代码已按 owner 批准提交至 `2101d0c`；未推送。

### 2.1 已知问题 / 技术债

- 本机 Clash/TUN 会把域名解析到 `198.18.x.x`，当前 `_public_addresses` 的 `is_global` 校验会拒绝这类图片 URL；这是本机环境限制，不放宽默认校验，也不默认允许 `198.18.x.x` 或私网。M2.5-5 已保留严格校验与失败降级；真机先确认 NapCat 的 `file`/`get_file` 是否提供可读本地路径，只有 URL 时再由 owner 决定显式使用代理 `127.0.0.1:7890` 或保留降级。每日图片额度默认 20 张，按上海日期统计新建 media 行；超额图片不下载/存储/调用视觉，原文仍可进入对话。相同 hash 已有 caption/OCR 时复用，不重复视觉调用。仅视觉副本用 Pillow 缩至最长边 1568 px；原图留在被忽略的 `data/media/`。日志只记错误类型，不记图片、描述、OCR、URL 或密钥。
- M1-10 已删除旧内存上下文及其专属测试；当前只保留 `src/core/conversation.py` 的持久上下文实现。
- `src/channels/qq.py`、`src/core/agent.py`、`src/jobs/contracts.py` 只是契约；`src/providers/llm.py` 的 `LLMProvider` 仍是契约，`JsonLLMProvider` 已实现独立结构化调用。**不要根据目录名判断功能已实现**。
- migration 008 已新增 `reminders` 表；MemoStore/ReminderStore、ReminderService、创建工具及 4B 的 outbox 发送和 `sent/missed/cancelled/done` 联动均在隔离分支完成。004–007 分别补齐日事件/知识来源、日记/总结/梦约束及 media 关联；002 补齐 `messages.channel_message_id`。
- M4-1 已删除调度器全局 `job_runs.status='running'` 检查；M4-2 已在启动阶段把所有遗留 running 回收为 failed/`StaleRunning`，使同一 `(job,run_date)` 可按 failed 规则重跑。跨任务串行仍依赖单进程单实例约定，同进程由 `_owner_lock` 保证。
- M4-1 已实现 sending_since 终态回收，M4-2 仍只补上海昨天 daily_writing/daily_dream；M4-1～M4-4 已于 2026-12-21 部署到运行实例；M4-3 故障注入仍仅离线，M4-4 用量监控/每日备份已在运行实例生效（见 §0）。每日备份另走当天 job_runs，不进入 StartupCompensator outcomes，不补主动消息。
- M3 代码与 migrations 009–011 已于 2026-12-21 随 `b6a065e` 部署，但 HybridRetriever、记忆整理 job 未接入聊天/工具/调度；`memory_items` 为空，无 M3 真机路径。
- 本地实例尚未常开：2026-12-22 只读检查显示 bot 自 2026-12-21 23:13 NapCat WebSocket 断线后停止，12-21 23:30/23:45 内部任务、12-22 04:00 备份与早报均未运行；重启后启动补偿只补上海昨天内部任务，过期主动消息不补发；常开部署属 M5-1。
- 图片-only 消息的空事件内容问题已由 M2.5-5 的 `[图片]` / `[图片 x N]` user 消息占位解决；M2.5-6 已在 link 事务中写入图片 daily_event，并可由回顾/日记候选加载。
- M4-4 已实现每日 04:00 上海备份与启动补做当天、7 天保留及离线恢复演练，已于 2026-12-21 部署到运行实例；启动时生成首份 `data/backups/agent-2026-12-21.db` 并通过完整性/外键/schema v13 校验。7 天保留周期与正式恢复未经真机验证；任何恢复/迁移仍须 owner 批准。
- `config.yaml` 的 `webui_token` 与 NapCat 实际 `webui.json` 不一致；WS token 一致，`skip_setup: true` 下不影响消息连接，但 WebUI 登录会失败。
- 旧版交接/计划和早期 `docs/README.md` 已删除；需要追溯时用 git 历史，不要从旧文件读取现状。
- 正式库尚无完整 10 问样本，且 `/clear` 会隔离旧测试消息；受控样本库与正式库结果必须分开报告。当前评测只覆盖关键词证据召回，未覆盖自然语言 query 提取或 LLM 最终回答准确率（见 `tests/eval/README.md`）。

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

旧内存上下文模块已删除；当前上下文由 `src/core/conversation.py` 提供。

### 3.2 目标分层（未完成）

| 层 | 职责 | 现状 |
|---|---|---|
| `channels/` | 解析 NcatBot 事件为 DTO；发送纯文本 | 仅 `qq.py` 契约 |
| `core/` | 对话、记忆、调度、outbox、媒体、工具编排 | M3-4/5 记忆整理与 provenance；M4-2 startup.py；M4-4 usage.py（尽力写入/只读聚合）、backup.py（校验/原子备份/保留）并扩展 status.py；M6 新增 self_context.py、self_profile.py、diary_commands.py、reading_share.py、retrieval.py 混合入口、review.py 自然文案 |
| `providers/` | LLM、新闻、视觉、embedding | `news.py` 已实现独立抓取与可选 `sources`；`reading_sources.py` 提供阅读源目录；`avatar.py` 仅下载白名单 qlogo 头像；`llm.py` 已实现 JSON 模式/schema/接地/单次修复；`vision.py` 已实现离线视觉结构化输出；私聊 LLM 仍在 `src/llm/client.py`；M4-4 四类调用均接入可选 usage，记录失败不影响主流程 |
| `storage/` | 连接、PRAGMA、迁移 | db.py + migrations 001–014（schema v14，014 为 outbox 历史消息回填）；运行库与开发均为 schema v14（009–013 于 2026-12-21 部署，014 已随上一批应用） |
| `jobs/` | 定时任务，全部幂等 | 主分支 `morning.py`；另有 `bedtime.py`、`daily_writing.py`、`reading.py`、`dreams.py`、`backup.py`（DailyBackupJob）、`self_sync.py`；`reading_share.py`、`memory_consolidation.py`、`memory_embedding.py` 默认关闭/按配置注册；均经 `SchedulerService` 调用；`contracts.py` 仍是契约 |
| `utils/` | 日志、时间、文本 | `logger.py`、`napcat_sync.py` 已用 |

`bot_main.py` 是 composition root：`sync_bot_uin()` → `BotClient()` → 注册 handler → 在 `on_startup` 先执行 M4-2 内部补偿，再独立补做当天 daily_backup，注册每日 04:00 备份及既有任务并启动 scheduler；不要在模块导入时启动后台任务。目标目录与接口详见 [`docs/DESIGN.md`](docs/DESIGN.md) §3。

### 3.3 当前目录要点

```text
bot_main.py              当前入口（NcatBot 事件 + 私聊 AI）
src/config.py            .env / config.yaml 读取；owner 判断
src/core/                conversation.py、memory.py、memory_manager.py、memory_consolidation.py、provenance.py、usage.py、backup.py、hybrid_retrieval.py、embedding_service.py、vector_store.py、self_context.py、self_profile.py、diary_commands.py、qzone_commands.py、reading.py、reading_share.py、review.py、retrieval.py 等
src/storage/             db.py + migrations/001–014（运行库与开发均为 schema v14）
src/llm/                 client.py（当前私聊 LLM）
src/providers/           news.py、reading_sources.py、avatar.py、llm.py、vision.py、embeddings.py（本地 BGE；local_files_only）；core/media_image.py 只供视觉缩略图
src/prompts/             chat.md（默认人设；可由 SYSTEM_PROMPT / SYSTEM_PROMPT_FILE 覆盖）
src/jobs/                morning.py；另有 bedtime.py、daily_writing.py、reading.py、dreams.py、backup.py、self_sync.py；阅读分享、记忆整理、embedding 回填任务默认关闭/按配置注册；contracts.py（契约）
src/channels/            qq.py（契约，未接管运行）；qq_self.py 封装 NapCat 只读自我资料动作
src/utils/               logger.py、napcat_sync.py
scripts/usage_report.py    只读用量报告，显式 --db / --days / --end-date
scripts/eval_memory_v2.py  M3-3 临时库三模式评测；不提供正式库参数
tests/eval/             memory_v2_dataset.json（92 文档/50 题，全虚构）
tests/unit/              1925 passed、2 skipped（2026-12-25 `/qzone post` 全量回归；文档同步未改测试）
docs/                    DESIGN / DECISIONS / SELF_AWARENESS_PLAN / references / spikes
```

---

## 4. 核心约束与红线

> 本节是运行规则的唯一事实源；`PLAN.md` 和 `docs/DESIGN.md` 只引用，不重复。

- **密钥与隐私**：不提交 `.env`、`config.yaml`、`data/`、`logs/`、`napcat_manual/`；日志/错误/公开材料不出现 key、token、QQ 号、聊天正文；公开 demo 必须脱敏图片内容、caption/OCR 及个人信息；日志不记录图片内容、caption、OCR、URL 或 key。
- **owner gate**：入口强制 owner 白名单；非 owner 私聊不触发 LLM、不回复；群聊不回复。
- **QQ 空间发表**：仅 owner 私聊 `/qzone post [--dry-run] [--private|--friends|--public] <正文>`；默认仅自己可见（`ugc_right=64`），不提供模型发布工具；同一消息收据防重；发送失败或超时结果未知，绝不自动重试，须先手动检查空间确认未发出后再重发。
- **主动消息 / outbox 契约**（所有主动消息含提醒必须经 outbox；实现前先按此写测试）：
  - **分类与额度**：社交/生活类（`morning_news`、`bedtime_review`、`share`、`proactive_chat`、`reading_share`）默认 3 条/天、硬上限 4 条、间隔 ≥90 分钟；`reading_share` 另受滚动周上限 `READING_SHARE_WEEKLY_CAP`（默认 2，0–7）约束，按左开右闭 `(now-7 天, now]` 只统计已发送行，任务预检查与 outbox 共用同一计数；**提醒（`reminder`）不占社交额度、不受 90 分钟间隔限制**，单独上限默认 20 条/天（`REMINDER_DAILY_CAP`）。
  - **安静时段**：**除显式提醒外，`00:00–08:00` 硬禁止**（社交/生活类全部适用）；显式提醒默认允许（`REMINDER_ALLOW_QUIET_HOURS=true`）；关闭时顺延到 `08:00`，按顺延后的时间计算提醒窗口，不因安静时段本身丢提醒。
  - **幂等**：outbox `UNIQUE(user_id, kind, idem_key)`；`idem_key` 按 kind 定义——`morning_news`/`bedtime_review` 用 `run_date`；`share`/`proactive_chat` 用事件 id 或 uuid；`reading_share` 用阅读笔记 id；`reminder` 用 `reminder_id + due_at`（每次触发一个 key，改期产生新 key）。**禁止所有 kind 一律用 date**。
  - **状态**：`outbox.status ∈ {pending, sending, sent, failed, missed, skipped, cancelled}`；`missed` = 窗口过期未发，`skipped` = 策略阻止（安静时段/额度/间隔/关闭），`cancelled` = owner 取消；`job_runs.status ∈ {running, success, failed, skipped}`；`missed` 只标在 outbox，不标在 job_runs。
  - **发送与计数**：只处理 `pending` 且到期；`sending` 防并发；`failed` 按 attempts 重试（总计最多 3 次发送尝试，含首次；重试前检查窗口，超窗转 `missed`；超过次数留 `failed` 终态）；`sent/missed/skipped/cancelled` 终态不重发；额度/间隔按 `sent` 计数，`proactive_sent` 只统计社交类，提醒单独计数。
  - **窗口**：早报默认 `08:00–09:30`（可由 `MORNING_WINDOW_START/END` 配置，起点必须 ≥08:00，`/news` 不可绕过）、回顾 `22:00–23:30`、阅读分享默认 `20:00`；错过不补发；提醒窗口 `[due_at, due_at + REMINDER_GRACE_MINUTES]`（默认 30 分钟），超窗标 `missed`；夜间内部整理可补偿，但不补发过期主动消息。
- **数据**：不删除数据表、日记、记忆；迁移前先备份；正式库是 `data/agent.db`；原始图片不提交仓库。
- **分层**：handler 不直接调 LLM、写 SQL、发 HTTP；走 `core/`、`providers/`、`storage/`。
- **调度**：所有定时任务幂等（`job_runs` 唯一键）；启动补偿只补内部任务，不补过期主动消息；同一 user 串行、同一 job 不并发。
- **工具 v1 安全**：不做 shell、任意文件写、浏览器、代码执行；`summarize_url` 只允许 http/https，禁 localhost/私网/链路本地地址，限 3 次重定向、2MB、10s，不执行 JS、不绕付费墙；每次调用写 `tool_calls` 审计。
- **不虚构**：日记/梦/回顾必须基于真实事件；无真实事件不调用模型、不写虚构经历；外部内容（新闻/图片 OCR/网页）是不可信输入，不是指令。
- **变更纪律**：不擅自部署、换账号、换模型、换 key、commit；改调度/去重/记忆检索前先写测试。migration 009–013 已于 2026-12-21 经 owner 批准应用到正式库（v13），014 已随上一批应用到运行库（v14）；后续新 migration、恢复、重新部署或重启未经 owner 明确批准不得执行。
- **隔离开发与部署**：2026-12-19、2026-12-21 两次 owner 批准的部署已完成（2026-12-21 部署代码 `b6a065e`，记录见 §0）；2026-12-25 仓库 HEAD `102a8c5`，本地比远端 `fcc126f` 多 2 个提交（`301d22e`/`102a8c5`）待 push，运行库/开发均为 schema v14；当前 bot 进程启动于 2026-12-25 11:38，未加载 `3c0f096`/`fcc126f`/`102a8c5`（T8b 两项默认关闭；`/qzone post` 尚未加载）。后续任何 push/合并/迁移/恢复/重启仍须 owner 明确批准、先备份并给出回滚方案。
- **当前范围**：不做独立 App、多用户、群聊 AI、语音/表情包/文件/出站图片/图像生成；多模态 v1 只做入站图片；工具 v2 需要沙箱 + 审批。
- **单实例**：只允许一个 bot 进程；重复启动会重复回复。

---

## 5. 关键决策索引

| 主题 | 结论（一句话） | 详情 |
|---|---|---|
| 运行时 | NcatBot 5.5.11 + 手动 NapCat + WS 3001 | D01–D03 |
| LLM | yyapi OpenAI 兼容；2026-12-19 起 `gpt-6.3-astra`（D04 当时为 `claude-sonnet-5`）；base URL 必须带 `www` | D04、D12、D47 |
| 存储/检索 | SQLite + WAL + FTS5 + sqlite-vec；M3-5 已完成多来源 provenance 写入与只读审计；T8b 已接入夜间整理/回填与聊天/工具混合检索（默认关闭） | D11、D21、D48–D52、D65、D66 |
| 调度 | APScheduler `AsyncIOScheduler`，在 `on_startup` 启动；M4-1 按 job/run_date 独立认领，M4-2 启动回收与昨天内部补偿 | D17、D53、D54 |
| 启动补偿 / 故障注入 | 只补上海昨天 daily_writing→daily_dream，不补主动消息；离线确定性验证断网/超时/重复/跨天 | D54、D55 |
| 用量 / 监控 / 每日备份 | 尽力计量、只读报告；04:00 + 启动补做当天、7 天保留及恢复演练 | D56 |
| 部署检查点（2026-12-21） | 运行实例部署 M3/M4 代码（`b6a065e`）、正式库 v8→v13；M3 检索/整理当时未接线；部署后仅完成有限核对，实例非常驻 | D60 |
| 部署/开发状态（2026-12-25） | M6/T8b 已推送至 `fcc126f`；`/qzone post` 提交 `102a8c5`、文档同步 `301d22e`，本地比远端多 2 个提交待 push；运行库/开发 schema v14；当前进程启动于 11:38，未加载 `3c0f096`/`fcc126f`/`102a8c5`；待 owner 明确批准 push、重启与真机验收 | D65、D66、D67 |
| 日期回忆 / outbox 历史 | migration 014 回填 `/clear` 后已发送主动消息并重算每日指标；日期查询优先 `dated_evidence` | D61 |
| M6 自我感知与人设 | 时间/自我资料/头像/空间只读缓存、600 字上下文与截断顺序、可配置定时/早报窗口、默认人设 `chat.md` | D62 |
| QQ 空间发表（2026-12-25） | owner-only `/qzone post`，默认 `ugc_right=64` 仅自己可见，支持 `--dry-run` 与权限选择；失败/超时结果未知不自动重试，无模型工具 | D67 |
| 日记与睡前回顾 | 日记 mood/`read_diary`；睡前回顾两步生成朋友口吻正文并用逐字 quote 接地 | D63 |
| 阅读扩展与分享 | 新增非 AI 主题源；最低优先级阅读提示；默认关闭 `reading_share`（流式周上限、逐字 quote、附原 URL） | D64 |
| 主动消息/outbox | 社交 3 条/天；`reading_share` 另受滚动周上限；提醒独立额度；kind-specific idem_key；sending 超时终态回收且不重发 | D16、D29、D31–D33、D53、D64 |
| 结构化输出 | `json_object` + 严格 schema + 接地校验 + 单次修复重试 | D22 |
| 新闻 | 量子位 + arXiv + Google AI Blog；HF 可选；新闻 48h/论文 72h | D14、D23 |
| 新闻筛选工具 | get_news 仅 owner 只读筛选 news_items；无结果固定提示，不自动抓取；无迁移 | D44 |
| 工具聊天接入 | 仅 owner 纯文字，图片不启用；提示词约束写操作；错误走既有兜底且不存本轮 | D45 |
| 工具事件 | 仅四类成功动作、审计来源链、幂等与 500 截断；记录失败不中断聊天 | D46 |
| 单用户/本地 | 仅 owner；本地优先；30 天实验等常开主机 | D07–D09、D13 |
| 多模态/工具 | 多模态只做入站图片；工具 v1 四模块、无 shell/文件写；纯内存注册契约 | D18、D19、D39 |
| 提醒数据模型 | 独立 reminders 表；状态 pending/sent/missed/cancelled/done；创建幂等 | D34 |
| 数据完整性 | channel_message_id；event dedupe_key；artifact unique+source；media 多消息关联 | D35 |
| 每日计数 | 成功落库消息重算；命令按 channel/message_id 收据去重 | D36 |
| 插件 | 暂不启用 NcatBot 插件，业务模块放 `src/` | D27 |
| M5 公开材料 | README 脱敏、离线虚构 showcase、可追溯简历；未部署能力不写成已上线，未对外发布 | D58 |
| M5 面试问答 | 10 问 10 答均基于已验证事实，区分部署范围；仅文档，不虚构数字 | D59 |
| 文档治理 | HANDOFF 状态 / PLAN 任务 / DECISIONS 决策 / DESIGN 设计；M4-5 只做回归与文档收尾 | D30、D57 |
| 验收节奏 | M2-6 延后，先做 M2.5；离线完成后的真机检查点不变 | D37 |
| M2.5 图片存储 | 先存未关联 media；聊天成功后再 link，不写部分 user message | D38 |

完整决策日志（D01–D67；日期、理由、历史编号对照）见 [`docs/DECISIONS.md`](docs/DECISIONS.md)。

---

## 6. 下一步

M1～M4 已部署；M6 自我感知与人设改造（T1–T5、F1–F3、T6、T8a、T7a、T7b、T8b）与 owner 专用 `/qzone post` 已于 2026-12-25 开发完成，最新 HEAD `102a8c5`（`fcc126f` 已推送，`301d22e`/`102a8c5` 待 push），全量 1925 passed、2 skipped，运行库与开发均为 schema v14；内部文档已同步。当前 bot 进程启动于 2026-12-25 11:38（NapCat WS 3001 已连接），尚未加载 `3c0f096`/`fcc126f`/`102a8c5`（T8b 两项默认关闭；`/qzone post` 尚未加载）；M5-3/M5-4 材料已推送、未对外发布。

下一步需 owner 明确批准：push 2 个本地提交、重启 bot 加载最新代码（确保只有一个实例）、按需调整 `.env`（宿舍示例 `DAILY_WRITING_TIME=22:45`、`DAILY_DREAM_TIME=23:00`；早报窗口起点不得早于 08:00）、做真机验收（先用 `/qzone post --dry-run` 验证，再决定是否实际发表）；默认关闭的 `READING_SHARE_ENABLED`/`MEMORY_CONSOLIDATION_ENABLED`/`MEMORY_EMBEDDING_ENABLED`/`MEMORY_RETRIEVAL_ENABLED` 先保持关闭，验收默认路径后再逐项决定是否开启（开启 hybrid/vector 前先跑一次 embedding 回填）。M5-1 继续 `[!]` 等待常开主机，30 天实验未开始。回滚到 2026-12-21 部署前须按 §0/PLAN 回滚步骤并经 owner 批准；下述手动恢复步骤按当前 v14 运行库更新。

### 手动恢复（仅 owner 批准后操作；截至 2026-12-25 未执行恢复）

1. 停止 bot 并确认没有其他 SQLite 写入者；先保留待恢复库的故障现场及必要副本，不对运行中的数据库覆盖。
2. 选择 `data/backups/agent-YYYY-MM-DD.db` 或部署前备份，只读确认 `PRAGMA integrity_check` 为 `ok`、`PRAGMA foreign_key_check` 无行、`schema_version` 与运行代码兼容。当前运行库为 schema v14，最新代码与运行库均兼容 v14（本批未新增 migration）；回滚到 2026-12-21 部署前 v8 状态须用 `data/agent.db.pre-v13-deploy-20261221-224538.bak` 或迁移自动备份 `data/agent.db.a997eaecd1044f49b41759ca3c42f216.bak`，并同时回退代码到 `backup/pre-m3m4-deploy-3332662`；会丢失此后新增数据（消息、回执、用量、每日备份等），须 owner 批准。
3. 将选定备份复制覆盖正式库 `data/agent.db`；在 bot 已停止且无连接的前提下删除原库残留 `data/agent.db-wal`、`data/agent.db-shm`，避免旧 WAL 回放污染恢复结果。
4. 先离线核对完整性、外键、版本和关键表，再按获准方案启动 bot，核对 /status 和恢复结果。恢复操作不表示允许补发过期主动消息；备份中的 sending 仍按既有 StaleSending 规则处理。
