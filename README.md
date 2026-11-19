# 赛博助手（Cyber Assistant）

一个运行在 QQ 上的 AI 聊天机器人：NapCat（OneBot 协议端）+ NcatBot + Claude（yyapi）。

## 快速开始

1. 安装 Python 依赖（建议先根据实际环境重建 `requirements.txt`，见交接文档）。
2. 准备配置：
   ```bat
   copy config.yaml.example config.yaml
   copy .env.example .env
   ```
   在 `.env` 中填写 `OPENAI_API_KEY` 等模型配置；`config.yaml` 中的 `bot_uin` 会在启动时自动识别。
3. 启动 NapCat（需要管理员权限，二维码必须在 Windows Terminal 中扫描）：
   ```bat
   start_napcat.bat
   ```
4. 登录成功后启动机器人：
   ```bat
   start_bot.bat
   ```

## 文档

- [交接文档（推荐）](docs/赛博助手交接文档.md)：架构、启动、配置、排障、TODO
- `docs/README.md`：早期文档，已过时，仅作历史参考

## 安全提示

- `.env` 与 `config.yaml` 已被 `.gitignore` 忽略，**不要提交任何密钥**；
- `napcat_manual/`、日志、`data/` 同样不应提交；
- 本项目使用第三方 QQ 协议端（NapCat），存在账号风控/封号风险，请勿使用主号，并遵守相关服务条款。
