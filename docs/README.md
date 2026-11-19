> ⚠️ 本文档已过时，仅作历史参考。最新信息请阅读 [赛博助手交接文档](赛博助手交接文档.md)。

# 赛博助手 - 快速开始指南

## 🎯 这是什么？

这是 **Phase 1 MVP** - 一个能在 QQ 上正常对话的 AI 机器人。

## 📋 前置准备

### 1. 安装依赖

```bash
pip install -r requirements.txt
```

### 2. 配置环境变量

复制 `.env.example` 为 `.env`，并填入你的配置：

```bash
cp .env.example .env
```

编辑 `.env` 文件：

```env
# 你的 QQ 号（机器人账号）
QQ_BOT_ID=123456789

# OneBot WebSocket 地址（NapCat 或 LLOneBot 提供）
ONEBOT_WS_URL=ws://127.0.0.1:3001

# OpenAI API Key
OPENAI_API_KEY=sk-xxxxxxxxxxxxxxxx

# 使用的模型
OPENAI_MODEL=gpt-4
```

### 3. 部署 QQ 协议端

你需要先部署一个 OneBot 协议的 QQ 客户端，有两个选择：

#### 方案 A：LLOneBot (Windows 推荐，简单)

1. 下载 [LiteLoaderQQNT](https://github.com/LiteLoaderQQNT/LiteLoaderQQNT/releases)
2. 安装 [LLOneBot 插件](https://github.com/LLOneBot/LLOneBot)
3. 在插件设置中启用 WebSocket 服务（默认端口 3001）

#### 方案 B：NapCat (Docker，跨平台)

```bash
docker run -d \
  --name napcat \
  -p 3001:3001 \
  -v /path/to/config:/app/config \
  mlikiowa/napcat-docker:latest
```

详细教程：[NapCat 文档](https://napneko.github.io/)

## 🚀 启动机器人

```bash
python src/main.py
```

如果一切正常，你会看到：

```
==================================================
赛博助手启动中...
==================================================
✓ LLM 客户端初始化完成
✓ WebSocket 连接成功！
✓ Agent 启动成功，开始监听 QQ 消息...
```

## 💬 测试对话

在 QQ 上给机器人发消息：

```
你: 你好
Bot: 嗨！有什么可以帮你的吗？

你: 今天天气怎么样
Bot: emmm 我不知道呢，不过你可以看看天气 APP~

你: /help
Bot: 🤖 可用命令:
     /clear - 清空对话历史
     /help - 显示帮助信息
```

## 📁 项目结构

```
d:\agent\
├── config/
│   ├── config.yaml           # 主配置文件
│   └── system_prompt.txt     # AI 人设定义
├── src/
│   ├── main.py               # 入口文件
│   ├── config.py             # 配置加载
│   ├── qq/
│   │   ├── listener.py       # 消息监听
│   │   └── sender.py         # 消息发送
│   ├── llm/
│   │   ├── client.py         # LLM API
│   │   └── context.py        # 对话上下文
│   └── utils/
│       └── logger.py         # 日志
├── logs/                     # 日志文件（自动生成）
├── .env                      # 环境变量（你需要创建）
├── .env.example              # 环境变量示例
└── requirements.txt          # Python 依赖
```

## 🎨 自定义人设

编辑 `config/system_prompt.txt` 来修改 AI 的性格和说话方式。

当前人设：温和、有趣、好奇心强的赛博伙伴「小赛」

## 🐛 常见问题

### 1. WebSocket 连接失败

**错误**: `WebSocket 连接失败: [Errno 10061]`

**解决**: 
- 确保 NapCat/LLOneBot 已启动
- 检查端口号是否正确（默认 3001）
- 确认 `.env` 中的 `ONEBOT_WS_URL` 配置正确

### 2. OpenAI API 调用失败

**错误**: `LLM API 调用失败: Invalid API Key`

**解决**:
- 确认 `.env` 中的 `OPENAI_API_KEY` 正确
- 检查 API Key 是否有余额
- 确认网络能访问 OpenAI API（可能需要代理）

### 3. 机器人不回复

**解决**:
- 查看日志文件 `logs/agent_YYYY-MM-DD.log`
- 确认消息是否被正确接收
- 检查是否被 QQ 风控（尝试降低回复频率）

### 4. 回复内容不符合人设

**解决**:
- 修改 `config/system_prompt.txt`
- 调整 `config/config.yaml` 中的 `temperature` 参数（0.3-1.0）

## 🔄 停止机器人

按 `Ctrl + C` 即可优雅停止。

## 📝 下一步

当前是 **Phase 1 MVP**，已实现：
- ✅ QQ 双向对话
- ✅ 固定人设
- ✅ 上下文记忆（最近 10 轮）

**Phase 2** 将实现：
- 长期记忆（Supabase 数据库）
- Brain Loop（定时醒来/休眠）
- 情感标签系统

详见 `PROJECT_PLAN.md`

## 📞 获取帮助

遇到问题可以：
1. 查看日志文件 `logs/agent_YYYY-MM-DD.log`
2. 检查配置文件是否正确
3. 参考 [NapCat 文档](https://napneko.github.io/) 或 [LLOneBot 文档](https://llonebot.github.io/)
