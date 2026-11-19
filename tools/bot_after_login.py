"""
等待 NapCat 的 WebSocket (127.0.0.1:3001) 就绪后自动启动 bot_main.py。

由 start_all.bat 调用；扫码登录成功后无需再手动启动机器人。
"""
from __future__ import annotations

import os
import socket
import subprocess
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
LOG = ROOT / "logs" / "bot_console.log"
TIMEOUT_SECONDS = 30 * 60


def main() -> None:
    print("[bot_waiter] 等待 NapCat WebSocket 127.0.0.1:3001 ...", flush=True)
    deadline = time.time() + TIMEOUT_SECONDS
    while time.time() < deadline:
        try:
            with socket.create_connection(("127.0.0.1", 3001), timeout=2):
                break
        except OSError:
            time.sleep(2)
    else:
        print(f"[bot_waiter] 等待超时（{TIMEOUT_SECONDS // 60} 分钟），退出", flush=True)
        return

    print("[bot_waiter] NapCat 已就绪，启动 bot_main.py", flush=True)
    LOG.parent.mkdir(parents=True, exist_ok=True)
    env = os.environ.copy()
    env["PYTHONUTF8"] = "1"  # 避免重定向输出时 emoji 触发 GBK 编码错误
    env["PYTHONIOENCODING"] = "utf-8"
    with LOG.open("ab") as f:
        proc = subprocess.Popen(
            [sys.executable, str(ROOT / "bot_main.py")],
            cwd=str(ROOT),
            stdout=f,
            stderr=subprocess.STDOUT,
            env=env,
        )
    print(f"[bot_waiter] bot 已启动 (PID {proc.pid})，控制台日志: {LOG}", flush=True)


if __name__ == "__main__":
    main()
