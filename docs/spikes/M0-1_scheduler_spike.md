# M0-1 Spike 报告：NcatBot 后台调度可行性

| 项 | 值 |
|---|---|
| 日期 | 2026-11-21 |
| 状态 | 离线 + 真机 NapCat 均验证通过 |
| 环境 | Windows 11 / Python 3.14.7 / NcatBot 5.5.11 / APScheduler 3.11.3 |
| 脚本 | `spikes/m0_sched_spike.py`、`spikes/m0_builtin_timetask_probe.py` |
| 结论 | **采用 APScheduler `AsyncIOScheduler`，在 `on_startup` 中启动**；内置 `time_task` 作为 fallback |

---

## 1. 问题

M2/M4 的早报、睡前回顾、夜间整理、outbox 补偿都要求机器人在线时按计划触发任务。需要先确认：

1. NcatBot 运行时能否拿到正在运行的事件循环；
2. 能否在该循环上启动 `AsyncIOScheduler` 并按时触发 job；
3. job 内能否安全调用 QQ 发送 API；
4. 阻塞任务会不会拖垮消息处理；
5. 若不可行，fallback 是什么。

---

## 2. 源码结论（NcatBot 5.5.11）

- `BotClient.run()` → `asyncio.run(self._run_blocking())` → `_startup()`，事件循环由 NcatBot 创建。
- `@bot.on_startup()` 回调在 `_running = True` 之后、适配器已连接、API/服务/插件可用之后执行，**与消息处理同一循环**。
- NapCat 适配器 `connect()` 内部 `await websockets.connect(...)`，握手完成才返回，因此 `on_startup` 时发送 API 已可用。
- `bot.run_async()` 提供另一种入口：startup 完成后立即返回，监听在后台 task，适合未来自建 orchestrator 控制生命周期。
- 框架自带 `TimeTaskService`（`service_manager.time_task`）：独立线程跑 `schedule`，callback 在工作线程执行；支持 interval/daily/once，无时区、jitter、窗口、misfire 策略。

---

## 3. 实验与结果

### 3.1 APScheduler（`spikes/m0_sched_spike.py --offline`）

使用 `MockAdapter(platform="qq")` 启动完整 `BotClient`，不连接 QQ。

| 检查项 | 结果 |
|---|---|
| `on_startup` 所在 loop 与 scheduler 绑定 loop 一致 | ✅ `loop=True` |
| heartbeat（5s 间隔） | ✅ 5 次，准点 |
| job 内调用 `bot.api.qq.send_private_plain_text` | ✅ Mock 记录 2 次 `send_private_msg` |
| `async def` 内 `time.sleep(3)` | ❌ 主循环被阻塞 **2.96s**，heartbeat 延迟 |
| `await asyncio.to_thread(time.sleep, 3)` | ✅ 期间 heartbeat 正常，无 LAG |
| 时区 `Asia/Shanghai` | ✅ `zoneinfo.ZoneInfo` |

### 3.2 内置 TimeTaskService（`spikes/m0_builtin_timetask_probe.py`）

| 检查项 | 结果 |
|---|---|
| `time_task` 自动加载并运行 | ✅ |
| callback 线程 | ✅ `TimeTaskWorker-m0_probe`（非主线程） |
| worker 线程内 `run_coroutine_threadsafe` 调异步发送 | ✅ 3/3 成功 |
| worker 线程阻塞 2s 对主循环影响 | ✅ `max_loop_lag=0.02s` |

### 3.3 真机 NapCat（2026-11-21）

NapCat 登录机器人账号（WebUI 中为其新增 `websocketServers` 3001 后监听正常），运行 `python spikes/m0_sched_spike.py --duration 28`：

| 检查项 | 结果 |
|---|---|
| `sync_bot_uin` 读取 `self_id` 并同步 `config.yaml` | ✅ → 当前登录账号 |
| NapCat WS 连接 | ✅ |
| `on_startup` loop 与 scheduler loop 一致 | ✅ `loop=True` |
| heartbeat（5s） | ✅ 5 次 |
| job 内真实发送私聊 | ✅ 2 次，短验证返回 `message_id='1382436556'` |
| 阻塞样例 `time.sleep(3)` | ❌ 主循环阻塞 2.83s |
| `to_thread` 样例 | ✅ 期间 heartbeat 正常 |
| 关闭时 scheduler / WS | ✅ 正常停止 |

补充发现：`src/utils/napcat_sync.py::sync_bot_uin()` 内部使用 `asyncio.run()`，只能在事件循环**外**调用（生产入口 `bot_main.py` 正是如此）。若未来改用 `run_async()` orchestration，需要先同步 `bot_uin` 再进入循环，或新增 async 版本。

---

## 4. 方案对比

| 维度 | APScheduler AsyncIOScheduler | 内置 TimeTaskService |
|---|---|---|
| 运行位置 | 主事件循环 | 独立调度线程 + 每任务工作线程 |
| async job | 直接 `await` | 需 `run_coroutine_threadsafe` 桥接 |
| 阻塞风险 | 协程内阻塞会卡全局，必须 `to_thread` | 工作线程天然隔离 |
| 时区 | ✅ 可配置 | ❌ 依赖系统本地时间 |
| cron / 每日定点 | ✅ `CronTrigger` | 仅 `HH:MM` |
| jitter / 窗口 | ✅ 支持 | ❌ |
| misfire / coalesce / max_instances | ✅ 可配置 | 仅“运行中跳过” |
| 新依赖 | `apscheduler` | 无 |

---

## 5. 决策建议

1. **主方案**：`AsyncIOScheduler(timezone="Asia/Shanghai")`，在 `bot.on_startup()` 内 `start()`。
2. **入口**：当前保留 `bot.run()` 即可；未来接入 `core/scheduler.py` / orchestrator 时可切换 `bot.run_async()`，便于统一管理关闭顺序。
3. **job 写法**：
   - I/O 用 async provider，job 声明为 `async def`，直接 `await`；
   - 不可避免的阻塞调用（如同步 SQLite、同步 HTTP）一律 `await asyncio.to_thread(...)`；
   - 禁止在 `async def` 内 `time.sleep` / 阻塞式网络调用。
4. **job 默认参数**：`coalesce=True`、`max_instances=1`、`misfire_grace_time=30`。
5. **可靠性**：scheduler 只负责“到点触发”，幂等交给 `job_runs` / `outbox`；job 内先写 outbox 再发送，失败可重试。
6. **fallback**：若后续发现 APScheduler 与 NcatBot 版本冲突，改用内置 `time_task` + `run_coroutine_threadsafe`；接口层（`core/scheduler.py`）保持可切换。

---

## 6. 复现方式

```bash
pip install "apscheduler>=3.11,<4"

# 离线，不连 QQ
python spikes/m0_sched_spike.py --offline --duration 27

# 内置服务对照
python spikes/m0_builtin_timetask_probe.py --duration 11

# 真机（需 NapCat 已登录，3001 监听）
python spikes/m0_sched_spike.py --duration 28
```

---

## 7. 对后续任务的影响

- M2-3 的 `core/scheduler.py` 可直接包装 `AsyncIOScheduler`；窗口、jitter、安静时段在 job 内判定。
- M4-1/M4-2 的幂等与补偿不依赖 scheduler 本身，仍由 `job_runs` / `outbox` 唯一键保证。
- 所有 job 必须可注入 fake clock 与 dry-run 发送接口，测试不依赖真实时间与 QQ。

---

## 8. 变更记录

| 日期 | 变更 |
|---|---|
| 2026-11-21 | 初版：离线与内置服务实验完成，真机待补测 |
| 2026-11-21 | v1.1：真机 NapCat 验证通过（`message_id` 已确认） |
