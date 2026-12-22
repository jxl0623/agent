# 赛博助手 · Cyber Assistant

> 运行在 QQ 上的单 owner AI 伴侣：长期记忆、主动日程、夜间反思与数字生活。
> A local-first, single-owner AI companion with traceable memory and reliable scheduled work.

项目不只关注“回答一句话”，也关注对话跨重启是否连续、引用能否追溯、主动消息是否重复，以及模型用量与数据能否恢复。

**截至 2026-12-22：本地运行实例已于 2026-12-21 升级到 M4 代码与 schema v13；M3 的数据库与代码已部署，但记忆检索与记忆整理仍未接入聊天/工具/夜间调度。30 天留存实验尚未开始。** 公开材料仅完成脱敏准备，尚未对外发布，不表示允许发布整个仓库或运行数据。

## 设计原则

- **owner 隔离**：入口白名单、私聊限定、用户归属校验；非 owner 不触发模型或回复。
- **本地优先**：SQLite 保存消息、事件、记忆和任务回执；密钥、图片原件与运行数据不提交到版本库。对话/视觉仍使用外部模型 API，不等于全离线运行。
- **来源可追溯**：用事件、原始行和逐字引文连接记忆；未关联或来源缺失时如实报告，不编造引用。
- **幂等与可度量**：入站消息查重、job_runs 认领、outbox 状态机；用自动化测试、召回评测、用量计量和恢复演练验证。

## 核心能力

| 范围 | 已实现能力 |
|---|---|
| M1 持久对话 | SQLite + FTS5/短词 LIKE 召回、跨重启上下文、入站消息幂等、/clear 召回边界、owner /status |
| M2 主动日程与反思 | 新闻早报、睡前回顾、日记/日总结、梦、每日阅读；日记与梦基于事件来源，梦明确标注虚构重组；内部产物不主动发送 |
| M2 入站图片 | 图片下载/去重、caption/OCR、上下文融合、描述缓存与每日额度；仅入站，不生成或外发图片 |
| M2 工具调用 | 6 个 owner 工具：memo_create、reminder_create、search_memory、search_knowledge、summarize_url、get_news；参数校验、有限轮次与 tool_calls 审计 |
| M3 记忆 v2 | 本地 BGE + sqlite-vec、FTS/vector/hybrid 检索、记忆替代与生命周期、多来源逐字引文、只读 provenance 解析/audit |
| M4 可靠性与可观测性 | job_runs 幂等认领、outbox 最多 3 次发送尝试、300 秒 sending 回收、昨天内部任务启动补偿、四类故障注入、用量记录、只读监控和每日备份 |

链接摘要逐跳校验公网地址，限制重定向、体积和时间，不执行 JavaScript；工具 v1 不提供 shell、任意文件写或代码执行。get_news 只筛选本地已收录新闻，无结果不假装查询成功。

## 当前真实状态

| 层次 | 状态与证据边界 |
|---|---|
| 运行实例 | 本地实例已部署 M1–M4 代码（M3 见下，检索/整理未接线）；其中 M2 与 M4 能力已进入运行路径，正式库 schema v13。不等于所有路径均已真机验收 |
| 2026-12-19 真机验收 | 备忘、提醒送达、链接总结、图片本地路径、get_news 空结果后调用 summarize_url 等路径已验证 |
| 2026-12-21 部署后核对 | owner 私聊 1 次对话（走 tool_chat 计量路径）；用量表记录 1 次 tool_chat（提示 1869 / 补全 15 tokens）；扩展 /status 显示用量、队列、任务和备份行；启动时生成首份每日备份 `data/backups/agent-2026-12-21.db` 并通过完整性/外键/schema v13 校验；启动补偿对 2026-12-20 回执 success（当日无事件，未生成产物） |
| M3 | 代码与 migrations 009–011 已部署；检索与记忆来源能力未接入聊天/工具，夜间记忆整理未注册调度器/bot，`memory_items` 为空；无真机路径 |
| M4 | 已部署并接入本地运行实例（2026-12-21）：outbox sending 超时回收、启动补偿、用量记录/只读监控、每日 04:00 备份与启动补做当天；故障注入与 300 秒回收仍为离线验证，夜间定时触发和长期运行尚未真机验证。本地实例非常开（2026-12-22 检查发现 12-21 23:13 断线后停止，当夜任务未运行） |
| 数据库 | 运行库与开发 schema 均为 v13（migrations 001–013）；2026-12-21 从 v8 升级，升级前保留备份 |
| 尚未真机验证 | search_memory/search_knowledge、get_news 有近期新闻时的命中路径、图片 URL/代理场景、部署后夜间回顾/日记/梦/阅读/早报的定时触发、M4 300 秒回收/7 天保留/正式恢复；M3 接线路径 |
| M5 材料与实验 | README、离线 demo、中文简历材料已准备；30 天实验未开始，等待常开主机；未对外发布 |

## 已验证的结果

### 自动化与真机证据

- 全量离线测试：**1226 passed、2 skipped**；两个跳过项为 Windows symlink 权限测试，不是全部测试均已执行。
- **2026-12-05、2026-12-06 连续两天真实 QQ 自动早报成功**：每天 3 条中文带链接，无兜底、无手动触发；这只是两天证据，不是长期可用率或 30 天留存结果。
- 2026-12-19 的真机检查范围见上表；未验路径不计入已验证范围。
- M4 离线覆盖断网、超时、重复与跨天；每日备份保留最近 7 个日期，临时库恢复演练通过。2026-12-21 已部署到本地运行实例；部署后核对了启动补偿、1 次用量记录、扩展 /status 与首份备份，故障注入和长期运行尚未真机验证。

### 50 问证据召回评测

2026-12-19 使用本地 BGE，在 **92 条全虚构文档 / 50 道题**上得到以下结果：

| 模式 | accuracy@1 | recall@5 | MRR |
|---|---:|---:|---:|
| fts | 0.48 | 0.70 | 0.5850 |
| vector | **0.78** | **0.94** | **0.8483** |
| hybrid | 0.58 | 0.90 | 0.7167 |

**该合成集上 vector 最好**；hybrid 相对 fts 的 accuracy@1 提升 10 个百分点、recall@5 提升 20 个百分点。三模式跨用户泄漏和 /clear 边界违规均为 0，仅表示此数据集与测试范围的观察，不是无条件安全保证。

这是**证据召回**而非 LLM 最终回答准确率，也不代表真实用户留存。口径、重复运行结果和限制见[评测说明](tests/eval/README.md)。本次材料任务未重新加载模型或重跑该评测。

## 架构：真实入口与开发能力分开看

```text
QQ NT -> NapCat -> NcatBot -> bot_main.py（composition root）
                              |
                              +-> core/conversation.py
                              |    +-> core/memory.py -> SQLite / FTS5
                              |    +-> core/tool_loop.py -> tools/ -> providers/
                              |    +-> llm/client.py / providers/{llm,vision}.py
                              |
                              +-> core/scheduler.py -> jobs/ -> core/outbox.py
                              |    （早报/回顾、内部日记/梦/阅读）
                              |
                              +-> M4 接线：core/startup.py、usage.py、backup.py
                                   /status、jobs/backup.py（2026-12-21 已部署）

M3 独立接口（已部署，未接入聊天/工具/夜间调度）：
  core/memory_manager.py -> core/provenance.py（事件 -> 原始来源）
  core/embedding_service.py -> core/vector_store.py -> core/hybrid_retrieval.py
  core/memory_consolidation.py + jobs/memory_consolidation.py

providers/：模型、视觉、新闻、embedding 适配
storage/db.py + migrations/001–013：运行库与开发均为 schema v13
```

channels/qq.py 与 core/agent.py 仍是目标分层契约，不把它们画成当前已接管的入口。所有主动消息经 outbox；结果未知的 sending 满 300 秒后终态回收而非重发，**不宣称远端 exactly-once**。启动补偿只按上海昨天依次补 daily_writing、daily_dream，不补主动消息或任意历史日期。

## 快速开始（自有隔离实验环境）

> 先运行下方离线 demo，无需配置账号。启动机器人会访问运行配置并执行数据库迁移；以下启动步骤只用于你自己的独立实验目录。不要把开发入口指向现有运行库（当前 schema v13），迁移/部署前须由负责人批准、备份并准备回滚。不要启动第二个 bot 实例。

环境：Windows 11、Python 3.14+、QQ NT、手动版 NapCat；终端需要能显示登录二维码。

```bat
python -m pip install -r requirements.txt
copy .env.example .env
copy config.yaml.example config.yaml
```

根据示例文件配置自己的账号、模型与兼容 API 地址；以下均为占位符：

```dotenv
OWNER_QQ=your_qq
OPENAI_API_KEY=your_api_key
OPENAI_BASE_URL=https://your-provider.example/v1
OPENAI_MODEL=your_model
```

填好自己的配置并确认目录、数据库与已有实例隔离后：

```bat
start_napcat.bat
start_bot.bat
```

先确认 NapCat 连接，再由 owner 私聊验证；关闭时先停 bot，再停 NapCat。不要把 .env、config.yaml 或截图中的账号发布出去。

## 离线 demo（3–5 分钟讲解）

```bat
python scripts/demo_tools.py
python scripts/demo_showcase.py
```

两条命令均使用临时 SQLite、虚构数据和假模型/发送器或内部任务，不访问项目 data/、不联网、不调用真实 QQ/LLM、不加载 BGE。脚本本身几秒内完成，不人为等待 300 秒；3–5 分钟是讲解与观察的时间。

- demo_tools：工具调用、审计、私网拦截、超时和循环上限。
- demo_showcase：多来源记忆/audit、outbox 失败重试与超时解阻、昨天内部任务补偿、用量统计与备份恢复。

逐步讲稿与预期输出见[演示说明](docs/DEMO.md)。演示输出中的计量值是注入值，不是生产成本或延迟实测。

## 测试、评测与用量报告

```bat
python -m pytest -q
python -m compileall -q src scripts tests
git diff --check
```

当前离线基线为 1226 passed、2 skipped。2026-12-22 文档同步未改代码、测试、接口或 migration。

可选：在事先准备好本地模型的环境运行全虚构 50 问评测（不属于上述 demo，不要现场下载模型）：

```bat
python -m scripts.eval_memory_v2 --seed --model-path data/models/bge-small-zh-v1.5
```

该命令会加载本地模型，默认将脱敏报告写入 data/eval/results/；不是 demo 的“零项目数据目录写入”流程。没有模型时展示已有指标，不现场运行。[评测说明](tests/eval/README.md)列出完整口径。

只读用量报告要求显式传入已迁移到 v13 的库，不自动迁移：

```text
python scripts/usage_report.py --db <临时库文件> --days 7 --end-date 2026-12-21
```

记录 token、调用次数与耗时，不内置金额单价。每日上海 04:00 备份并独立启动补做当天，保留最近 7 个日期；恢复必须停机、校验版本与外键/完整性并经负责人批准后执行；跨 schema 版本的备份不得直接覆盖运行库。

## 目录

```text
bot_main.py                       组合根与事件入口
src/core/
  conversation.py / memory.py     对话、持久上下文与关键词召回
  memory_manager.py / provenance.py
  embedding_service.py / vector_store.py / hybrid_retrieval.py
  memory_consolidation.py         记忆整理（未接夜间调度）
  outbox.py / scheduler.py / startup.py
  usage.py / status.py / backup.py
src/providers/                    LLM、视觉、新闻、embedding
src/tools/                        6 个 owner 工具与注册契约
src/jobs/                         早报、回顾、日记、梦、阅读、记忆整理、备份
src/storage/migrations/001–013     数据库迁移（运行库与开发均为 v13）
scripts/demo_tools.py             工具离线演示
scripts/demo_showcase.py          记忆/可靠性/用量/恢复离线演示
scripts/usage_report.py           只读计量报告
scripts/eval_memory_v2.py         全虚构 50 问评测
tests/unit/                       自动化测试
tests/eval/                       评测数据与指标口径
docs/DEMO.md                      3–5 分钟讲稿
docs/RESUME.md                    可追溯的中文简历材料
docs/INTERVIEW_QA.md              10 问 10 答与诚实边界
```

## 文档

- [现场演示](docs/DEMO.md) / [中文简历材料](docs/RESUME.md)
- [面试问答准备](docs/INTERVIEW_QA.md)
- [设计与接口](docs/DESIGN.md) / [决策记录](docs/DECISIONS.md)
- [参考资料](docs/references.md) / [评测口径](tests/eval/README.md)

## 安全、合规与下一步

- 仅单 owner 私聊；不面向多用户或群聊开放。模型输出和外部网页均视为不可信输入。
- 密钥与配置分离；不提交 .env、config.yaml、data/、logs/、媒体原件或 NapCat 运行目录。公开截图、录屏和报告均须再次脱敏。
- NapCat 属于非官方接入方式，需自行了解平台条款及账号风控风险；不要以主账号或公开账号试验，不承诺平台长期兼容性。
- 本地优先不表示内容不会发给外部模型；正式使用前应确认供应商的数据处理策略。
- 公开 README 不等于整个仓库已经可以公开：内部交接记录、历史提交和运行材料仍须由负责人单独审查，本次未推送或对外发布。
- M3 检索/整理尚未接线；图片 URL、部分检索/新闻命中路径及部署后夜间定时任务仍待真机验证；本地实例尚未常开，部署后夜间任务尚无成功记录，30 天实验尚未开始。
- 30 天常开实验等待主机；M5-3～M5-4 材料准备已完成（未对外发布），后续由 owner 决定，不自动开始。
