"""
M0-1 spike：验证 APScheduler AsyncIOScheduler 能否跑在 NcatBot 的事件循环里。

用法：
    python spikes/m0_sched_spike.py --offline     # MockAdapter，不需要 QQ/NapCat
    python spikes/m0_sched_spike.py --duration 30 # 真实 NapCat，给 owner 发测试私聊

验证点：
    1. bot.on_startup() 回调运行在 NcatBot 的事件循环内；
    2. 在该回调里 AsyncIOScheduler.start() 后，job 能按计划触发；
    3. async job 内可以调用 bot.api.qq.send_private_plain_text()；
    4. async 协程里直接 time.sleep 会卡住整个事件循环（反面样例）；
    5. await asyncio.to_thread(...) 不会卡住事件循环（正确做法）；
    6. 时区 Asia/Shanghai 生效。

注意：这是临时验证脚本，不属于正式代码。
"""
from __future__ import annotations

import argparse
import asyncio
import sys
import threading
import time
from datetime import datetime, timedelta
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

# Windows 控制台/重定向下避免中文与 emoji 编码报错
sys.stdout.reconfigure(encoding="utf-8", errors="replace")
sys.stderr.reconfigure(encoding="utf-8", errors="replace")

import yaml
from apscheduler.schedulers.asyncio import AsyncIOScheduler

from ncatbot.adapter.mock import MockAdapter
from ncatbot.app import BotClient
from ncatbot.core import registrar
from ncatbot.event.qq import PrivateMessageEvent

T0 = time.monotonic()


def log(msg: str) -> None:
    print(f"[{time.monotonic() - T0:6.2f}s] {msg}", flush=True)


def load_owner() -> str:
    with (ROOT / "config.yaml").open(encoding="utf-8") as f:
        cfg = yaml.safe_load(f) or {}
    return str(cfg.get("root") or "10000")


@registrar.on_private_message()
async def on_private(event: PrivateMessageEvent):
    """证明事件处理与定时任务在同一循环里共存。只打日志，不回复。"""
    log(f"收到私聊事件（handler 正常执行）: {event.raw_message!r}")


class Spike:
    def __init__(self, owner: str, offline: bool, duration: float):
        self.owner = owner
        self.offline = offline
        self.duration = duration
        self.bot: BotClient | None = None
        self.scheduler: AsyncIOScheduler | None = None
        self.startup_loop: asyncio.AbstractEventLoop | None = None
        self.heartbeats = 0
        self.sent = 0
        self.max_lag = 0.0
        self._lag_stop: asyncio.Event | None = None
        self._lag_task: asyncio.Task | None = None

    # ---- 生命周期 ----

    async def on_startup(self) -> None:
        self.startup_loop = asyncio.get_running_loop()
        log(
            f"on_startup 执行: thread={threading.current_thread().name} "
            f"loop_id={id(self.startup_loop)}"
        )

        self.scheduler = AsyncIOScheduler(
            timezone="Asia/Shanghai",
            job_defaults={
                "coalesce": True,
                "max_instances": 1,
                "misfire_grace_time": 30,
            },
        )
        self.scheduler.start()
        log(
            f"AsyncIOScheduler 已启动: running={self.scheduler.running} "
            f"tz={self.scheduler.timezone} loop={self.scheduler._eventloop is self.startup_loop}"
        )

        now = datetime.now(self.scheduler.timezone)
        self.scheduler.add_job(self.heartbeat, "interval", seconds=5, id="heartbeat")
        self.scheduler.add_job(
            self.send_probe, "date", run_date=now + timedelta(seconds=8), id="send1"
        )
        self.scheduler.add_job(
            self.blocking_demo, "date", run_date=now + timedelta(seconds=13), id="block"
        )
        self.scheduler.add_job(
            self.offload_demo, "date", run_date=now + timedelta(seconds=18), id="offload"
        )
        self.scheduler.add_job(
            self.send_probe, "date", run_date=now + timedelta(seconds=23), id="send2"
        )
        log("计划: heartbeat 每5s | 发消息 +8s | 阻塞反面样例 +13s | to_thread 正确样例 +18s | 发消息 +23s")

        self._lag_stop = asyncio.Event()
        self._lag_task = asyncio.create_task(self.lag_probe(self._lag_stop))

    async def on_close(self) -> None:
        log("on_close 执行: 停止 scheduler")
        if self.scheduler and self.scheduler.running:
            self.scheduler.shutdown(wait=False)
        if self._lag_stop:
            self._lag_stop.set()
        if self._lag_task:
            self._lag_task.cancel()
            try:
                await self._lag_task
            except (asyncio.CancelledError, Exception):
                pass

    # ---- jobs ----

    async def heartbeat(self) -> None:
        self.heartbeats += 1
        same_loop = asyncio.get_running_loop() is self.startup_loop
        log(
            f"heartbeat #{self.heartbeats}: loop_same={same_loop} "
            f"thread={threading.current_thread().name}"
        )

    async def send_probe(self) -> None:
        text = (
            f"【M0-1 spike】定时任务触发于 {datetime.now():%H:%M:%S}，"
            "说明 job 内可以调用发送 API。"
        )
        try:
            result = await self.bot.api.qq.send_private_plain_text(  # type: ignore[union-attr]
                self.owner, text
            )
            message_id = getattr(result, "message_id", "")
            self.sent += 1
            kind = "Mock" if self.offline else "QQ"
            log(
                f"send_probe: 已通过 bot.api 发送 ({kind} -> {self.owner}) "
                f"message_id={message_id!r}"
            )
        except Exception as e:
            log(f"send_probe: 发送失败 {type(e).__name__}: {e}")

    async def blocking_demo(self) -> None:
        log("blocking_demo: 在 async 协程里直接 time.sleep(3) —— 预期卡住事件循环")
        time.sleep(3)
        log("blocking_demo: 结束（上面的 LAG 日志应该约为 3s）")

    async def offload_demo(self) -> None:
        log("offload_demo: await asyncio.to_thread(time.sleep, 3) —— 预期不卡循环")
        await asyncio.to_thread(time.sleep, 3)
        log("offload_demo: 结束（这 3s 内 heartbeat/LAG 应正常）")

    async def lag_probe(self, stop: asyncio.Event) -> None:
        expected = time.monotonic() + 0.2
        while not stop.is_set():
            try:
                await asyncio.wait_for(stop.wait(), timeout=0.2)
                break
            except asyncio.TimeoutError:
                pass
            now = time.monotonic()
            lag = now - expected
            if lag > self.max_lag:
                self.max_lag = lag
            if lag > 0.3:
                log(f"LAG: 事件循环被阻塞约 {lag:.2f}s")
            expected = now + 0.2


async def run(args: argparse.Namespace) -> int:
    owner = args.owner or load_owner()
    spike = Spike(owner=owner, offline=args.offline, duration=args.duration)

    adapter: MockAdapter | None = None
    if args.offline:
        adapter = MockAdapter(platform="qq")
        bot = BotClient(adapters=[adapter])
        log("模式: offline（MockAdapter，不会连 QQ，也不会真的发消息）")
    else:
        # sync_bot_uin() 内部用 asyncio.run()，必须在事件循环外调用（见 main()）
        bot = BotClient()

    spike.bot = bot
    bot.on_startup()(spike.on_startup)
    bot.on_close()(spike.on_close)

    await bot.run_async()
    log(f"run_async 已返回（监听在后台 task），观察 {args.duration:.0f}s ...")

    try:
        await asyncio.sleep(args.duration)
    finally:
        await bot.shutdown()

    ok = (
        spike.startup_loop is not None
        and spike.heartbeats >= 3
        and spike.sent >= 2
    )
    log(
        f"结果: heartbeats={spike.heartbeats} sends={spike.sent} "
        f"max_loop_lag={spike.max_lag:.2f}s scheduler_ok={ok}"
    )

    if adapter is not None:
        calls = adapter.mock_api.get_calls("send_private_msg")
        log(f"Mock 记录到 send_private_msg 调用 {len(calls)} 次")
        if calls:
            log(f"最后一次 payload: {calls[-1].params}")

    log("结论提示: max_loop_lag 应主要来自 blocking_demo 的 3s；offload_demo 期间不应出现 LAG")
    return 0 if ok else 1


def main() -> int:
    parser = argparse.ArgumentParser(description="M0-1 scheduler spike")
    parser.add_argument("--offline", action="store_true", help="使用 MockAdapter，不连接 QQ")
    parser.add_argument("--duration", type=float, default=28, help="观察时长（秒）")
    parser.add_argument("--owner", default="", help="接收测试私聊的 QQ（默认取 config.yaml 的 root）")
    args = parser.parse_args()

    if not args.offline:
        from src.utils.napcat_sync import sync_bot_uin

        if not sync_bot_uin():
            print("[spike] sync_bot_uin 失败：请先启动 NapCat 并登录", flush=True)
            return 2

    return asyncio.run(run(args))


if __name__ == "__main__":
    raise SystemExit(main())
