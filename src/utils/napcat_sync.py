"""
启动前同步 bot_uin

从 NapCat 的 OneBot WebSocket 握手消息中读取当前实际登录的 QQ 号（self_id），
自动写回 config.yaml 的 bot_uin。这样切换机器人账号时不需要手动改配置或代码。

注意：必须在构造 BotClient() 之前调用（NcatBot 在构造时读取 config.yaml）。
"""
from __future__ import annotations

import asyncio
import json
import re
from pathlib import Path
from urllib.parse import quote

import websockets
import yaml

CONFIG_PATH = Path(__file__).resolve().parents[2] / "config.yaml"


def _load_napcat_config() -> dict:
    with CONFIG_PATH.open(encoding="utf-8") as f:
        cfg = yaml.safe_load(f) or {}
    for adapter in cfg.get("adapters", []):
        if adapter.get("type") == "napcat":
            return adapter.get("config", {}) or {}
    return {}


async def _read_self_id(ws_uri: str, token: str, timeout: float = 10.0) -> str | None:
    if token:
        ws_uri += ("&" if "?" in ws_uri else "?") + "access_token=" + quote(
            token, safe=""
        )

    async with websockets.connect(ws_uri, open_timeout=5) as ws:
        loop = asyncio.get_running_loop()
        deadline = loop.time() + timeout
        while True:
            remaining = deadline - loop.time()
            if remaining <= 0:
                return None
            try:
                raw = await asyncio.wait_for(ws.recv(), timeout=remaining)
            except asyncio.TimeoutError:
                return None
            try:
                data = json.loads(raw)
            except (TypeError, ValueError):
                continue
            if isinstance(data, dict) and data.get("self_id"):
                return str(data["self_id"])


def sync_bot_uin() -> str | None:
    """把 config.yaml 的 bot_uin 同步为 NapCat 当前登录账号。

    Returns:
        当前登录的 QQ 号；连接/解析失败返回 None。
    """
    napcat = _load_napcat_config()
    ws_uri = napcat.get("ws_uri", "ws://localhost:3001")
    token = napcat.get("ws_token", "") or ""

    try:
        self_id = asyncio.run(_read_self_id(ws_uri, token))
    except Exception as e:
        print(f"[boot] 无法连接 NapCat WebSocket ({ws_uri}): {e}")
        print("[boot] 请先启动 NapCat 并完成登录后再启动 bot。")
        print("[boot] 若这是新账号，还需在 onebot11_<QQ号>.json 中启用 3001 端口。")
        return None

    if not self_id:
        print("[boot] 已连接 NapCat，但未获取到登录账号 self_id")
        return None

    text = CONFIG_PATH.read_text(encoding="utf-8")
    new_text, count = re.subn(
        r"(?m)^bot_uin:\s*.*$",
        f"bot_uin: '{self_id}'              # 机器人 QQ 号（启动时自动识别）",
        text,
        count=1,
    )
    if count and new_text != text:
        CONFIG_PATH.write_text(new_text, encoding="utf-8")
        print(f"[boot] 已自动同步 bot_uin = {self_id}")
    else:
        print(f"[boot] 当前登录账号: {self_id}")

    return self_id
