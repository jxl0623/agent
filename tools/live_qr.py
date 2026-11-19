"""
实时二维码渲染器

监听 NapCat 控制台日志（logs/napcat_console.log），提取最新的登录二维码 URL，
用 qrcode 库重新渲染成高清 PNG（logs/qrcode_live.png），并生成 qrcode_live.html。
浏览器打开该页面后会每 2 秒自动刷新，二维码过期后自动更新，无需截图或手动操作。

单独测试渲染：
    python tools/live_qr.py --once "https://txz.qq.com/p?k=xxxx&f=1600001604"
"""
from __future__ import annotations

import re
import sys
import time
from pathlib import Path

import qrcode
from qrcode.constants import ERROR_CORRECT_M

ROOT = Path(__file__).resolve().parent.parent
LOG_FILE = ROOT / "logs" / "napcat_console.log"
PNG_FILE = ROOT / "logs" / "qrcode_live.png"
URL_FILE = ROOT / "logs" / "qrcode_live.url.txt"
HTML_FILE = ROOT / "qrcode_live.html"

URL_RE = re.compile(r"二维码解码URL:\s*(https://txz\.qq\.com/p\?[^\s\x1b]+)")
ANSI_RE = re.compile(r"\x1b\[[0-9;]*m")

HTML = """<!doctype html>
<html lang="zh-CN">
<head>
<meta charset="utf-8">
<title>NapCat 登录二维码</title>
<style>
  body { margin: 0; min-height: 100vh; display: flex; flex-direction: column;
         align-items: center; justify-content: center; gap: 12px;
         font-family: "Microsoft YaHei", system-ui, sans-serif;
         background: #f5f6f8; color: #222; }
  h1 { font-size: 22px; margin: 0; }
  #qr { width: min(62vh, 600px); height: auto; image-rendering: pixelated;
        border: 12px solid #fff; box-shadow: 0 4px 24px rgba(0,0,0,.12); background:#fff; }
  #hint { color: #666; font-size: 14px; }
  #ts { color: #999; font-size: 12px; }
</style>
</head>
<body>
  <h1>用手机 QQ 扫码登录</h1>
  <img id="qr" alt="等待二维码生成…" style="display:none"
       onload="this.style.display='block'" onerror="this.style.display='none'">
  <div id="hint">二维码过期后会自动刷新，保持本页面打开即可</div>
  <div id="ts">等待 NapCat 生成二维码…</div>
  <script>
    let loaded = false;
    function refresh() {
      const img = document.getElementById("qr");
      img.src = "logs/qrcode_live.png?t=" + Date.now();
      img.onload = () => { loaded = true; };
      if (loaded) {
        document.getElementById("ts").textContent =
          "页面刷新于 " + new Date().toLocaleTimeString();
      }
    }
    refresh();
    setInterval(refresh, 2000);
  </script>
</body>
</html>
"""


def render_qr(url: str) -> None:
    """把登录 URL 渲染成高清二维码 PNG。"""
    PNG_FILE.parent.mkdir(parents=True, exist_ok=True)
    qr = qrcode.QRCode(error_correction=ERROR_CORRECT_M, box_size=14, border=4)
    qr.add_data(url)
    qr.make(fit=True)
    img = qr.make_image(fill_color="black", back_color="white")
    tmp = PNG_FILE.with_suffix(".tmp.png")
    img.save(tmp)
    tmp.replace(PNG_FILE)  # 原子替换，避免浏览器读到半张图
    URL_FILE.write_text(url, encoding="utf-8")
    print(f"[live_qr] 二维码已更新 ({img.size[0]}x{img.size[1]}): {url}", flush=True)


def scan_existing() -> str | None:
    """读取日志中已存在的最后一条 URL（处理启动先后顺序）。"""
    if not LOG_FILE.exists():
        return None
    try:
        text = LOG_FILE.read_text(encoding="utf-8", errors="ignore")
    except OSError:
        return None
    matches = URL_RE.findall(ANSI_RE.sub("", text))
    return matches[-1] if matches else None


def watch() -> None:
    HTML_FILE.write_text(HTML, encoding="utf-8")
    # 清掉上一轮残留的二维码，避免页面显示已过期的旧图
    for stale in (PNG_FILE, URL_FILE):
        try:
            stale.unlink()
        except FileNotFoundError:
            pass
    print(f"[live_qr] 已生成网页: {HTML_FILE}", flush=True)
    print(f"[live_qr] 监听日志: {LOG_FILE}", flush=True)

    last_url = None
    url = scan_existing()
    if url:
        render_qr(url)
        last_url = url

    pos = LOG_FILE.stat().st_size if LOG_FILE.exists() else 0
    buf = b""
    while True:
        try:
            if not LOG_FILE.exists():
                time.sleep(0.5)
                continue
            size = LOG_FILE.stat().st_size
            if size < pos:  # 日志被清空/轮转，从头读
                pos, buf = 0, b""
            if size == pos:
                time.sleep(0.5)
                continue
            with LOG_FILE.open("rb") as f:
                f.seek(pos)
                chunk = f.read()
                pos = f.tell()
            buf += chunk
            lines = buf.split(b"\n")
            buf = lines.pop()
            if len(buf) > 1_000_000:  # 防止异常超长行
                buf = buf[-4096:]
            for raw in lines:
                text = ANSI_RE.sub("", raw.decode("utf-8", errors="ignore")).strip()
                m = URL_RE.search(text)
                if not m:
                    continue
                new_url = m.group(1)
                if new_url != last_url:
                    render_qr(new_url)
                    last_url = new_url
        except KeyboardInterrupt:
            raise
        except Exception as e:  # 监视器不应因单次异常退出
            print(f"[live_qr] 错误: {e}", file=sys.stderr, flush=True)
            time.sleep(1)
        time.sleep(0.5)


if __name__ == "__main__":
    if len(sys.argv) >= 3 and sys.argv[1] == "--once":
        render_qr(sys.argv[2])
        HTML_FILE.write_text(HTML, encoding="utf-8")
    else:
        try:
            watch()
        except KeyboardInterrupt:
            print("\n[live_qr] 已停止")
