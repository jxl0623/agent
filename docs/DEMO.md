# 赛博助手：约 4 分 30 秒离线演示

> 所有演示数据均为虚构，时钟固定，临时 SQLite 自动清理；使用假模型/发送器/内部任务，不联网、不调用 QQ 或真实 LLM、不加载 BGE。离线 demo 不替代真实 QQ 验收，也不读取运行实例；部署状态以公开 README 为准。

## 演示前准备

在项目根目录，使用已安装 requirements.txt 依赖的 Python 环境。两条 demo 不需要 .env、config.yaml 或账号；不要启动 bot/NapCat，不展示终端历史、个人路径、真实消息或运行数据库。

```bat
python scripts/demo_tools.py
python scripts/demo_showcase.py
```

脚本执行本身只需几秒；讲解安排为 3–5 分钟，不加 sleep 凑时长。全量 pytest 约需数分钟，不建议现场等待；展示事先真实执行的结果即可，不把“截图”冒充现场运行。

## 时间线与讲稿

| 时间 | 操作与看点 | 建议讲解 |
|---|---|---|
| 0:00–0:30 | 打开公开 README 的真实状态表 | 单 owner、长期记忆与主动日程。本地运行实例 2026-12-21 已升级到 M4 代码与 schema v13；M3 检索/整理未接线；30 天实验未开始 |
| 0:30–1:00 | 指向 README 架构图 | 真实入口是 bot_main + conversation；M3 独立接口已部署但未接聊天/工具，M4 已接入本地运行实例。不要把目标契约或后台能力画成全部已验收 |
| 1:00–1:45 | 运行 demo_tools，关注工具返回和审计结尾 | 备忘/提醒、网页摘要、本地新闻、私网拦截、超时与循环上限；只使用虚构内容和注入 provider，不发生网络请求 |
| 1:45–3:15 | 运行 demo_showcase，按四段观察 | 来源与审计、发送故障与幂等、昨天内部补偿、用量和备份恢复；输出状态来自真实模块和临时库 |
| 3:15–4:15 | 展示测试和 50 问指标表 | 1226 passed、2 skipped；vector 在该合成集上最好，hybrid 相对 fts 有提升；不把召回当最终回答准确率 |
| 4:15–4:30 | 回到限制与下一步 | 说明真机验收范围、M3 未接线与本地实例未常开的限制、未知发送结果不重发的取舍；不宣称远端 exactly-once 或长期在线结果 |

## 命令一：工具与安全审计

```bat
python scripts/demo_tools.py
```

观察输出：

- owner 备忘和提醒创建，链接摘要与本地新闻筛选；内容全部是虚构示例。
- 私网 URL 被拦截，注入的慢解析触发安全超时，不读取真实网页。
- 循环最多 5 次 provider 调用，最后一次停止执行工具；结尾审计为 4 个 success 加 1 个 limit。
- tool_calls 记录状态与错误类型，4 类成功工具动作生成 4 条 tool 事件；不发送 QQ。

讲解边界：输出能证明工具编排/审计链路可运行，不能证明真实模型总能选对工具或真实网页总可访问。脚本只演示其中部分检索能力，未运行真实 BGE 或真实图片理解。

## 命令二：记忆与可靠性 showcase

```bat
python scripts/demo_showcase.py
```

### 1. 记忆来源与 audit

预期看点：

```text
记忆 1: resolved
  event 1 -> message:1 (resolved)
  event 2 -> memo:1 (resolved)
记忆 2: unlinked
audit: total=2 resolved=1 partial=0 broken=0 unlinked=1
```

真实 EventStore/MemoryManager 保存多来源与逐字引文，resolver 沿来源链解析；只打印类型、状态和虚构 id，不打印正文/引文。unlinked 是真实的“没有证据”，不是替它生成一个来源。

### 2. outbox：失败重试、未知结果不重发

- 同 idem_key 重复入队返回同一行，保留首次 payload。
- 假发送器首次抛 ConnectionError：failed、attempts=1、数据库仅存异常类型。恢复后重试为 sent、attempts=2；此时成功送达 1 次，再 flush 不新增投递。
- 下一项挂起后取消：保留 sending 与时间戳；同用户另一项排队。
- 注入时钟推进至 299.999999 秒不重发，满 300 秒变为 failed/attempts=3/StaleSending；后续项同次 flush 成功，队列解阻。
- 最终假发送器累计成功 2 次、社交额度计数 2；发送中断项在本演示中未送达，也不会重发。不用真实等待 300 秒。

取舍：取消时远端结果通常未知；真实系统选择终态回收，降低重复风险，代价是可能漏送。本演示不能证明跨网络 exactly-once。

### 3. 启动只补上海昨天

固定启动时刻为 UTC 2026-12-20 16:05，即上海 2026-12-21 00:05：

```text
目标日期=2026-12-20，回收 running=1
首次: daily_writing=success -> daily_dream=success
再次: daily_writing=skipped / daily_dream=skipped；回执仍为 2 行
```

真实 SchedulerService/StartupCompensator 负责回收/认领/回执；两个假内部任务仅核验参数、日期和顺序，不调用模型、不生成真实日记或梦。补偿前后 outbox/messages/daily_metrics 行数不变，未触发发送；这不代表把所有历史漏跑都补齐。

### 4. 用量、7 天保留与恢复

- 注入 2 笔 chat/json 计量：prompt=300、completion=60、total=360、avg_latency_ms=15.0；**这些是演示输入，不是 API 实测或生产成本**。
- 在临时目录创建 8 个虚构日期快照，验证保留窗口 2026-12-15..2026-12-21，仅保留 7 个、删除 1 个；不代表已经连续运行 8 天。
- 当日备份为 agent-2026-12-21.db，重复执行 skipped；复制到新的临时恢复路径。
- integrity_check=ok、foreign_key_check=0、schema=v13；10 张关键表快照一致，migrate 无操作。
- 末尾输出“演示完成”及“全部为离线虚构数据，不代表真机验收”，临时目录自动删除。

## 真实结果与引用口径

- 全量离线测试 **1226 passed、2 skipped**，两个跳过项为 Windows symlink 权限测试；本任务未增加或修改测试。
- 50 问基于 92 条全虚构文档，历史本地模型结果（2026-12-19）：

| 模式 | accuracy@1 | recall@5 | MRR |
|---|---:|---:|---:|
| fts | 0.48 | 0.70 | 0.5850 |
| vector | 0.78 | 0.94 | 0.8483 |
| hybrid | 0.58 | 0.90 | 0.7167 |

vector 在该合成集上最佳；hybrid 相对 fts 的 accuracy@1/recall@5 分别提高 10/20 个百分点。三模式跨用户泄漏与 /clear 违规均为 0，只针对本评测范围。这是证据召回，不是 LLM 最终回答准确率；本任务不重跑模型评测。

- 2026-12-05/06 连续两天真实 QQ 自动早报成功：各 3 条中文带链接、无兜底、无手动触发。
- 2026-12-19 真机验收：备忘、提醒送达、链接总结、图片本地路径、get_news 空结果后转 summarize_url。search_*、get_news 命中路径、图片 URL 和夜间定时任务仍待验；2026-12-21 已部署 M4 代码与 schema v13，但夜间定时触发、300 秒回收、7 天保留与正式恢复仍待真机验证，M3 检索/整理未接线。

详见[公开 README](../README.md)、[评测口径](../tests/eval/README.md)及[中文简历材料](RESUME.md)。

## 录屏与公开检查

只展示上述脚本与公开材料，不打开实际配置、运行库、真实聊天、图片原件或内部交接记录。录屏前清理提示符中的个人路径与账号，检查浏览器/终端历史；脚本不打印绝对路径。离线 demo 无项目数据目录副作用，不能据此声称完整仓库与历史提交已完成隐私审查。公开材料未对外发布；后续发布由 owner 批准。
