"""
M0-1 对照实验：NcatBot 内置 TimeTaskService 能否作为 APScheduler 的替代方案。

用法：
    python spikes/m0_builtin_timetask_probe.py --duration 11

验证点：
    1. bot.service_manager.time_task 已自动加载并运行；
    2. callback 在独立工作线程执行，不阻塞事件循环；
    3. 工作线程里通过 asyncio.run_coroutine_threadsafe(coro, service.event_loop)
       调用异步发送 API 是可行的。

注意：临时验证脚本，不属于正式代码。
"""
from __future__ import annotations

import argparse
import asyncio
import sys
import threading
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

sys.stdout.reconfigure(encoding="utf-8", errors="replace")
sys.stderr.reconfigure(encoding="utf-8", errors="replace")

from ncatbot.adapter.mock import MockAdapter
from ncatbot.app import BotClient

T0 = time.monotonic()


def log(msg: str) -> None:
    print(f"[{time.monotonic() - T0:6.2f}s] {msg}", flush=True)


class Probe:
    def __init__(self, duration: float):
        self.duration = duration
        self.bot: BotClient | None = None
        self.tick = 0
        self.sent = 0
        self.max_lag = 0.0
        self._stop: asyncio.Event | None = None
        self._lag_task: asyncio.Task | None = None

    async def on_startup(self) -> None:
        loop = asyncio.get_running_loop()
        service = self.bot.service_manager.time_task  # type: ignore[union-attr]
        log(
            f"time_task 已加载: running={service.is_running} "
            f"loop={service.event_loop is loop} jobs={service.list_jobs()}"
        )

        ok = service.add_job("m0_probe", "3s", self.sync_callback)
        log(f"add_job 返回: {ok}")

        self._stop = asyncio.Event()
        self._lag_task = asyncio.create_task(self.lag_probe(self._stop))

    def sync_callback(self) -> None:
        """在 TimeTaskWorker 线程中执行。"""
        self.tick += 1
        worker = threading.current_thread().name
        service = self.bot.service_manager.time_task  # type: ignore[union-attr]
        log(f"sync_callback #{self.tick}: thread={worker}（MainThread 之外）")

        fut = asyncio.run_coroutine_threadsafe(self.send_probe(), service.event_loop)
        try:
            fut.result(timeout=5)
        except Exception as e:
            log(f"run_coroutine_threadsafe 失败: {type(e).__name__}: {e}")

        # 故意在 worker 线程里阻塞 2s，验证不会卡住主事件循环
        time.sleep(2)
        log(f"sync_callback #{self.tick}: worker 线程阻塞 2s 结束")

    async def send_probe(self) -> None:
        await self.bot.api.qq.send_private_plain_text(  # type: ignore[union-attr]
            "10000", f"内置 time_task 第 {self.tick} 次触发"
        )
        self.sent += 1
        log(f"send_probe: 已从 worker 线程桥接回主循环并调用发送 API（第 {self.sent} 次）")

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
            self.max_lag = max(self.max_lag, lag)
            if lag > 0.3:
                log(f"LAG: 主事件循环被阻塞约 {lag:.2f}s")
            expected = now + 0.2

    async def on_close(self) -> None:
        if self._stop:
            self._stop.set()
        if self._lag_task:
            self._lag_task.cancel()
            try:
                await self._lag_task
            except (asyncio.CancelledError, Exception):
                pass


async def run(args: argparse.Namespace) -> int:
    probe = Probe(args.duration)
    adapter = MockAdapter(platform="qq")
    bot = BotClient(adapters=[adapter])
    probe.bot = bot
    bot.on_startup()(probe.on_startup)
    bot.on_close()(probe.on_close)

    await bot.run_async()
    log(f"观察 {args.duration:.0f}s ...")
    try:
        await asyncio.sleep(args.duration)
    finally:
        await bot.shutdown()

    calls = adapter.mock_api.get_calls("send_private_msg")
    ok = probe.tick >= 3 and probe.sent >= 3 and probe.max_lag < 0.5
    log(
        f"结果: ticks={probe.tick} sends={probe.sent} mock_calls={len(calls)} "
        f"max_loop_lag={probe.max_lag:.2f}s builtin_time_task_ok={ok}"
    )
    return 0 if ok else 1


def main() -> int:
    parser = argparse.ArgumentParser(description="M0-1 builtin TimeTaskService probe")
    parser.add_argument("--duration", type=float, default=11, help="观察时长（秒）")
    return asyncio.run(run(parser.parse_args()))


if __name__ == "__main__":
    raise SystemExit(main())
