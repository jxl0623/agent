"""
赛博助手 - NcatBot 启动版

- 私聊：仅 owner（OWNER_QQ）可用；调用大模型进行 AI 对话（带上下文记忆），支持 /clear、/help、/status
- 非 owner 私聊：只打印日志，不回复、不触发 LLM
- 群聊：仅打印日志，不回复（避免打扰）

运行方式：python bot_main.py
"""
import asyncio

from apscheduler.triggers.cron import CronTrigger

from ncatbot.app import BotClient
from ncatbot.core import registrar
from ncatbot.event.qq import GroupMessageEvent, PrivateMessageEvent

from src.config import config
from src.llm.client import LLMError, llm_client
from src.core.conversation import ConversationService, MAX_INPUT_CHARS
from src.core.memory import DuplicateMessage
from src.core.hybrid_retrieval import HybridRetriever
from src.core.metrics import SHANGHAI, utc_text
from src.core.status import StatusService
from src.core.scheduler import DailyWindow, SchedulerService
from src.core.startup import StartupCompensator
from src.core.self_context import build_context_with_reading_hint
from src.core.self_profile import SelfProfileService
from src.channels.qq_self import NapCatSelfGateway
from src.providers.avatar import fetch_qq_avatar
from src.jobs.self_sync import SelfSyncJob
from src.core.diary_commands import DiaryCommands, is_diary_command
from src.core.qzone_commands import QzoneCommands, is_qzone_command
from src.core.usage import UsageRecorder
from src.core.outbox import OutboxService
from src.core.tooling import build_tool_loop
from src.core.tool_loop import ToolLoopError
from src.core.tool_audit import ToolAuditError
from src.core.news_commands import NEWS_COMMANDS, NewsCommands
from src.jobs.morning import MorningNewsJob
from src.jobs.bedtime import BEDTIME_WINDOW, BedtimeReviewJob
from src.jobs.daily_writing import DailyWritingJob
from src.jobs.reading import ReadingJob
from src.jobs.reading_share import ReadingShareJob
from src.jobs.memory_consolidation import MemoryConsolidationJob
from src.jobs.memory_embedding import MemoryEmbeddingJob
from src.jobs.dreams import DreamJob
from src.jobs.backup import DailyBackupJob
from src.core.dream_commands import DreamCommands, is_dream_command
from src.providers.llm import JsonLLMProvider, OpenAIToolProvider, ToolProviderError
from src.providers.vision import VisionProvider
from src.storage.db import DEFAULT_DB, connect, migrate
from src.utils.logger import logger
from src.utils.napcat_sync import sync_bot_uin

# 必须在构造 BotClient 之前执行：自动识别当前登录的 QQ 号并写回 config.yaml
if not sync_bot_uin():
    raise SystemExit("[boot] 未连接 NapCat，请先启动 NapCat 并登录后再启动 bot。")

bot = BotClient()
conversation_service = None
vision_provider = None
status_service = None
scheduler_service = None
morning_window = DailyWindow(config.morning_start, config.morning_end)
morning_job = None
bedtime_job = None
daily_writing_job = None
reading_job = None
reading_share_job = None
memory_consolidation_job = None
memory_embedding_job = None
memory_retriever = None
dream_job = None
backup_job = None
dream_commands = None
diary_commands = None
qzone_commands = None
self_profile_service = None
self_sync_job = None
self_refresh_tasks = set()
outbox_service = None
news_commands = None
conversation_lock = asyncio.Lock()

HELP_TEXT = f"🤖 可用命令:\n/clear - 清空对话历史\n/help - 显示帮助信息\n/status - 查看消息统计与运行状态\n/news - 触发今日早报（{config.morning_start:%H:%M}–{config.morning_end:%H:%M}）\n/simulate morning - 手动触发早报\n/simulate morning --dry-run - 只验证生成，不发送\n/dream [YYYY-MM-DD] - 查看梦（虚构重组）\n/diary [YYYY-MM-DD] - 查看日记\n/qzone post [--dry-run] [--private|--friends|--public] <正文> - 发 QQ 空间说说（默认仅自己可见）"


@bot.on_startup()
async def on_startup():
    if scheduler_service is None:
        raise RuntimeError("scheduler is not initialized")
    internal_jobs = []
    if daily_writing_job is not None:
        internal_jobs.append(('daily_writing', daily_writing_job))
    if dream_job is not None:
        internal_jobs.append(('daily_dream', dream_job))
    await StartupCompensator(scheduler_service, internal_jobs).run()
    if backup_job is not None:
        current = scheduler_service.clock()
        utc_text(current)
        today = current.astimezone(SHANGHAI).date()
        try:
            await scheduler_service.run_job('daily_backup', backup_job, today, now=current)
        except Exception as exc:
            logger.warning("[每日备份补做失败] error_type={}", type(exc).__name__)
        scheduler_service.add_job(
            'daily_backup', CronTrigger(hour=4, minute=0, timezone=SHANGHAI), backup_job,
        )
    if morning_job is not None:
        async def scheduled_morning(*, now, dry_run):
            await morning_job(now=now, dry_run=dry_run)

        scheduler_service.add_job('morning_news', morning_window.trigger(), scheduled_morning,
                                  window=morning_window)
    if bedtime_job is not None:
        async def scheduled_bedtime(*, now, dry_run):
            await bedtime_job(now=now, dry_run=dry_run)

        scheduler_service.add_job('bedtime_review', BEDTIME_WINDOW.trigger(), scheduled_bedtime,
                                  window=BEDTIME_WINDOW)
    if config.reading_share_enabled and reading_share_job is not None:
        scheduler_service.add_job(
            'reading_share', CronTrigger(hour=config.reading_share_time.hour,
                                         minute=config.reading_share_time.minute, timezone=SHANGHAI),
            reading_share_job,
        )
    if (morning_job is not None or bedtime_job is not None
            or (config.reading_share_enabled and reading_share_job is not None)):
        scheduler_service.scheduler.add_job(outbox_service.flush, 'interval', seconds=30, id='outbox_flush')
    if reading_job is not None and reading_job.enabled:
        scheduler_service.add_job('daily_reading', CronTrigger(hour=21, minute=0, timezone=SHANGHAI), reading_job)
    if dream_job is not None:
        scheduler_service.add_job('daily_dream', CronTrigger(hour=config.daily_dream_time.hour, minute=config.daily_dream_time.minute, timezone=SHANGHAI), dream_job)
    if daily_writing_job is not None:
        scheduler_service.add_job('daily_writing', CronTrigger(hour=config.daily_writing_time.hour, minute=config.daily_writing_time.minute, timezone=SHANGHAI),
                                  daily_writing_job)
    if config.memory_consolidation_enabled and memory_consolidation_job is not None:
        scheduler_service.add_job(
            'memory_consolidation', CronTrigger(hour=config.memory_consolidation_time.hour,
                                              minute=config.memory_consolidation_time.minute, timezone=SHANGHAI),
            memory_consolidation_job,
        )
    if config.memory_embedding_enabled and memory_embedding_job is not None:
        scheduler_service.add_job(
            'memory_embedding', CronTrigger(hour=config.memory_embedding_time.hour,
                                          minute=config.memory_embedding_time.minute, timezone=SHANGHAI),
            memory_embedding_job,
        )
    if self_sync_job is not None:
        scheduler_service.add_job(
            'self_profile_refresh', CronTrigger(hour=4, minute=10, timezone=SHANGHAI), self_sync_job,
        )
    scheduler_service.start(bot)
    if self_profile_service is not None:
        async def refresh_self():
            try:
                await self_profile_service.refresh()
            except Exception as exc:
                logger.warning('[自我资料刷新失败] error_type={}', type(exc).__name__)

        task = asyncio.create_task(refresh_self())
        self_refresh_tasks.add(task)
        task.add_done_callback(self_refresh_tasks.discard)



def _event_text(event) -> str:
    message = getattr(event, "message", None)
    text = getattr(message, "text", None)
    if isinstance(text, str):
        return text.strip()
    return (getattr(event, "raw_message", "") or "").strip()


def _event_images(event) -> tuple:
    message = getattr(event, "message", None)
    filter_image = getattr(message, "filter_image", None)
    if not callable(filter_image):
        return ()
    return tuple(filter_image() or ())


@registrar.on_private_message()
async def on_private(event: PrivateMessageEvent):
    """私聊消息：文本或图片进入 owner 对话；命令和群聊行为保持原样。"""
    message = _event_text(event)
    images = _event_images(event)
    if not message and not images:
        return

    user_id = str(event.user_id)

    # owner 白名单：非 owner 私聊只记录日志，不触发 LLM
    if not config.is_owner(user_id):
        print(f"[忽略非 owner 私聊] {user_id} message_len={len(message)} images={len(images)}")
        return

    channel_message_id = str(getattr(event, "message_id", "") or "").strip()
    if not channel_message_id:
        logger.warning(f"[缺少 message_id] user={user_id}")
        return

    print(f"[收到私聊] {user_id} message_len={len(message)} images={len(images)}")

    try:
        async with conversation_lock:
            if conversation_service is None:
                raise RuntimeError("conversation storage is not initialized")
            if message in {"/help", "/帮助", "/status", "/clear"} | NEWS_COMMANDS or is_dream_command(message) or is_diary_command(message) or is_qzone_command(message):
                if message == "/status" and status_service is None:
                    raise RuntimeError("status storage is not initialized")
                if not conversation_service.apply_command(user_id, message, channel_message_id):
                    return
                if is_qzone_command(message):
                    if qzone_commands is None:
                        raise RuntimeError('qzone commands are not initialized')
                    await event.api.send_private_plain_text(user_id, await qzone_commands.execute(message))
                    return
                if is_diary_command(message):
                    if diary_commands is None:
                        raise RuntimeError('diary commands are not initialized')
                    await event.api.send_private_plain_text(user_id, await diary_commands.execute(message))
                    return
                if is_dream_command(message):
                    if dream_commands is None:
                        raise RuntimeError('dream commands are not initialized')
                    await event.api.send_private_plain_text(user_id, await dream_commands.execute(message))
                    return
                if message in NEWS_COMMANDS:
                    if news_commands is None:
                        raise RuntimeError("news commands are not initialized")
                    reply = await news_commands.execute(message)
                    if reply is not None:
                        await event.api.send_private_plain_text(user_id, reply)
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
                if images:
                    if vision_provider is None:
                        raise RuntimeError("vision provider is not initialized")
                    reply = await conversation_service.reply_with_media(
                        event,
                        user_id,
                        channel_message_id,
                        vision_provider=vision_provider,
                        allowed_local_roots=config.media_allowed_roots,
                        media_daily_limit=config.media_daily_limit,
                    )
                else:
                    reply = await conversation_service.reply(user_id, message, channel_message_id)
            except DuplicateMessage:
                logger.debug(f"[重复消息] user={user_id}")
                return
            except (LLMError, ToolProviderError, ToolLoopError, ToolAuditError) as exc:
                logger.warning("[LLM 失败] user={} error_type={}", user_id, type(exc).__name__)
                await event.api.send_private_plain_text(user_id, "抱歉，我现在有点累，稍后再聊吧~")
                return
            await event.api.send_private_plain_text(user_id, reply)

    except Exception as e:
        print(f"[私聊处理出错] {user_id}: {type(e).__name__}")
        if message == "/simulate morning --dry-run" or is_dream_command(message):
            raise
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


async def send_proactive(user_id: str, text: str):
    if not config.is_owner(user_id):
        raise ValueError("proactive recipient must be owner")
    await bot.api.qq.send_private_plain_text(user_id, text)

def scheduled_status() -> str:
    if scheduler_service is None or not scheduler_service.scheduler.running:
        return "业务调度：未启用\noutbox：未启用"
    morning = scheduler_service.scheduler.get_job('morning_news')
    bedtime = scheduler_service.scheduler.get_job('bedtime_review')
    writing = scheduler_service.scheduler.get_job('daily_writing')
    reading = scheduler_service.scheduler.get_job('daily_reading')
    reading_share = scheduler_service.scheduler.get_job('reading_share')
    dream = scheduler_service.scheduler.get_job('daily_dream')
    backup = scheduler_service.scheduler.get_job('daily_backup')
    consolidation = scheduler_service.scheduler.get_job('memory_consolidation')
    embedding = scheduler_service.scheduler.get_job('memory_embedding')
    worker = scheduler_service.scheduler.get_job('outbox_flush')
    lines = [f"业务调度：{'已启用' if morning or bedtime or writing or reading or reading_share or dream or backup or consolidation or embedding else '未启用'}",
             f"outbox：{'已启用' if worker else '未启用'}"]
    if morning is not None and morning.next_run_time is not None:
        lines.append('下次早报：' + morning.next_run_time.astimezone(SHANGHAI).strftime('%Y-%m-%d %H:%M:%S')
                     + '（Asia/Shanghai）')
    if bedtime is not None and bedtime.next_run_time is not None:
        lines.append('下次回顾：' + bedtime.next_run_time.astimezone(SHANGHAI).strftime('%Y-%m-%d %H:%M:%S')
                     + '（Asia/Shanghai）')
    if reading is not None and reading.next_run_time is not None:
        lines.append('下次阅读：' + reading.next_run_time.astimezone(SHANGHAI).strftime('%Y-%m-%d %H:%M:%S')
                     + '（Asia/Shanghai）')
    if reading_share is not None and reading_share.next_run_time is not None:
        lines.append('下次阅读分享：' + reading_share.next_run_time.astimezone(SHANGHAI).strftime('%Y-%m-%d %H:%M:%S')
                     + '（Asia/Shanghai）')
    if writing is not None and writing.next_run_time is not None:
        lines.append('下次日记/日总结：' + writing.next_run_time.astimezone(SHANGHAI).strftime('%Y-%m-%d %H:%M:%S')
                     + '（Asia/Shanghai）')
    if dream is not None and dream.next_run_time is not None:
        lines.append('下次梦境：' + dream.next_run_time.astimezone(SHANGHAI).strftime('%Y-%m-%d %H:%M:%S')
                     + '（Asia/Shanghai）')
    if backup is not None and backup.next_run_time is not None:
        lines.append('下次备份：' + backup.next_run_time.astimezone(SHANGHAI).strftime('%Y-%m-%d %H:%M:%S')
                     + '（Asia/Shanghai）')
    if consolidation is not None and consolidation.next_run_time is not None:
        lines.append('下次记忆整理：' + consolidation.next_run_time.astimezone(SHANGHAI).strftime('%Y-%m-%d %H:%M:%S')
                     + '（Asia/Shanghai）')
    if embedding is not None and embedding.next_run_time is not None:
        lines.append('下次记忆向量回填：' + embedding.next_run_time.astimezone(SHANGHAI).strftime('%Y-%m-%d %H:%M:%S')
                     + '（Asia/Shanghai）')
    return '\n'.join(lines)


if __name__ == "__main__":
    con = connect(DEFAULT_DB)
    try:
        migrate(con)
    finally:
        con.close()
    usage_recorder = UsageRecorder(DEFAULT_DB)
    llm_client.usage = usage_recorder
    vision_provider = VisionProvider(llm_client.client, config.openai.model, usage=usage_recorder)
    gateway = NapCatSelfGateway(lambda action, params: bot.api.qq._api.call(action, params))
    qzone_commands = QzoneCommands(gateway)
    self_profile_service = SelfProfileService(
        DEFAULT_DB, config.owner_qq, gateway, fetch_qq_avatar, vision_provider=vision_provider,
    )
    self_sync_job = SelfSyncJob(self_profile_service)
    diary_commands = DiaryCommands(DEFAULT_DB, config.owner_qq)
    status_service = StatusService(DEFAULT_DB, runtime_status=scheduled_status)
    scheduler_service = SchedulerService(DEFAULT_DB)
    outbox_service = OutboxService(DEFAULT_DB, send_proactive, policy=config.outbox)
    json_llm = JsonLLMProvider(llm_client.client.with_options(timeout=30), config.openai.model, usage=usage_recorder)
    memory_consolidation_job = MemoryConsolidationJob(
        DEFAULT_DB, config.owner_qq, json_llm, consolidation_time=config.memory_consolidation_time,
    )
    if config.memory_embedding_enabled or (config.memory_retrieval_enabled and config.memory_retrieval_mode != 'fts'):
        from src.core.embedding_service import EmbeddingService
        from src.providers.embeddings import LocalBGEEmbeddingProvider

        embedding_service = EmbeddingService(
            DEFAULT_DB, LocalBGEEmbeddingProvider(config.embedding_model_path),
        )
    if config.memory_embedding_enabled:
        memory_embedding_job = MemoryEmbeddingJob(DEFAULT_DB, config.owner_qq, embedding_service)
    if config.memory_retrieval_enabled:
        retriever_embedder = None if config.memory_retrieval_mode == 'fts' else embedding_service
        memory_retriever = HybridRetriever(DEFAULT_DB, retriever_embedder, mode=config.memory_retrieval_mode)
    tool_provider = OpenAIToolProvider(llm_client.client, config.openai.model, usage=usage_recorder)
    tool_loop = build_tool_loop(
        DEFAULT_DB, outbox=outbox_service, json_llm=json_llm, provider=tool_provider,
        memory_retriever=memory_retriever,
    )
    conversation_service = ConversationService(
        DEFAULT_DB, llm_client, config.conversation.max_history_turns,
        tool_loop=tool_loop, tool_system_prompt=llm_client.build_system_prompt(tool_mode=True),
        context_provider=lambda user_id, now: build_context_with_reading_hint(DEFAULT_DB, user_id, now),
        hybrid_retriever=memory_retriever,
    )
    morning_job = MorningNewsJob(DEFAULT_DB, config.owner_qq, json_llm, outbox_service, window=morning_window)
    bedtime_job = BedtimeReviewJob(DEFAULT_DB, config.owner_qq, json_llm, outbox_service)
    reading_job = ReadingJob(DEFAULT_DB, config.owner_qq, json_llm, enabled=config.reading_enabled)
    reading_share_job = ReadingShareJob(
        DEFAULT_DB, config.owner_qq, json_llm, outbox_service, enabled=config.reading_share_enabled,
    )
    daily_writing_job = DailyWritingJob(DEFAULT_DB, config.owner_qq, json_llm, writing_time=config.daily_writing_time)
    dream_job = DreamJob(DEFAULT_DB, config.owner_qq, json_llm)
    backup_job = DailyBackupJob(DEFAULT_DB)
    dream_commands = DreamCommands(DEFAULT_DB, config.owner_qq)
    news_commands = NewsCommands(scheduler_service, morning_job, window=morning_window)
    print("=" * 60)
    print("🤖 赛博助手启动中...")
    print("=" * 60)
    print("✓ 私聊接入 AI 对话（仅 owner）")
    print("✓ owner 白名单已启用")
    print("✓ 群聊只打印日志，不回复")
    print("=" * 60)
    bot.run()
