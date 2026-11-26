"""
赛博助手 - NcatBot 启动版

- 私聊：仅 owner（OWNER_QQ）可用；调用大模型进行 AI 对话（带上下文记忆），支持 /clear、/help、/status
- 非 owner 私聊：只打印日志，不回复、不触发 LLM
- 群聊：仅打印日志，不回复（避免打扰）

运行方式：python bot_main.py
"""
import asyncio

from ncatbot.app import BotClient
from ncatbot.core import registrar
from ncatbot.event.qq import GroupMessageEvent, PrivateMessageEvent

from src.config import config
from src.llm.client import LLMError, llm_client
from src.core.conversation import ConversationService, MAX_INPUT_CHARS
from src.core.memory import DuplicateMessage
from src.core.status import StatusService
from src.core.scheduler import SchedulerService
from src.storage.db import DEFAULT_DB, connect, migrate
from src.utils.logger import logger
from src.utils.napcat_sync import sync_bot_uin

# 必须在构造 BotClient 之前执行：自动识别当前登录的 QQ 号并写回 config.yaml
if not sync_bot_uin():
    raise SystemExit("[boot] 未连接 NapCat，请先启动 NapCat 并登录后再启动 bot。")

bot = BotClient()
conversation_service = None
status_service = None
scheduler_service = None
conversation_lock = asyncio.Lock()

HELP_TEXT = "🤖 可用命令:\n/clear - 清空对话历史\n/help - 显示帮助信息\n/status - 查看消息统计与运行状态"


@bot.on_startup()
async def on_startup():
    if scheduler_service is None:
        raise RuntimeError("scheduler is not initialized")
    scheduler_service.start(bot)


@registrar.on_private_message()
async def on_private(event: PrivateMessageEvent):
    """私聊消息：AI 对话"""
    message = (event.raw_message or "").strip()
    if not message:
        return

    user_id = str(event.user_id)

    # owner 白名单：非 owner 私聊只记录日志，不触发 LLM
    if not config.is_owner(user_id):
        print(f"[忽略非 owner 私聊] {user_id} message_len={len(message)}")
        return

    channel_message_id = str(getattr(event, "message_id", "") or "").strip()
    if not channel_message_id:
        logger.warning(f"[缺少 message_id] user={user_id}")
        return

    print(f"[收到私聊] {user_id} message_len={len(message)}")

    try:
        async with conversation_lock:
            if conversation_service is None:
                raise RuntimeError("conversation storage is not initialized")
            if message in {"/help", "/帮助", "/status", "/clear"}:
                if message == "/status" and status_service is None:
                    raise RuntimeError("status storage is not initialized")
                if not conversation_service.apply_command(user_id, message, channel_message_id):
                    return
                if message in {"/help", "/帮助"}:
                    reply = HELP_TEXT
                elif message == "/status":
                    reply = status_service.render(user_id)
                else:
                    reply = "好的，我已经清空当前对话上下文了，历史记录仍保存在本地。"
                await event.api.send_private_plain_text(user_id, reply)
                return
            if len(message) > MAX_INPUT_CHARS:
                await event.api.send_private_plain_text(user_id, "消息太长了，请控制在 4000 字以内。")
                return
            try:
                reply = await conversation_service.reply(user_id, message, channel_message_id)
            except DuplicateMessage:
                logger.debug(f"[重复消息] user={user_id}")
                return
            except LLMError:
                logger.warning(f"[LLM 失败] user={user_id} message_len={len(message)}")
                await event.api.send_private_plain_text(user_id, "抱歉，我现在有点累，稍后再聊吧~")
                return
            await event.api.send_private_plain_text(user_id, reply)

    except Exception as e:
        print(f"[私聊处理出错] {user_id}: {e}")
        try:
            await event.api.send_private_plain_text(
                user_id, "抱歉，我好像出了点小问题...稍后再试试吧"
            )
        except Exception:
            pass


@registrar.on_group_message()
async def on_group(event: GroupMessageEvent):
    """群聊消息：打印日志，不回复（避免打扰）"""
    message = (event.raw_message or "").strip()
    print(f"[收到群聊] 群{event.group_id} - 用户{event.user_id} message_len={len(message)}")


if __name__ == "__main__":
    con = connect(DEFAULT_DB)
    try:
        migrate(con)
    finally:
        con.close()
    conversation_service = ConversationService(DEFAULT_DB, llm_client, config.conversation.max_history_turns)
    status_service = StatusService(DEFAULT_DB)
    scheduler_service = SchedulerService(DEFAULT_DB)
    print("=" * 60)
    print("🤖 赛博助手启动中...")
    print("=" * 60)
    print("✓ 私聊接入 AI 对话（仅 owner）")
    print("✓ owner 白名单已启用")
    print("✓ 群聊只打印日志，不回复")
    print("=" * 60)
    bot.run()
