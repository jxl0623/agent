# 参考项目与借鉴映射

| 项 | 值 |
|---|---|
| 版本 | v1.0 |
| 日期 | 2026-11-22 |
| 目的 | 记录 GitHub 上值得借鉴的项目，以及每个项目的哪个设计用在赛博助手的哪个模块 |
| 原则 | **借设计，不抄代码**；先看 license；不扩大 MVP 范围 |
| 星级 | 按 2026-11-22 GitHub API 数据 |
| 落地状态 | 已写入 `docs/DESIGN.md` 的设计说明 + `PLAN.md` 的任务验收 |

> 一句话：最值得先读的是 **MaiWeave（生活引擎）**、**dafeiyu-astrbot（QQ + 记忆 + 情绪 + 主动）**、**LangBot（工具调用/生产化）**；记忆与反思看 **Letta / Generative Agents / Mem0**；人格与陪伴看 **MaiBot / AIRI**。

> 维护规则：本表与 DESIGN/PLAN 不一致时，以 `docs/DESIGN.md` 为准；新增借鉴按「references → DESIGN → PLAN 任务验收」三处同步。
> 注意：这里写的是**设计落地**，不代表代码已实现；实现状态以 [`HANDOFF.md`](../HANDOFF.md) 状态表为准。

---

## 0. 总览

| 项目 | Stars | 栈 / License | 定位 | 优先级 |
|---|---:|---|---|---|
| [MaiWeave](https://github.com/ilworkcn/MaiWeave) | 313 | Python / GPL-3.0 | MaiBot 的「角色生活引擎」插件 | **P0 阅读** |
| [dafeiyu-astrbot](https://github.com/whyever77/dafeiyu-astrbot) | 919 | Python / MIT | AstrBot + NapCat 的 QQ 机器人，记忆/情绪/主动/生活 | **P0 阅读** |
| [LangBot](https://github.com/langbot-app/LangBot) | 19.1k | Python / Apache-2.0 | 生产级 agentic IM 平台，工具调用/RAG/监控 | **P0 阅读** |
| [MaiBot](https://github.com/Mai-with-u/MaiBot) | 7.1k | Python / GPL-3.0 | 数字生命「麦麦」，自然聊天/人格/插件 | P1 |
| [AstrBot](https://github.com/AstrBotDevs/AstrBot) | 47.3k | Python / AGPL-3.0 | 多平台 IM Agent 框架 | P1（看架构） |
| [Letta](https://github.com/letta-ai/letta) | 25.5k | Apache-2.0 | MemGPT 系有状态记忆 | P1（看记忆） |
| [Generative Agents](https://github.com/joonspk-research/generative_agents) | 22.4k | Python / Apache-2.0 | 记忆流 + 检索 + 反思 | P1（看记忆/反思） |
| [Mem0](https://github.com/mem0ai/mem0) | 69.3k | Python / Apache-2.0 | AI Agent 记忆层 | P1（看 consolidation） |
| [AIRI](https://github.com/moeru-ai/airi) | 51.6k | TypeScript / MIT | 赛博生命/伴侣，soul container | P2（看产品感） |
| [ProactiveAgent](https://github.com/thunlp/ProactiveAgent) | 697 | Python / Apache-2.0 | 主动任务预测研究 | P2（看触发） |
| [GenerativeAgentsCN](https://github.com/x-glacier/GenerativeAgentsCN) | 546 | Python / Apache-2.0 | Generative Agents 中文重构 | P2（中文参考） |
| [awesome-ai-companion](https://github.com/DasterProkio/awesome-ai-companion) | 1.2k | CC-BY-4.0 | 开源伴侣项目大全 | 发现更多 |

> Letta 主仓库 25.5k 星，但 README 说明当前活跃代码在 [letta-ai/letta-code](https://github.com/letta-ai/letta-code)（约 3.9k 星）；看概念以主仓库文档为准，看代码去 letta-code。

---

## 1. 按我们的模块映射

| 我们的模块 | 借鉴项目 | 具体借鉴 | 落到哪里 |
|---|---|---|---|
| **人格 / 关系** | MaiBot、dafeiyu、MaiWeave、AIRI | 「不像 GPT」的聊天风格；知道何时说/何时闭嘴；三层情感与共情；关系等级（熟悉/信任/亲近）；soul container 的产品感 | `core/persona.py`、prompts、README |
| **M1 记忆 v1** | dafeiyu、Mem0、Letta | 会话隔离；记忆的 add/update/delete；核心记忆 vs 归档记忆；来源可查 | `core/memory.py`、schema、`daily_events` |
| **M2 主动日程** | MaiWeave、dafeiyu、ProactiveAgent、MaiBot | 日程/作息；主动联系额度/间隔/未回应记录；安静时段；何时开口/闭嘴 | `core/scheduler.py`、`core/outbox.py`、prompts |
| **M2.5 多模态/生活** | MaiWeave、dafeiyu、AIRI | 精力/心情/活动因果链；读书/笔记/日记/梦；关系与主动关心；不生成虚构经历 | `jobs/nightly.py`、`agent_state`、`diaries`、`dreams` |
| **M2.6 工具/Agent** | LangBot、dafeiyu | tool registry/agent loop；工具权限/审计；主动协调；工具结果进入日事件 | `core/tools.py`、`src/tools/`、`tool_calls` |
| **M3 记忆 v2 / RAG** | Generative Agents、Letta、Mem0、dafeiyu | recency/importance/relevance 检索；记忆分层/压缩；consolidation/冲突；经历记忆保留策略 | `core/memory.py` v2、`tests/eval/` |
| **M4 可靠性** | LangBot、AstrBot | 限流、权限、监控、异常处理、事件总线、插件生命周期 | scheduler、monitoring、plugin 层 |
| **未来多通道** | AstrBot、LangBot | adapter 抽象、事件总线、插件系统、MCP | `channels/`、`providers/` |
| **简历/演示** | AIRI、MaiWeave、dafeiyu | companion 产品叙事；生活面板/状态 API；记忆观测台 | README、demo、面试 |

---

## 2. 逐个项目

### 2.1 MaiWeave（最接近「赛博生活」）

- **是什么**：MaiBot 的「角色生活引擎」插件。让角色有日程、作息、关系、主动关心、读书、天气/地点、日记/梦、经历与记忆。
- **借鉴**：
  1. **生活状态模型**：精力、心情、饥饿/疲劳随活动变化；活动有前因后果，不是每天现编。
  2. **日程与作息**：活动选择结合状态、天气、兴趣、最近经历；已排事项按日程走，空闲时再决定下一步。
  3. **关系等级**：熟悉/信任/亲近影响主动频率、愿意腾出的时间、分享的小事。
  4. **主动联系**：沿用 owner 配置的时段、间隔、每日次数；未回应有记录；在群里/私聊间接续。
  5. **日记/梦/空间**：日记和梦从真实经历长出来；可预览/发布；经历保留来源。
  6. **读书/笔记**：书架、进度、感想、疑问；下次继续读。
- **用到我们哪里**：M2.5 生活感、M2 主动规则、M3 经历记忆、人格/关系。
- **不要照搬**：GPL-3.0，别直接抄代码；它的天气/地点/图片/空间发布超出我们的 MVP；不要做完整生活模拟。
- **先读**：`docs/使用手册.md`、`docs/只读状态API.md`、`docs/配置指南.md`。

### 2.2 dafeiyu-astrbot（最接近当前 QQ 栈）

- **是什么**：AstrBot + NapCat + DeepSeek/百炼的 QQ 机器人，包含记忆、情绪、主动、生活节律、跨日项目、运维。
- **借鉴**：
  1. **记忆**：LivingMemory / 记忆星海、会话隔离、来源可查、记忆观测台。
  2. **经历记忆策略**：普通经历 7 天后概要、60 天后淡出；主人偏好和未完成任务保留；原始来源可按 ID 取回。
  3. **心境中枢**：三层情感动力学、回复前共情评估、牵挂账本、跨天软心门控。
  4. **主动联系协调**：生活分享和主动聊天共用额度/间隔/未回应记录；主人在聊天时先让出时间。
  5. **生活决策/节律**：按兴趣、未完成项目、近期尝试选择研究/写作/探索/休息，记录理由；**休息不调用模型、不发消息、不写虚构经历**。
  6. **自我表达门控**：攒着的话每条私聊最多给 1 条，同一念头间隔 6 小时；「提供给模型」不等于「已说出/已送达」。
  7. **跨日项目**：有限项目、阶段、回看、收获/局限/新问题；中断可恢复。
- **用到我们哪里**：M1/M3 记忆、M2 主动、M2.5 生活、人格/情绪、M4 运维。
- **不要照搬**：MIT 可参考代码，但系统很复杂；不要搬 B 站/手机/浏览器/TTS/群聊；不要引入 LivingMemory 整套依赖。
- **先读**：`plugin/astrbot_plugin_affective_core/`、`deploy/bili_activity/LIFE_DECISION_V01.md`、`CONTACT_V01.md`、`LIFE_RHYTHM_V01.md`、`MEMORY_POLICY_V01.md`、`SELF_EXPRESSION_V01.md`、`docs/踩坑合集.md`。

### 2.3 LangBot（工具调用/生产化）

- **是什么**：生产级 agentic IM 平台，支持多平台、工具调用、多模态、RAG、权限、限流、监控、插件/MCP。
- **借鉴**：
  1. **工具调用/Agent 循环**：工具注册、调用、结果回传、异常处理。
  2. **RAG/知识库**：文档入库、检索、引用。
  3. **生产化防护**：访问控制、限流、敏感词过滤、监控、异常处理。
  4. **多 Pipeline**：不同场景不同 bot 配置。
  5. **插件/MCP**：扩展点设计。
- **用到我们哪里**：M2.6 工具调用、M3 RAG、M4 可靠性、未来 MCP。
- **不要照搬**：Apache-2.0 但平台级；不要为了单用户 MVP 引入多平台/WebUI/企业功能。
- **先读**：官网 Features 文档、tool calling/RAG 相关章节。

### 2.4 MaiBot（人格/聊天风格）

- **是什么**：数字生命「麦麦」，强调自然聊天、知道何时说/何时闭嘴、人格理论、插件系统。
- **借鉴**：
  1. **反 GPT 风格**：短句、口语、不总用 markdown 分点。
  2. **说话/沉默策略**：读气氛，合适时开口，不合适时闭嘴。
  3. **人格理论**：持续积累用户信息、喜恶、行为风格。
  4. **插件系统**：事件/API 扩展。
- **用到我们哪里**：人格 prompt、M2 主动行为、插件架构。
- **不要照搬**：GPL-3.0；群聊/多人格/WebUI 超出 MVP。
- **先读**：`docs/README_CN.md`、插件 SDK 文档。

### 2.5 AstrBot（平台架构）

- **是什么**：多平台 IM Agent 框架，插件、事件总线、WebUI、LLM 集成。
- **借鉴**：adapter/事件总线/插件生命周期/配置与 WebUI 的分层。
- **用到我们哪里**：未来多通道、插件系统、M4 可靠性。
- **不要照搬**：AGPL-3.0，别抄代码；不要把 NcatBot 迁移过去；多平台不是当前目标。
- **先读**：插件/事件总线文档、架构说明。

### 2.6 Letta（记忆分层）

- **是什么**：MemGPT 系的有状态 Agent，核心是 memory blocks + archival memory + 自编辑/压缩。
- **借鉴**：
  1. **核心记忆 vs 归档记忆**：常驻的小块事实 vs 可检索的大量历史。
  2. **自编辑记忆**：Agent 可以更新自己的记忆块。
  3. **摘要/驱逐**：上下文快满时压缩旧内容。
- **用到我们哪里**：M3 记忆 v2、consolidation；M1 保持轻量即可。
- **不要照搬**：不要引入 Letta 平台/依赖；我们的 SQLite + FTS 足够；注意活跃代码在 `letta-code`。
- **先读**：Memory Blocks / Archival Memory 文档。

### 2.7 Generative Agents（记忆检索/反思）

- **是什么**：斯坦福「生成式智能体」，memory stream + retrieval + reflection + planning。
- **借鉴**：
  1. **检索评分**：recency + importance + relevance（我们 M3 可以直接用）。
  2. **反思**：从记忆流里提炼高层结论；对应我们的夜间总结/日记/梦。
  3. **计划**：日计划 → 细化 → 执行；对应我们的日程/生活线。
  4. **记忆流结构**：事件、时间、重要性、来源。
- **用到我们哪里**：M3 检索/反思、M2.5 日记/梦。
- **不要照搬**：不要抄小镇/GUI/25 个 Agent 的模拟；提示词很重，需按我们的场景重写。
- **中文参考**：`x-glacier/GenerativeAgentsCN`（Apache-2.0）。
- **先读**：`reverie/backend_server` 的 memory/reflect 模块、论文。

### 2.8 Mem0（记忆操作/consolidation）

- **是什么**：AI Agent 记忆层，提供 add/update/delete、用户/会话作用域、图记忆等。
- **借鉴**：
  1. **记忆操作**：新增、更新、删除、去重。
  2. **作用域**：user/session/agent 隔离。
  3. **冲突处理**：新旧记忆冲突时保留/合并/降权。
  4. **图记忆**（可选）：实体/关系，但先不做。
- **用到我们哪里**：M1/M3 记忆、用户画像、夜间 consolidation。
- **不要照搬**：不要引入 Mem0 依赖；我们的 schema 自己控；图记忆后置。
- **先读**：Memory operations / architecture 文档。

### 2.9 AIRI（赛博生命产品感）

- **是什么**：自托管的 AI 伴侣/「soul container」，强调 cyber living、Live2D/语音、角色感。
- **借鉴**：soul container 的叙事、角色/人格/记忆的产品化表达、伴侣 UX。
- **用到我们哪里**：人格、README/演示、未来 UI。
- **不要照搬**：TypeScript/Live2D/语音不是当前目标；不是 QQ 项目。
- **先读**：README、产品文档。

### 2.10 ProactiveAgent（主动触发/研究）

- **是什么**：让 Agent 预测自己该做什么的研究项目。
- **借鉴**：主动任务的触发条件、预测/排序思路。
- **用到我们哪里**：M2 主动日程、未来自主生活。
- **不要照搬**：研究代码，不是生产框架；不要让它替代我们的确定性调度。
- **先读**：README/论文。

---

## 3. License 提醒

| License | 项目 | 注意 |
|---|---|---|
| GPL-3.0 | MaiBot、MaiWeave | 复制代码可能要求整个项目 GPL；建议只借设计 |
| AGPL-3.0 | AstrBot | 网络使用也可能触发源码开放；不要抄代码 |
| MIT | dafeiyu-astrbot、AIRI | 宽松；保留版权/许可声明 |
| Apache-2.0 | LangBot、Letta、Generative Agents、Mem0、ProactiveAgent、GenerativeAgentsCN | 宽松；保留 NOTICE/许可 |
| CC-BY-4.0 | awesome-ai-companion | 列表内容，署名使用 |

**规则**：这个项目目前是个人/简历项目，最安全的做法是**重写实现**，在文档里注明「设计参考了 X」，不要直接复制 GPL/AGPL 代码。

---

## 4. 不要借的东西

- 多平台/群聊/多用户/WebUI/企业权限体系（AstrBot、LangBot 的平台层）。
- TTS/Live2D/语音/摄像头/手机自动化/B 站自动化（dafeiyu、AIRI 的扩展能力）。
- 完整生活模拟、天气/地点/空间发布（MaiWeave 的全量功能）。
- 多 Agent、Graph RAG、MCP 市场、自动浏览器、代码执行。
- 重型记忆依赖（Letta/Mem0 整套）和向量数据库集群。

---

## 5. 建议阅读顺序

1. **MaiWeave**：`使用手册` + `只读状态API` → 画一张我们自己的生活状态/日程/关系表。
2. **dafeiyu**：`affective_core` + `MEMORY_POLICY` + `CONTACT` + `LIFE_RHYTHM` → 写我们的情绪/主动/记忆保留规则。
3. **LangBot**：tool calling + RAG + access control → 对照 M2.6/M3/M4 设计。
4. **Generative Agents**：retrieval + reflection → 写 M3 的检索评分和夜间反思。
5. **Letta / Mem0**：memory blocks + memory operations → 写 M3 的 consolidation/冲突处理。
6. **MaiBot / AIRI**：聊天风格 + companion 叙事 → 写人格 prompt 和 README 故事。

---

## 6. 简历/面试怎么讲

- 诚实区分「参考」和「原创」：例如「参考 MaiWeave 的生活状态模型，用 SQLite 实现了一个更轻的版本；参考 Generative Agents 的检索评分，做了 50 问评测和消融」。
- 讲取舍：为什么不做多平台/群聊/Live2D；为什么先用 SQLite+FTS；为什么 MCP 先做客户端。
- 讲数据：记忆召回、工具成功率、主动消息响应率、30 天留存、成本/延迟。

> 本文档只记录借鉴映射，不替代 [`DESIGN.md`](DESIGN.md) 的设计决策。新增借鉴项时，补一行到第 1 节映射表，并同步 DESIGN/PLAN 的任务验收。
