# 赛博助手（Cyber Assistant）

> 一个运行在 QQ 上的主动式 AI 伴侣：长期记忆、主动日程、夜间反思与数字生活。

**当前状态：本地开发中。** 已实现 QQ 私聊 AI 对话与内存上下文；持久记忆、早间新闻、睡前回顾/日记正在按路线图实现。这里不把计划写成已完成。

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

| 能力 | 状态 |
|---|---|
| QQ 私聊 AI 对话（NcatBot → LLM） | ✅ 已实现 |
| 每用户最近 10 轮内存上下文 | ✅ 已实现 |
| `/clear`、`/help` | ✅ 已实现 |
| 纯文本回复（不引用原消息） | ✅ 已实现 |
| 群聊仅记录日志、不回复 | ✅ 已实现 |
| 机器人 QQ 号启动自动同步 | ✅ 已实现 |
| 持久化记忆（SQLite） | 🚧 计划中 |
| 早间 AI 新闻（3–4 条，带链接） | 🚧 计划中 |
| 睡前回顾 + 日记/梦 | 🚧 计划中 |
| 主动消息调度 / 停机补偿 | 🚧 计划中 |
| 记忆混合检索 + 评测 | 🚧 计划中 |
| 测试 / 常开部署 | 🚧 计划中 |

---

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

- **三层记忆**：事实（备忘/知识/新闻）、关系（用户画像/共同经历）、自我（心情/项目/日记/梦）。检索先做 SQLite FTS + 时间/重要性，再升级到 FTS + 本地 embedding 的混合检索。
- **主动日程**：早报、睡前回顾、少量自发分享；有安静时段、每日上限、时间窗口抖动、幂等和停机补偿。
- **夜间反思**：日事件总结 → 记忆提炼 → 第一人称日记 → 梦境生成 → 状态更新。日记和梦都基于当天真实事件，不凭空编造。
- **数字生活**：它自己读新闻/论文、写阅读笔记、推进长期项目；这些内容会进入日记和聊天，而不是每天现编。
- **可评测**：50 问记忆召回测试、FTS-only vs 混合检索消融、调度故障注入、留存指标（打开天数/消息数/主动响应率）。

---

## 快速开始（当前版本）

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

在 `.env` 中填写：

```env
OPENAI_API_KEY=your_api_key
OPENAI_BASE_URL=https://www.yyapi.cloud/v1
OPENAI_MODEL=claude-sonnet-5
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
```

看到 `Bot 已就绪` 即成功。用另一个 QQ 私聊机器人测试。

### 5. 关闭

先关 bot，再关 NapCat / QQ。

---

## 路线图

| 阶段 | 内容 | 状态 |
|---|---|---|
| M0 | 技术验证：NcatBot 调度、SQLite、结构化输出、新闻源 | 待开始 |
| M1 | 持久记忆 v1 + owner 白名单 + 对话 | 待开始 |
| M2 | 早报 + 睡前回顾 + 日记/梦 + 轻量数字生活 | 待开始 |
| M3 | 记忆 v2：混合检索 + 50 问评测 + 消融 | 待开始 |
| M4 | 调度可靠性 + 故障注入 + 监控/备份 | 待开始 |
| M5 | 30 天常开实验 + 留存分析 + 简历材料 | 待开始（需常开主机） |

> 30 天实验暂缓：当前本地开发，等待 owner 提供常开主机后开始计时。

---

## 目录结构

```
.
├─ bot_main.py              # 当前入口：NcatBot 事件 + 私聊 AI
├─ config.yaml.example      # 脱敏配置模板
├─ .env.example             # 环境变量模板
├─ requirements.txt
├─ src/
│  ├─ config.py             # .env / pydantic 校验
│  ├─ llm/
│  │  ├─ client.py          # AsyncOpenAI 封装
│  │  └─ context.py         # 内存上下文（待迁移到 SQLite）
│  └─ utils/
│     ├─ logger.py
│     └─ napcat_sync.py     # 启动时同步 bot_uin
├─ docs/
│  ├─ 项目交接文档.md        # AI 接手版，事实来源
│  ├─ plan.md               # 任务计划
│  └─ README.md             # 早期文档（已过时）
├─ tests/                   # 计划中
└─ start_*.bat              # 启动脚本
```

---

## 文档

- **[项目交接文档（AI 接手版）](docs/项目交接文档.md)**：架构、数据模型、流程、路线图、决策记录、禁止事项。当前事实来源。
- **[任务计划](docs/plan.md)**：M0–M5 执行顺序、任务看板、依赖图、检查点。
- [docs/README.md](docs/README.md)：更早的快速开始，已过时。

---

## 安全与合规

- `.env`、`config.yaml`、`data/`、`logs/`、`napcat_manual/` 均不提交仓库。
- 本项目通过第三方协议端 NapCat 接入 QQ，存在账号风控/封号风险。**不要使用主号**，并遵守相关服务条款。
- 当前只计划服务一个 owner；不做多用户、不做公开机器人。
- 公开演示/截图前请脱敏：QQ 号、token、API key、聊天内容。

---

## 为什么做这个

想验证一个想法：**AI 助手能不能不只是工具，而是一个有连续记忆和自己的生活节奏的伙伴？**

第一阶段不追求「像人」，而是追求「记得住、有节奏、可度量」：

- 记得住：跨会话记忆、夜间整理、可召回；
- 有节奏：早报、回顾、日记、安静时段；
- 可度量：记忆评测、调度可靠性、留存和成本。

如果这条路线跑通，它会成为一个每天愿意打开的 QQ 伴侣，也会成为一份有真实数据的工程作品。
