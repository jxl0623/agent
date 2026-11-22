"""
赛博助手 - NcatBot 启动版

- 私聊：仅 owner（OWNER_QQ）可用；调用大模型进行 AI 对话（带上下文记忆），支持 /clear、/help
- 非 owner 私聊：只打印日志，不回复、不触发 LLM
- 群聊：仅打印日志，不回复（避免打扰）

运行方式：python bot_main.py
"""
from ncatbot.app import BotClient
from ncatbot.core import registrar
from ncatbot.event.qq import GroupMessageEvent, PrivateMessageEvent

from src.config import config
from src.llm.client import llm_client
from src.llm.context import conversation_manager
from src.utils.napcat_sync import sync_bot_uin

# 必须在构造 BotClient 之前执行：自动识别当前登录的 QQ 号并写回 config.yaml
if not sync_bot_uin():
    raise SystemExit("[boot] 未连接 NapCat，请先启动 NapCat 并登录后再启动 bot。")

bot = BotClient()

HELP_TEXT = "🤖 可用命令:\n/clear - 清空对话历史\n/help - 显示帮助信息"


@registrar.on_private_message()
async def on_private(event: PrivateMessageEvent):
    """私聊消息：AI 对话"""
    message = (event.raw_message or "").strip()
    if not message:
        return

    user_id = str(event.user_id)

    # owner 白名单：非 owner 私聊只记录日志，不触发 LLM
    if not config.is_owner(user_id):
        print(f"[忽略非 owner 私聊] {user_id}: {message}")
        return

    print(f"[收到私聊] {user_id}: {message}")

    try:
        # 特殊命令
        if message == "/clear":
            conversation_manager.clear_history(user_id)
            await event.api.send_private_plain_text(
                user_id, "好的，我已经忘记之前的对话了~"
            )
            return

        if message in ("/help", "/帮助"):
            await event.api.send_private_plain_text(user_id, HELP_TEXT)
            return

        # 带上下文的 AI 回复
        history = conversation_manager.get_history(user_id)
        reply = await llm_client.chat_with_context(message, history)

        conversation_manager.add_message(user_id, "user", message)
        conversation_manager.add_message(user_id, "assistant", reply)

        # 用底层 API 发纯文本，避免 event.reply() 自带的引用回复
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
    print(f"[收到群聊] 群{event.group_id} - 用户{event.user_id}: {message}")


if __name__ == "__main__":
    print("=" * 60)
    print("🤖 赛博助手启动中...")
    print("=" * 60)
    print("✓ 私聊接入 AI 对话（仅 owner）")
    print("✓ owner 白名单已启用")
    print("✓ 群聊只打印日志，不回复")
    print("=" * 60)
    bot.run()
