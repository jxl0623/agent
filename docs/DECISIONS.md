# 赛博助手 · DECISIONS

> 决策的唯一事实源：记录**定了什么、为什么**。现状见 [`../HANDOFF.md`](../HANDOFF.md)，任务见 [`../PLAN.md`](../PLAN.md)，设计细节见 [`DESIGN.md`](DESIGN.md)。
>
> 编号 `D01–D67` 供 HANDOFF §5 索引；新增决策追加编号，不重排历史。

| # | 日期 | 决策 | 理由 |
|---|---|---|---|
| D01 | 2026-11-18 | 使用 NcatBot 5.5.11 | 适配器/事件/插件完善；固定版本避免漂移 |
| D02 | 2026-11-18 | 使用手动版 NapCat | 自动安装失败；手动版可控、易排障 |
| D03 | 2026-11-19 | 用 Windows Terminal 扫码 | 普通 cmd 下二维码变形 |
| D04 | 2026-11-19 | LLM 走 yyapi + `claude-sonnet-5` | key 可用；OpenAI 兼容；base URL 必须带 `www` |
| D05 | 2026-11-19 | 回复用 `send_private_plain_text` | 避免 `event.reply()` 自带的引用回复 |
| D06 | 2026-11-19 | `bot_uin` 启动自动同步 | 换号不用改配置 |
| D07 | 2026-11-21 | 只做 QQ，不做独立 App | 降低范围；先验证核心关系 |
| D08 | 2026-11-21 | 本地优先，暂不开 VPS | 先跑通核心；30 天实验等常开主机（方案 B） |
| D09 | 2026-11-21 | 单用户 + owner 白名单 | 隐私与关系边界；非 owner 不触发 LLM |
| D10 | 2026-11-21 | 数字生命（方案 A） | 可追溯；不虚构人类身体经历 |
| D11 | 2026-11-21 | SQLite + FTS 先行 | 简单、可测；v2 再加 embeddings |
| D12 | 2026-11-21 | 直接调 yyapi；Claude Code 仅作开发工具 | 兼容/成本/可控；不让开发工具进入运行时 |
| D13 | 2026-11-21 | 30 天实验作为北极星 | 留存 + 深度双目标；避免纯 demo |
| D14 | 2026-11-21 | 早报 3–4 条带链接；X 作为增强源 | 用户要求；X 访问不稳定，不阻塞主流程 |
| D15 | 2026-11-21 | 日记/梦默认私密、按需查看 | 用户要求；保护隐私 |
| D16 | 2026-11-21 | 社交/生活类主动消息每天 3–4 条，安静时段 00:00–08:00 | 防打扰/风控；提醒例外与独立额度见 D29/D31 |
| D17 | 2026-11-21 | 调度用 APScheduler `AsyncIOScheduler`，在 `on_startup` 启动 | M0-1 离线 + 真机验证通过；内置 `time_task` 仅 fallback |
| D18 | 2026-11-21 | 多模态 v1 只做入站图片；语音/表情包/出站图片延后 | 控制范围；先满足“分享图片” |
| D19 | 2026-11-22 | 工具调用 v1 只做安全工具；收敛为四模块 | 备忘/提醒、检索、链接总结、新闻筛选；shell/文件写/浏览器/代码执行放 v2 |
| D20 | 2026-11-22 | 参考项目只借设计，不抄代码 | GPL/AGPL 代码不复制；避免 references 与设计脱节 |
| D21 | 2026-11-21 | SQLite FTS5 `trigram`；<3 字查询用 LIKE 兜底 | M0-2 实测：unicode61 不支持中文子串；trigram ≥3 字可用 |
| D22 | 2026-11-21 | 结构化输出：`json_object` + 严格 schema + 接地校验 + 单次修复重试 | M0-3：news 10/10、memory 3/3；歧义候选格式会降低通过率 |
| D23 | 2026-11-21 | 新闻主源：量子位 + arXiv + Google AI Blog；HF 可选；新闻 48h/论文 72h | M0-4：4 源抓取/去重/隔离通过；HF 镜像偏旧 |
| D24 | 2026-11-21 | M0-5 方案定稿：目录/接口/schema v1/流程 | M0-1..4 已验证；M1 可直接开工 |
| D25 | 2026-11-22 | owner 白名单提前在现有入口实现；`OWNER_QQ` 必填 | 先消除 P0 风险；缺失时启动失败 |
| D26 | 2026-11-22 | 配置分工：`.env` 管应用/密钥，`config.yaml` 只归属 NcatBot | 消除配置分散和重复解析 YAML |
| D27 | 2026-11-23 | 暂不启用 NcatBot 插件系统（`load_plugin`/`hot_reload` 关闭） | 业务模块按计划放 `src/`；避免插件生命周期与调度纠缠 |
| D28 | 2026-11-23 | 对话接入 SQLite 持久记忆；`/clear` 只设召回边界、不删历史 | 跨重启保留上下文；用户可随时“重新开始”但不丢数据 |
| D29 | 2026-11-24 | 安静时段规则澄清：社交/生活类主动消息硬禁止；**显式提醒是唯一例外**（默认允许，可配置关闭；关闭时顺延到 08:00） | 解决原文“硬禁止”与“提醒例外”的冲突；测试必须区分社交与提醒 |
| D30 | 2026-11-24 | 文档治理：HANDOFF 只写现状/运行/红线/索引；PLAN 只写任务/顺序/验收；DECISIONS 写决策；DESIGN 写设计 | 单一事实源；禁止同一状态在多个文档重复定义 |
| D31 | 2026-11-24 | 主动消息分两类：社交/生活类默认 3 条/天、硬上限 4、间隔 ≥90 分钟；提醒不占社交额度、不受 90 分钟间隔限制，单独上限默认 20 条/天 | 旧文档未定义提醒是否占额度，会导致超额或漏发 |
| D32 | 2026-11-24 | outbox 幂等键按 kind 定义：morning_news/bedtime_review=run_date；share/proactive_chat=事件 id/uuid；reminder=reminder_id+due_at；禁止一律用 date | 旧文档 (user_id,kind,date) 会让同日多个提醒冲突；reminder_id+due_at 同时支持重复提醒和改期 |
| D33 | 2026-11-24 | outbox 状态机：pending/sending/sent/failed/missed/skipped/cancelled；missed=窗口过期，skipped=策略阻止；job_runs 独立用 running/success/failed/skipped；额度按 sent 计数 | 旧文档未定义 status 枚举和 missed 归属，测试无法断言 |
| D34 | 2026-11-24 | 提醒用独立 `reminders` 表，不复用 `memos`；`status ∈ {pending,sent,missed,cancelled,done}`；创建幂等 `UNIQUE(user_id, idem_key)`；memos 只做备忘，不驱动发送 | 旧 schema 只有 memos，reminder_create 无落点；到点发送/幂等/完成状态不清晰 |
| D35 | 2026-11-24 | 数据完整性硬化：messages 加 `channel_message_id` + 部分唯一索引；daily_events 加 `ts/dedupe_key` + 唯一键；diaries/dreams/daily_summaries 加 `UNIQUE(user_id,date)` + `source_event_ids`；media 改 `UNIQUE(user_id,hash)` + `message_media`；knowledge_notes 加 source；messages 已由 002 实现，其余 003+ 实现，不改 001 | NapCat 重投递、手动重跑、多用户同图、来源可追溯；v1 这些约束/字段缺失，重投递/重跑会重复 |
| D36 | 2026-11-25 | `daily_metrics` 消息数按成功落库的 user/assistant 消息重算；命令按 `(channel, channel_message_id)` 收据幂等记录 | 失败对话不计消息；重试/重投递不重复计数；`/clear` 边界、命令收据和计数保持同事务 |
| D37 | 2026-11-28 | M2-6 真机验收延后，先继续 M2.5；验收不取消，M2.5+M2.6 离线完成后设真机检查点 | owner 无法保证连续两天在线；先推进开发，但不能把离线测试、单日观察或手动 `/news` 当验收完成 |
| D38 | 2026-11-29 | M2.5 图片先存未关联 `media`，聊天成功后再关联；M2.5-3 不写部分 user message | 图片入库不依赖对话回复成功；由 M2.5-5 在 `add_turn` 成功后链接，避免部分消息和媒体关联 |
| D39 | 2026-12-03 | 工具注册表采用纯内存 `ToolSpec` + Pydantic schema；owner/启停过滤在 registry 层；注册表不持久化；业务工具一工具一文件 | 明确工具发现、模型 schema 暴露与调用权限的单一契约；避免数据库生命周期耦合，并让每个业务工具独立校验和测试 |
| D40 | 2026-12-04 | 工具循环最多 5 次 provider 调用；每个请求先审计；无效/越权/停用不执行；末轮仍请求工具时返回固定兜底；异常正文不入审计；本轮不接 bot | 为工具调用设定可验证的循环上限和审计先行顺序，防止无效授权动作与敏感正文落库；聊天接入留待后续整体验证 |
| D41 | 2026-12-13 | 提醒入队由 `ReminderService` 负责；outbox 终态在同一事务同步 reminder；`skipped` 视为 `missed`；`sending/sent` 不允许静默取消 | 将提醒创建、发送和状态终结集中在编排层与 outbox 事务边界内，避免重复入队或状态漂移；保留发送中的提醒，防止取消结果与实际发送不一致 |
| D42 | 2026-12-13 | M2.6-5 只检索 `messages` 与 `knowledge_notes`；`search_memory` 尊重 `/clear`；`memory_items`/embedding 留到 M3 | 保持工具检索与现有对话记忆边界一致，避免清空前对话通过工具重新暴露；在单独评估前不扩展记忆类型或引入向量检索 |
| D43 | 2026-12-17 | `summarize_url` 使用逐跳重解析且固定已校验 DNS 地址的 WebFetcher；限制为 http/https、3 次重定向、2MB、10 秒和文本类 MIME；网页内容作为不可信数据交给结构化摘要 | 防止 DNS rebinding、重定向绕过、私网 SSRF、无限下载及提示注入；抓取层与摘要层分离，便于离线测试且不把网页正文写入错误或日志 |
| D44 | 2026-12-17 | `get_news` 只读筛选 `news_items`；无结果只返回固定提示，不在工具内联网抓取；owner-only；无新迁移 | 将筛选与既有新闻抓取流程分离，使正常与 dry-run 均无写入或联网副作用；复用已收录字段并限制访问权限，保持工具边界可离线验证 |
| D45 | 2026-12-17 | 聊天接入仅对 owner 纯文字私聊启用六工具，图片不启用；写操作不二次确认，靠提示词要求用户意图与时间明确、不明确先问；工具/provider/审计错误走既有 LLM 兜底，不保存该轮消息 | 保持 owner、命令和图片路径边界，避免中间工具结果污染持久上下文；工具失败与聊天失败保持同一可观察错误语义，最终消息只保存完整一对 |
| D46 | 2026-12-17 | 仅 memo_create、reminder_create、summarize_url、get_news 四类成功非空动作记 daily_events；source_type=tool_call、source_id=审计 id、按 audit_id 去重；失败/安全拦截/搜索/空结果/dry-run 不记；记录失败只记异常类型且不中断聊天 | 为当日回顾提供可追溯的真实工具动作，避免搜索噪声或失败提示被当作经历；事件是审计成功后的尽力补充，不让派生记录失败破坏主流程 |
| D47 | 2026-12-19 | 部署检查点完成：运行目录 `D:\agent` 的 `docs/reference-mapping` 快进到 `beb3380`（保留 `backup/pre-m2.7-deploy-130aed9`）；正式库 v3→v8（备份 `agent.db.pre-v8-deploy-20261218-231844.bak` / 自动 `.54cee…bak`）；NapCat 改无头运行时（QQ 自动升级 9.9.37 破坏旧注入且上游停更）；模型换 `gpt-6.3-astra`（新 yyapi key 仅 GPT） | 备份、副本演练、完整性/外键/行数核对后完成部署与真机验收；记录无头 NapCat 的 PC QQ 互斥和 GPT 模型选择，避免后续重复排查 |
| D48 | 2026-12-19 | M3-1 使用本地 transformers + torch CPU 的 `BAAI/bge-small-zh-v1.5`（512 维，固定 revision `7999e1d3359715c523056ef9478215996d62a620`，`local_files_only=True`）与 sqlite-vec 0.1.9；migration 009 采用普通元数据表 + vec0 向量表，通用 `source_type` 为 message/knowledge/memory，并提供显式回填脚本；本阶段只用于开发/临时库，不部署正式库 | 固定模型与哈希确保离线可复现；元数据和向量分离便于幂等、过滤与来源追踪；统一来源类型支持后续混合检索，同时避免 M3-1 提前改变聊天和现有检索路径 |
| D49 | 2026-12-19 | M3-2 核心层固定为 `memory_items`，归档层为 `messages`/`knowledge_notes`；提供 fts/vector/hybrid 三模式，默认 hybrid 权重为 0.35/0.45/0.10/0.10，recency 使用 30 天半衰期，core bonus 为 0.05；检索只读且在 M3-3 评测前不接工具/聊天，不新增 migration | 将常驻记忆与历史证据分层，同时保留可切换基线和逐项可解释分数；先离线评测再接入，避免未经数据验证改变现有聊天召回行为 |
| D50 | 2026-12-19 | M3-3 使用 50 题全虚构受控数据集、固定参考时间和临时 schema v9 SQLite，以真实本地 BGE 对 fts/vector/hybrid 做三模式消融；报告不保存语料、query、答案、用户标识，不设准确率硬门槛，不修改 M3-2 权重且不接工具/聊天 | 固定数据与时间使结果可复现，跨用户与 `/clear` 陷阱验证安全边界；先如实记录证据召回数据，再由后续阶段决定是否调整或接入，避免为分数改算法或污染生产路径 |

| D51 | 2026-12-19 | M3-4 通过 migration 010 为 memory_items 增加 scope/topic/status 与替代、概要、淡出时间；同话题新记忆覆盖旧 active 但保留 superseded 行，正文变更同步失效 embedding；仅 experience 自动执行 7 天概要、60 天淡出，其余 kind 长期保留；LLM 抽取/概要使用严格 schema、来源 ID/逐字引文接地和单次修复，夜间 job 以单事务 ledger 幂等但本阶段不注册调度器/bot | 保留旧版本与来源链便于审计和后续 provenance，scope 避免项目记忆污染默认画像；分离 LLM 生成与数据库事务避免长事务，严格接地降低外部材料或提示注入被误写为亲身经历的风险；先离线验证保留策略再接入运行路径 |
| D52 | 2026-12-20 | M3-5 通过 migration 011 新增 `memory_sources`，为每条记忆保存一个或多个来源 daily_event 与逐字引文；MemoryManager 在写入前校验事件归属/引文并让 unchanged 追加新来源且保留首次引文；夜间整理落库抽取 quote；新增只读 provenance resolve/audit，兼容旧 memory_items link 并沿 daily_event/knowledge 解析到原始来源；本阶段不接聊天/工具/调度器、不部署 | 旧记忆没有可信引文时不回填，避免编造来源；多来源表保留跨天重复证据和 superseded 历史，严格用户归属与缺失状态避免跨用户泄漏；只读聚合审计不暴露正文或引文，可在接入前离线验证完整性 |

| D53 | 2026-12-20 | M4-1 删除调度器对全表 `job_runs.status=running` 的检查，只保留 `(job,run_date)` 原子认领与同进程 `_owner_lock`；migration 012 为 outbox 增加 `sending_since`，非 dry-run flush 将无有效时间戳或满 5 分钟的 sending 回收为终态 `failed/attempts=3/StaleSending`，提醒同步 missed，结果未知不重发；本阶段不做启动补偿、自动调度重试、故障注入、监控或部署 | 全局 running 锁会让一个任务或崩溃遗留行阻塞所有其他任务；按唯一键认领保留同任务幂等并允许不同实例执行不同任务。发送中断无法确定远端结果，选择超时终态而非重发可避免重复消息，同时解除同用户队列阻塞；完整崩溃恢复留给 M4-2 |

| D54 | 2026-12-20 | M4-2 在 bot 启动阶段先把所有遗留 `job_runs.running` 回收为 `failed/StaleRunning`，再仅按上海昨天一天依次经 `run_job` 补偿 `daily_writing`、`daily_dream`；单任务失败仅记录异常类型并继续，不补早报、睡前回顾、提醒、阅读、记忆整理或任何主动消息；不新增 migration，schema 保持 v12，不部署 | 硬退出后的 running 必须先转为可重试状态，才能恢复同一任务；只补昨天的内部产物可覆盖最常见的跨午夜关机场景，同时避免回放过期主动消息或无限追补历史。复用现有 job_runs 幂等与业务 job 的来源校验，减少新状态和重复发送风险 |

| D55 | 2026-12-20 | M4-3 以新增离线确定性测试覆盖断网、超时、重复、跨天：临时 SQLite、假发送器/假 LLM、注入时钟和事件模拟；断言不重复发送、补偿日期/产物/回执正确、重试上限和错误脱敏。默认只加测试，只有明确违反既有契约时才做最小修复；不改接口、状态枚举或 migration，schema 保持 v12，不部署 | 将可靠性验收从单点正常路径扩展到组合故障，同时避免真实等待、外网和不确定时间造成脆弱测试。以现有 HANDOFF §4、M4-1/M4-2 为裁判可防止测试反向改变设计；最小修复原则限制范围并保留后续 M4-4 的监控/备份边界 |

| D56 | 2026-12-20 | M4-4 用 migration 013 新增 llm_usage，记录四类 LLM 响应的 token/次数/耗时（JSON/vision 修复分别计量），独立连接/线程尽力写入且失败不影响主流程；UsageService、/status 和 usage_report 只读，无正文/金额单价。每日 04:00 上海备份并独立启动补做当天，经 job_runs 幂等，不进入 M4-2 outcomes；VACUUM INTO 临时文件，完整性/外键/schema 校验后原子替换，同日合法备份不重写，仅清理自身命名且超出最近 7 天的文件；临时库恢复演练和需 owner 批准的停机手动恢复流程。开发 schema v13，已提交 `3b63178`（未推送），未部署 | 将用量可观测性与供应商计价解耦，避免金额假设；计量失败不得阻断聊天/工具/内部任务。备份校验和原子替换避免覆盖唯一可恢复副本，按文件日期清理只处理自身文件；独立当天补做避免扩大“只补昨天两个内部任务”的既有契约，恢复步骤明确 WAL 风险与 schema v8/v13 隔离边界 |

| D57 | 2026-12-21 | M4-5 只做全量回归与文档收尾，不改业务代码、测试、接口、状态、schema 或 migration，开发仍 v13；清理 PLAN/HANDOFF/README 中过时的当前阶段、迁移规则、基线数字与暂缓条目，历史说明保留，DESIGN 仅补收尾边界。回归 1226 passed、2 skipped，compileall / git diff --check 通过；已提交 `de1dbbc`（未推送），未部署 | 让交接文档与代码、测试、git 一致，避免旧状态误导下一位接手者；保留 M1～M4 历史记录可追溯，不扩大为业务变更或未经批准的部署 |

| D58 | 2026-12-21 | M5-3 公开 README 脱敏重写，新增完全离线、临时库/虚构数据/假发送器与任务的 showcase、3–5 分钟 DEMO 讲稿和 6 条中文简历材料；数字只引用可验证事实，区分 M2/v8 运行实例与未部署的 M3/M4/v13，不把 30 天实验写成已完成；不改业务代码、测试、接口、状态、schema 或 migration；已提交 `67590af`（未推送），未部署、未对外发布 | 让演示与简历具备可复现、可核对的证据，避免泄露内部路径/账号或将离线能力、合成召回、注入计量值包装成线上效果；材料准备与部署、公开发布分离，保持运行边界 |
| D59 | 2026-12-21 | M5-4 只新增 docs/INTERVIEW_QA.md（10 问 10 答）并同步状态/公开材料文档；答案基于项目已验证实现与证据，数字与 README/DEMO/RESUME 一致，区分已部署 M2/v8、未部署 M3/M4/v13 及未开始的 30 天实验，不虚构；不改代码、测试、接口、状态、schema 或 migration；已提交 `8993463`（未推送），未部署 | 形成可直接讲述且可追问核对的面试材料，避免把合成召回、离线验证和材料准备误写成线上效果；保持历史证据、部署审批和隐私边界 |

| D60 | 2026-12-21 | 第二次部署检查点：owner 批准后将运行实例 `docs/reference-mapping` 从 `3332662` 快进到 `b6a065e`（保留 `backup/pre-m3m4-deploy-3332662`）；正式库 v8→v13（部署前手动备份 `data/agent.db.pre-v13-deploy-20261221-224538.bak`、自动备份 `data/agent.db.a997eaecd1044f49b41759ca3c42f216.bak`，完整性/外键/原有行数核对通过）；部署后核对启动补偿回执（2026-12-20 无日事件，未生成产物）、1 次 `tool_chat` 计量（1869/15 tokens）、扩展 `/status` 与首份每日备份 `data/backups/agent-2026-12-21.db`（schema v13）；M3 检索/记忆整理未接线，实例非常开（2026-12-22 只读检查发现 12-21 23:13 断线后停止，夜间任务未运行）；文档同步不改变运行实例 | 按备份/回滚流程完成 M3/M4 部署并把实际运行状态与证据边界写回文档，避免继续按 M2/v8 旧状态判断或把一次部署核对写成长期在线保证；回滚点与部署前备份保留 |
| D61 | 2026-12-24 | 上一批增加 migration 014：将 `/clear` 之后已发送的 outbox 主动消息回填为 `channel='outbox'` 的 assistant 消息，按 outbox id 幂等，并重算受影响日期的 `daily_metrics`；日期/来源查询（照片、睡前回顾）优先走 `dated_evidence`，`search_memory` 支持日期回忆 | 让主动消息可进入后续对话上下文和日期回忆，同时不回填 `/clear` 之前的旧消息，避免清空边界被历史主动消息绕过；迁移已在当时应用，运行库 schema 升至 v14 |
| D62 | 2026-12-24 | M6 T1–T5/F1–F3：每轮注入北京时间与自我资料缓存（昵称、签名、头像视觉描述、空间只读、近况），整块默认 600 字、时间块永不截断，超限按说说→空间→近况→核心字段顺序删除；`SelfProfileService` 30 分钟节流+锁，头像仅允许 qlogo HTTPS；`/diary` 只读；人设默认加载 `src/prompts/chat.md`（`SYSTEM_PROMPT`/`SYSTEM_PROMPT_FILE` 可覆盖）；夜间写作/梦与早报窗口改由 `.env` 配置，默认 23:30/23:45 与 08:00–09:30，早报起点必须 ≥08:00；QQ 空间只读 | 让助手能回答时间和自身资料，又不把不可信资料当指令或放大 prompt；保留原默认节律与安全边界；空间写操作和模型自主发布不在本批范围 |
| D63 | 2026-12-24 | T6/T8a：日记新增 `mood`（1–12 字）、允许 AI 视角自然表达，但 `summary` 仍逐字引文、`diary_event_ids` 记录来源并校验；`/diary` 显示 mood，新增 owner-only 只读 `read_diary`（审计落 `tool_calls`）；睡前回顾改为两步：选事件后生成无工程标签的朋友口吻正文，并用逐字 quote 做来源校验 | 在保持来源可追溯和 D15 日记私密的前提下让文字更自然；机械校验只保证结构与引文，自由叙事幻觉仍需提示词约束与抽检，不夸大保证 |
| D64 | 2026-12-24 | T7a/T7b：阅读源扩展 `ScienceDaily`（科普与天文）、`LitHub`/`The Marginalian`（书评与文学），校验选中 topic 与源 topic 一致，早报仍只用原三源；聊天上下文最低优先级加入阅读提示（默认 wrapper 720 字、24 小时内、同一笔记/同日不重复、状态存 `agent_state`，失败不影响主流程）；新增默认关闭的 `reading_share` outbox kind（20:00、滚动周上限默认 2、仅最新 7 天内真实阅读笔记、idem_key=note id、message 必须含逐字 `source_quote`，最终文本附原 URL） | 丰富阅读内容但不挤掉时间块和核心资料；主动分享独立于上下文、默认关闭、受原有社交额度/90 分钟间隔/安静时段与周上限约束，失败不兜底不编造 |
| D65 | 2026-12-25 | T8b-1：夜间 `MemoryConsolidationJob` 与 embedding 回填接入调度，但 `MEMORY_CONSOLIDATION_ENABLED`/`MEMORY_EMBEDDING_ENABLED` 默认关闭，时间分别可配（默认 23:50/23:55）；回填委托既有 `EmbeddingService.backfill`，与检索共享惰性构造的 embedding 服务；两项任务不进入启动补偿 | 先把 M3 记忆整理与向量回填作为可选能力接入而不改变默认行为；共享服务避免重复加载模型，关闭时不加载模型/不访问库；最新两项提交（`3c0f096`/`fcc126f`）尚未被当前运行进程加载，待重启验收 |
| D66 | 2026-12-25 | T8b-2：`MEMORY_RETRIEVAL_ENABLED=false` 默认关闭、`MEMORY_RETRIEVAL_MODE` 默认 `hybrid`（可选 fts/vector/hybrid）；开启后 `search_memory`/`search_knowledge` 与聊天上下文使用 `HybridRetriever` 与常驻记忆，日期证据仍优先走旧路径；检索异常仅记 `[混合检索失败] error_type=...` 并回退旧检索，保留 owner 隔离、`/clear` 边界与只读，不改 M3 权重 | 让混合记忆可被验证和按需启用，同时默认保持既有行为；异常回退和日志脱敏避免向量模型或 embedding 缺失影响对话；权重未经新数据验证不调整 |
| D67 | 2026-12-25 | 新增 owner-only `/qzone post [--dry-run] [--private\|--friends\|--public] <正文>`：默认 `ugc_right=64`（仅自己可见），权限只允许 64/4/1；正文上限 2000 字，仅去首尾空白并保留换行与内部空格；选项只在正文前解析；复用命令收据防重；网关单次调用 `send_qzone_msg`、8 秒超时，失败或超时包装为脱敏错误且绝不自动重试，提示结果未知需手动检查空间；不提供模型发布工具，不新增 migration/依赖 | 提供 owner 明确授权的空间发表能力，同时用默认仅自己可见、dry-run 预览和显式权限选项控制误发风险；发送超时结果无法确定，自动重试可能重复发表，因此宁可让用户先检查再重发；正文以纯文本保留格式，命令收据保证重投递不重复发 |

> 主动消息/outbox 的完整规则见 [`../HANDOFF.md`](../HANDOFF.md) §4；D29、D31–D67 只记录决策与理由，不重复规则细节。
