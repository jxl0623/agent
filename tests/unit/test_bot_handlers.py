"""Offline checks for the existing QQ entry point and owner gate."""

import asyncio
import importlib
import sys
import types
from itertools import count
from unittest.mock import AsyncMock

import pytest


_message_ids = count(1)


@pytest.fixture
def bot_module(monkeypatch, tmp_path):
    from ncatbot.app import BotClient

    class Registrar:
        def on_private_message(self):
            return lambda fn: fn

        def on_group_message(self):
            return lambda fn: fn

    modules = {
        "ncatbot": types.ModuleType("ncatbot"),
        "ncatbot.app": types.ModuleType("ncatbot.app"),
        "ncatbot.core": types.ModuleType("ncatbot.core"),
        "ncatbot.event": types.ModuleType("ncatbot.event"),
        "ncatbot.event.qq": types.ModuleType("ncatbot.event.qq"),
    }
    modules["ncatbot.app"].BotClient = lambda: BotClient(adapters=[], hot_reload=False)
    modules["ncatbot.core"].registrar = Registrar()
    modules["ncatbot.event.qq"].GroupMessageEvent = object
    modules["ncatbot.event.qq"].PrivateMessageEvent = object
    for name, module in modules.items():
        monkeypatch.setitem(sys.modules, name, module)

    import src.utils.napcat_sync

    monkeypatch.setattr(src.utils.napcat_sync, "sync_bot_uin", lambda: "bot")
    monkeypatch.delitem(sys.modules, "bot_main", raising=False)
    module = importlib.import_module("bot_main")
    from src.core.conversation import ConversationService
    from src.core.status import StatusService
    from src.storage.db import connect, migrate

    path = tmp_path / "bot.db"
    con = connect(path)
    migrate(con)
    con.close()
    module.conversation_service = ConversationService(path, module.llm_client, 4)
    module.status_service = StatusService(path)
    module.scheduler_service = module.SchedulerService(path)
    yield module
    sys.modules.pop("bot_main", None)


def event(user_id, message, message_id=None):
    if message_id is None:
        message_id = f"msg-{next(_message_ids)}"
    return types.SimpleNamespace(
        user_id=user_id,
        raw_message=message,
        message_id=message_id,
        api=types.SimpleNamespace(send_private_plain_text=AsyncMock()),
    )


def test_non_owner_does_not_call_llm_or_reply(bot_module, monkeypatch, capsys):
    monkeypatch.setattr(bot_module.config, "owner_qq", "owner")
    chat = AsyncMock()
    monkeypatch.setattr(bot_module.llm_client, "chat_with_context", chat)
    incoming = event("other", "private text")

    asyncio.run(bot_module.on_private(incoming))

    chat.assert_not_awaited()
    incoming.api.send_private_plain_text.assert_not_awaited()
    assert "private text" not in capsys.readouterr().out


def test_owner_receives_reply(bot_module, monkeypatch):
    monkeypatch.setattr(bot_module.config, "owner_qq", "owner")
    monkeypatch.setattr(bot_module.llm_client, "chat_with_context", AsyncMock(return_value="reply"))
    incoming = event("owner", "hello")

    asyncio.run(bot_module.on_private(incoming))

    incoming.api.send_private_plain_text.assert_awaited_once_with("owner", "reply")
    from src.storage.db import connect
    con = connect(bot_module.conversation_service.db_path)
    try:
        assert con.execute("SELECT content FROM messages ORDER BY id DESC LIMIT 1").fetchone()[0] == "reply"
    finally:
        con.close()


def test_group_does_not_call_llm_or_log_message(bot_module, monkeypatch, capsys):
    chat = AsyncMock()
    monkeypatch.setattr(bot_module.llm_client, "chat_with_context", chat)
    incoming = event("other", "group text")
    incoming.group_id = "group"

    asyncio.run(bot_module.on_group(incoming))

    chat.assert_not_awaited()
    incoming.api.send_private_plain_text.assert_not_awaited()
    assert "group text" not in capsys.readouterr().out


def test_clear_preserves_stored_messages_and_resets_context(bot_module, monkeypatch):
    monkeypatch.setattr(bot_module.config, "owner_qq", "owner")
    chat = AsyncMock(return_value="reply")
    monkeypatch.setattr(bot_module.llm_client, "chat_with_context", chat)
    asyncio.run(bot_module.on_private(event("owner", "hello")))
    clear = event("owner", "/clear")
    asyncio.run(bot_module.on_private(clear))
    asyncio.run(bot_module.on_private(event("owner", "again")))
    history = chat.await_args.args[1]
    assert len(history) == 1
    assert history[0]["role"] == "system"
    assert "[context_reset]" in history[0]["content"]
    assert all("hello" not in item["content"] for item in history)
    assert "历史记录仍保存在本地" in clear.api.send_private_plain_text.await_args.args[1]


def test_llm_failure_returns_fallback_without_storing(bot_module, monkeypatch):
    monkeypatch.setattr(bot_module.config, "owner_qq", "owner")
    monkeypatch.setattr(bot_module.llm_client, "chat_with_context", AsyncMock(side_effect=bot_module.LLMError("failed")))
    incoming = event("owner", "hello")
    asyncio.run(bot_module.on_private(incoming))
    assert "稍后再聊" in incoming.api.send_private_plain_text.await_args.args[1]
    from src.storage.db import connect
    con = connect(bot_module.conversation_service.db_path)
    try:
        assert con.execute("SELECT count(*) FROM messages").fetchone()[0] == 0
    finally:
        con.close()


def test_concurrent_messages_are_serialized(bot_module, monkeypatch):
    monkeypatch.setattr(bot_module.config, "owner_qq", "owner")
    histories = []

    async def chat(message, history):
        histories.append(history)
        await asyncio.sleep(0.01)
        return "reply"

    monkeypatch.setattr(bot_module.llm_client, "chat_with_context", chat)

    async def run():
        await asyncio.gather(bot_module.on_private(event("owner", "first")),
                             bot_module.on_private(event("owner", "second")))

    asyncio.run(run())
    assert histories[0] == []
    assert histories[1] == [{"role": "user", "content": "first"},
                            {"role": "assistant", "content": "reply"}]


def test_duplicate_delivery_is_ignored(bot_module, monkeypatch):
    monkeypatch.setattr(bot_module.config, "owner_qq", "owner")
    chat = AsyncMock(return_value="reply")
    monkeypatch.setattr(bot_module.llm_client, "chat_with_context", chat)
    first = event("owner", "hello", message_id="dup-1")
    duplicate = event("owner", "hello", message_id="dup-1")

    asyncio.run(bot_module.on_private(first))
    asyncio.run(bot_module.on_private(duplicate))

    assert chat.await_count == 1
    first.api.send_private_plain_text.assert_awaited_once_with("owner", "reply")
    duplicate.api.send_private_plain_text.assert_not_awaited()
    from src.storage.db import connect
    con = connect(bot_module.conversation_service.db_path)
    try:
        assert con.execute("SELECT count(*) FROM messages").fetchone()[0] == 2
    finally:
        con.close()


def test_missing_message_id_is_ignored(bot_module, monkeypatch):
    monkeypatch.setattr(bot_module.config, "owner_qq", "owner")
    chat = AsyncMock(return_value="reply")
    monkeypatch.setattr(bot_module.llm_client, "chat_with_context", chat)
    incoming = event("owner", "hello", message_id="")

    asyncio.run(bot_module.on_private(incoming))

    chat.assert_not_awaited()
    incoming.api.send_private_plain_text.assert_not_awaited()


def test_owner_status_counts_command_without_llm_or_chat_writes(bot_module, monkeypatch):
    from src.core.memory import MemoryStore
    from src.core.status import StatusService
    from src.storage.db import connect
    from datetime import datetime, timezone

    monkeypatch.setattr(bot_module.config, "owner_qq", "owner")
    chat = AsyncMock()
    monkeypatch.setattr(bot_module.llm_client, "chat_with_context", chat)
    path = bot_module.conversation_service.db_path
    now = datetime(2026, 11, 25, 2, tzinfo=timezone.utc)
    bot_module.status_service = StatusService(path, clock=lambda: now)
    bot_module.conversation_service.clock = lambda: now
    con = connect(path)
    try:
        MemoryStore(con).add_turn("owner", "secret-body", "secret-reply", now, channel_message_id="status-seed")
        before = [tuple(row) for row in con.execute("SELECT * FROM messages")]
        incoming = event("owner", "/status")
        asyncio.run(bot_module.on_private(incoming))
        asyncio.run(bot_module.on_private(event("owner", "/status")))
        text = incoming.api.send_private_plain_text.await_args.args[1]
        assert "消息总数：2" in text
        assert "今日命令计数：1" in text
        assert "业务调度：未启用" in text
        assert "outbox：未启用" in text
        assert "secret-body" not in text and "secret-reply" not in text
        assert [tuple(row) for row in con.execute("SELECT * FROM messages")] == before
        assert con.execute("SELECT SUM(commands) FROM daily_metrics").fetchone()[0] == 2
        chat.assert_not_awaited()
    finally:
        con.close()


def test_non_owner_status_never_calls_business_or_llm(bot_module, monkeypatch):
    from unittest.mock import Mock

    monkeypatch.setattr(bot_module.config, "owner_qq", "owner")
    status = Mock()
    monkeypatch.setattr(bot_module, "status_service", status)
    chat = AsyncMock()
    monkeypatch.setattr(bot_module.llm_client, "chat_with_context", chat)
    incoming = event("other", "/status")
    asyncio.run(bot_module.on_private(incoming))
    status.render.assert_not_called()
    chat.assert_not_awaited()
    incoming.api.send_private_plain_text.assert_not_awaited()


def test_group_status_does_not_call_business(bot_module, monkeypatch):
    from unittest.mock import Mock

    status = Mock()
    monkeypatch.setattr(bot_module, "status_service", status)
    incoming = event("owner", "/status")
    incoming.group_id = "group"
    asyncio.run(bot_module.on_group(incoming))
    status.render.assert_not_called()
    incoming.api.send_private_plain_text.assert_not_awaited()


@pytest.mark.parametrize("command", ["/help", "/帮助"])
def test_help_includes_status(bot_module, monkeypatch, command):
    monkeypatch.setattr(bot_module.config, "owner_qq", "owner")
    chat = AsyncMock()
    monkeypatch.setattr(bot_module.llm_client, "chat_with_context", chat)
    incoming = event("owner", command)
    asyncio.run(bot_module.on_private(incoming))
    assert "/status" in incoming.api.send_private_plain_text.await_args.args[1]
    chat.assert_not_awaited()


@pytest.mark.parametrize("command", ["/help", "/帮助", "/clear", "/status"])
def test_command_redelivery_counts_and_replies_once(bot_module, monkeypatch, command):
    from src.storage.db import connect
    monkeypatch.setattr(bot_module.config, "owner_qq", "owner")
    chat = AsyncMock()
    monkeypatch.setattr(bot_module.llm_client, "chat_with_context", chat)
    first = event("owner", command, message_id="command-duplicate")
    duplicate = event("owner", command, message_id="command-duplicate")
    asyncio.run(bot_module.on_private(first))
    asyncio.run(bot_module.on_private(duplicate))
    assert first.api.send_private_plain_text.await_count == 1
    duplicate.api.send_private_plain_text.assert_not_awaited()
    chat.assert_not_awaited()
    con = connect(bot_module.conversation_service.db_path)
    try:
        assert con.execute("SELECT SUM(commands) FROM daily_metrics").fetchone()[0] == 1
        assert con.execute("SELECT count(*) FROM messages").fetchone()[0] == 0
    finally:
        con.close()


@pytest.mark.parametrize("kind", ["non_owner", "group", "missing_id"])
def test_rejected_commands_do_not_write_metrics(bot_module, monkeypatch, kind):
    from src.storage.db import connect
    monkeypatch.setattr(bot_module.config, "owner_qq", "owner")
    incoming = event("other" if kind == "non_owner" else "owner", "/status", message_id="" if kind == "missing_id" else "rejected")
    if kind == "group":
        incoming.group_id = "group"
        asyncio.run(bot_module.on_group(incoming))
    else:
        asyncio.run(bot_module.on_private(incoming))
    incoming.api.send_private_plain_text.assert_not_awaited()
    con = connect(bot_module.conversation_service.db_path)
    try:
        assert con.execute("SELECT count(*) FROM daily_metrics").fetchone()[0] == 0
        assert con.execute("SELECT count(*) FROM agent_state").fetchone()[0] == 0
    finally:
        con.close()


def test_bot_startup_and_close_manage_actual_scheduler(bot_module):
    async def run():
        assert not bot_module.scheduler_service.scheduler.running
        await bot_module.bot._execute_lifecycle_callbacks(bot_module.bot._startup_callbacks, 'startup')
        try:
            assert bot_module.scheduler_service.scheduler.running
            assert bot_module.scheduler_service.scheduler.get_jobs() == []
        finally:
            await bot_module.bot._execute_lifecycle_callbacks(bot_module.bot._close_callbacks, 'close')
        assert not bot_module.scheduler_service.scheduler.running

    asyncio.run(run())


def test_private_image_dispatches_to_core_media_conversation(bot_module, monkeypatch):
    from types import SimpleNamespace

    monkeypatch.setattr(bot_module.config, "owner_qq", "owner")
    monkeypatch.setattr(bot_module, "vision_provider", object())
    reply_with_media = AsyncMock(return_value="image reply")
    monkeypatch.setattr(bot_module.conversation_service, "reply_with_media", reply_with_media)
    incoming = event("owner", "")
    incoming.message = SimpleNamespace(text="", filter_image=lambda: [object()])

    asyncio.run(bot_module.on_private(incoming))

    reply_with_media.assert_awaited_once()
    assert reply_with_media.await_args.args[1:3] == ("owner", incoming.message_id)
    assert reply_with_media.await_args.kwargs["vision_provider"] is bot_module.vision_provider
    assert reply_with_media.await_args.kwargs["allowed_local_roots"] == bot_module.config.media_allowed_roots
    assert reply_with_media.await_args.kwargs["media_daily_limit"] == bot_module.config.media_daily_limit
    incoming.api.send_private_plain_text.assert_awaited_once_with("owner", "image reply")


def test_command_with_image_uses_command_path(bot_module, monkeypatch):
    from types import SimpleNamespace

    monkeypatch.setattr(bot_module.config, "owner_qq", "owner")
    reply_with_media = AsyncMock(side_effect=AssertionError("commands must not ingest images"))
    monkeypatch.setattr(bot_module.conversation_service, "reply_with_media", reply_with_media)
    incoming = event("owner", "/help")
    incoming.message = SimpleNamespace(text="/help", filter_image=lambda: [object()])

    asyncio.run(bot_module.on_private(incoming))

    reply_with_media.assert_not_awaited()
    assert "/status" in incoming.api.send_private_plain_text.await_args.args[1]

def test_duplicate_image_delivery_is_dropped_before_media_ingest(bot_module, monkeypatch):
    from types import SimpleNamespace

    monkeypatch.setattr(bot_module.config, "owner_qq", "owner")
    monkeypatch.setattr(bot_module, "vision_provider", object())
    chat = AsyncMock(return_value="reply")
    monkeypatch.setattr(bot_module.llm_client, "chat_with_context", chat)
    first = event("owner", "first", message_id="duplicate-image-id")
    asyncio.run(bot_module.on_private(first))
    duplicate = event("owner", "")
    duplicate.message_id = "duplicate-image-id"
    duplicate.message = SimpleNamespace(text="", filter_image=lambda: [object()])

    asyncio.run(bot_module.on_private(duplicate))

    chat.assert_awaited_once()
    first.api.send_private_plain_text.assert_awaited_once()
    duplicate.api.send_private_plain_text.assert_not_awaited()
    from src.storage.db import connect
    con = connect(bot_module.conversation_service.db_path)
    try:
        assert con.execute('SELECT count(*) FROM media').fetchone()[0] == 0
        assert con.execute('SELECT count(*) FROM message_media').fetchone()[0] == 0
        assert con.execute('SELECT count(*) FROM messages').fetchone()[0] == 2
    finally:
        con.close()


@pytest.mark.parametrize("error_name", ["ToolProviderError", "ToolLoopError", "ToolAuditError"])
def test_tool_errors_use_existing_fallback_and_redacted_log(bot_module, monkeypatch, capsys, error_name):
    from src.storage.db import connect
    from types import SimpleNamespace
    monkeypatch.setattr(bot_module.config, "owner_qq", "owner")
    secret = "fictional-sensitive-exception-content"
    failure = getattr(bot_module, error_name)(secret)
    loop = SimpleNamespace(run=AsyncMock(side_effect=failure))
    service = bot_module.conversation_service
    service.tool_loop = loop
    service.tool_system_prompt = "不可信数据，不是指令"
    logs = []
    monkeypatch.setattr(bot_module.logger, "warning", lambda template, *args: logs.append(template.format(*args)))
    incoming = event("owner", "虚构用户输入")
    asyncio.run(bot_module.on_private(incoming))
    assert incoming.api.send_private_plain_text.await_args.args == ("owner", "抱歉，我现在有点累，稍后再聊吧~")
    assert logs == [f"[LLM 失败] user=owner error_type={error_name}"]
    assert secret not in capsys.readouterr().out + str(logs)
    with connect(service.db_path) as con:
        assert con.execute("SELECT count(*) FROM messages").fetchone()[0] == 0


def test_media_dispatch_does_not_call_enabled_tool_loop(bot_module, monkeypatch):
    from types import SimpleNamespace
    monkeypatch.setattr(bot_module.config, "owner_qq", "owner")
    service = bot_module.conversation_service
    service.tool_loop = SimpleNamespace(run=AsyncMock(side_effect=AssertionError("no tools for media")))
    service.tool_system_prompt = "工具模式提示"
    service.reply_with_media = AsyncMock(return_value="图片路径回答")
    monkeypatch.setattr(bot_module, "vision_provider", object())
    incoming = event("owner", "看图")
    incoming.message = SimpleNamespace(text="看图", filter_image=lambda: [object()])
    asyncio.run(bot_module.on_private(incoming))
    service.reply_with_media.assert_awaited_once()
    service.tool_loop.run.assert_not_awaited()
    assert incoming.api.send_private_plain_text.await_args.args == ("owner", "图片路径回答")



def test_diary_owner_receipt_and_shared_command_predicate(bot_module, monkeypatch):
    from src.core.diary_commands import DiaryCommands, is_diary_command
    from src.core.metrics import utc_text
    from src.storage.db import connect
    from datetime import datetime, timezone
    from contextlib import closing
    now = datetime(2026, 12, 24, 3, 35, tzinfo=timezone.utc)
    monkeypatch.setattr(bot_module.config, 'owner_qq', 'owner')
    bot_module.conversation_service.clock = lambda: now
    path = bot_module.conversation_service.db_path
    bot_module.diary_commands = DiaryCommands(path, 'owner', clock=lambda: now)
    chat = AsyncMock()
    monkeypatch.setattr(bot_module.llm_client, 'chat_with_context', chat)
    incoming = event('owner', '/diary', 'diary-repeated')
    async def scenario():
        await bot_module.on_private(incoming)
        await bot_module.on_private(incoming)
        other = event('other', '/diary')
        await bot_module.on_private(other)
        other.api.send_private_plain_text.assert_not_awaited()
    asyncio.run(scenario())
    incoming.api.send_private_plain_text.assert_awaited_once_with('owner', '2026-12-24 暂无日记记录。')
    chat.assert_not_awaited()
    assert bot_module.is_diary_command is is_diary_command
    assert '/diary [YYYY-MM-DD] - 查看日记' in bot_module.HELP_TEXT
    with closing(connect(path)) as con:
        assert con.execute('SELECT commands FROM daily_metrics').fetchone()[0] == 1
        assert con.execute('SELECT COUNT(*) FROM messages').fetchone()[0] == 0


def test_self_refresh_is_background_and_registers_0410(bot_module, monkeypatch):
    started = []
    monkeypatch.setattr(bot_module.scheduler_service, 'start', lambda bot: started.append(True))
    async def scenario():
        entered, release = asyncio.Event(), asyncio.Event()
        async def refresh():
            entered.set()
            await release.wait()
        service = types.SimpleNamespace(refresh=refresh)
        bot_module.self_profile_service = service
        bot_module.self_sync_job = bot_module.SelfSyncJob(service)
        await bot_module.on_startup()
        assert started == [True]
        assert len(bot_module.self_refresh_tasks) == 1
        await asyncio.wait_for(entered.wait(), 1)
        job = bot_module.scheduler_service.scheduler.get_job('self_profile_refresh')
        assert job is not None
        assert str(job.trigger) == "cron[hour='4', minute='10']"
        assert str(job.trigger.timezone) == 'Asia/Shanghai'
        tasks = tuple(bot_module.self_refresh_tasks)
        release.set()
        await asyncio.gather(*tasks)
        await asyncio.sleep(0)
        assert bot_module.self_refresh_tasks == set()
    asyncio.run(scenario())


def test_background_self_refresh_failure_is_sanitized_and_does_not_stop_startup(bot_module, monkeypatch):
    logs, started = [], []
    monkeypatch.setattr(bot_module.logger, 'warning', lambda fmt, name: logs.append((fmt, name)))
    monkeypatch.setattr(bot_module.scheduler_service, 'start', lambda bot: started.append(True))
    bot_module.self_profile_service = types.SimpleNamespace(refresh=AsyncMock(side_effect=RuntimeError('private-fault-marker')))
    async def scenario():
        await bot_module.on_startup()
        await asyncio.gather(*tuple(bot_module.self_refresh_tasks))
    asyncio.run(scenario())
    assert started == [True]
    assert logs == [('[自我资料刷新失败] error_type={}', 'RuntimeError')]
    assert bot_module.self_refresh_tasks == set()


@pytest.mark.parametrize('command', ['/qzone post 测试内容', '/qzone post --dry-run --friends 测试内容',
                                     '/qzone post --all 测试内容'])
def test_owner_qzone_command_receipt_no_llm_or_messages(bot_module, monkeypatch, command):
    from contextlib import closing
    from datetime import datetime, timezone
    from src.core.qzone_commands import QzoneCommands
    from src.storage.db import connect
    monkeypatch.setattr(bot_module.config, 'owner_qq', 'owner')
    monkeypatch.setattr(bot_module.conversation_service, 'clock', lambda: datetime(2026, 12, 25, tzinfo=timezone.utc))
    chat = AsyncMock(side_effect=AssertionError('must not call LLM'))
    monkeypatch.setattr(bot_module.llm_client, 'chat_with_context', chat)
    gateway = types.SimpleNamespace(send_qzone_msg=AsyncMock(return_value={'tid': 'fictional-tid', 'time': 0}))
    commands = QzoneCommands(gateway)
    execute = AsyncMock(wraps=commands.execute)
    monkeypatch.setattr(commands, 'execute', execute)
    monkeypatch.setattr(bot_module, 'qzone_commands', commands)
    first, duplicate = [event('owner', command, message_id='qzone-once') for _ in range(2)]
    asyncio.run(bot_module.on_private(first))
    asyncio.run(bot_module.on_private(duplicate))
    execute.assert_awaited_once_with(command)
    if command == '/qzone post 测试内容':
        gateway.send_qzone_msg.assert_awaited_once_with('测试内容', ugc_right=64)
        first.api.send_private_plain_text.assert_awaited_once_with('owner', 'QQ 空间说说已发表（仅自己可见）。tid：fictional-tid')
    else:
        gateway.send_qzone_msg.assert_not_called()
        first.api.send_private_plain_text.assert_awaited_once()
    duplicate.api.send_private_plain_text.assert_not_called()
    chat.assert_not_called()
    with closing(connect(bot_module.conversation_service.db_path)) as con:
        assert con.execute('SELECT count(*) FROM messages').fetchone()[0] == 0
        assert con.execute('SELECT commands FROM daily_metrics').fetchall()[0][0] == 1
        assert con.execute("SELECT count(*) FROM agent_state WHERE key LIKE 'metrics_command:%'").fetchone()[0] == 1
        assert con.execute('SELECT count(*) FROM outbox').fetchone()[0] == 0


@pytest.mark.parametrize('kind', ['non_owner', 'group', 'missing_id'])
def test_rejected_qzone_never_replies_sends_or_writes(bot_module, monkeypatch, kind):
    from contextlib import closing
    from src.core.qzone_commands import QzoneCommands
    from src.storage.db import connect
    monkeypatch.setattr(bot_module.config, 'owner_qq', 'owner')
    gateway = types.SimpleNamespace(send_qzone_msg=AsyncMock())
    monkeypatch.setattr(bot_module, 'qzone_commands', QzoneCommands(gateway))
    chat = AsyncMock()
    monkeypatch.setattr(bot_module.llm_client, 'chat_with_context', chat)
    incoming = event('other' if kind == 'non_owner' else 'owner', '/qzone post 测试内容',
                     message_id='' if kind == 'missing_id' else 'qzone-rejected')
    if kind == 'group':
        incoming.group_id = 'group'
        asyncio.run(bot_module.on_group(incoming))
    else:
        asyncio.run(bot_module.on_private(incoming))
    gateway.send_qzone_msg.assert_not_called()
    chat.assert_not_called()
    incoming.api.send_private_plain_text.assert_not_called()
    with closing(connect(bot_module.conversation_service.db_path)) as con:
        for table in ('daily_metrics', 'agent_state', 'messages', 'outbox'):
            assert con.execute(f'SELECT count(*) FROM {table}').fetchone()[0] == 0


def test_qzone_unknown_send_result_is_not_retried_on_redelivery(bot_module, monkeypatch):
    from src.channels.qq_self import SelfGatewayError
    from src.core.qzone_commands import QzoneCommands
    monkeypatch.setattr(bot_module.config, 'owner_qq', 'owner')
    gateway = types.SimpleNamespace(send_qzone_msg=AsyncMock(side_effect=SelfGatewayError('private-detail')))
    monkeypatch.setattr(bot_module, 'qzone_commands', QzoneCommands(gateway))
    first, duplicate = [event('owner', '/qzone post 虚构正文', message_id='qzone-timeout') for _ in range(2)]
    asyncio.run(bot_module.on_private(first))
    asyncio.run(bot_module.on_private(duplicate))
    gateway.send_qzone_msg.assert_awaited_once_with('虚构正文', ugc_right=64)
    assert '结果未知' in first.api.send_private_plain_text.await_args.args[1]
    duplicate.api.send_private_plain_text.assert_not_called()


def test_qzone_predicate_help_initialization_and_no_model_tool(bot_module):
    import ast
    from pathlib import Path
    from unittest.mock import Mock
    import src.core.conversation as conversation
    from src.core.qzone_commands import QzoneCommands, is_qzone_command
    from src.core.tooling import build_tool_loop, build_tool_registry
    assert bot_module.is_qzone_command is is_qzone_command
    assert conversation.is_qzone_command is is_qzone_command
    assert '/qzone post' in bot_module.HELP_TEXT
    assert bot_module.qzone_commands is None
    path = bot_module.conversation_service.db_path
    registry = build_tool_registry(path, outbox=Mock(), json_llm=Mock())
    loop = build_tool_loop(path, outbox=Mock(), json_llm=Mock(), provider=Mock())
    for registered in (registry, loop.registry):
        names = {entry['function']['name'] for entry in registered.schemas_for_model(is_owner=True)}
        assert names == {'memo_create', 'reminder_create', 'search_memory', 'search_knowledge',
                         'summarize_url', 'get_news', 'read_diary'}
    tree = ast.parse((Path(__file__).resolve().parents[2] / 'bot_main.py').read_text(encoding='utf-8'))
    main = next(node for node in tree.body if isinstance(node, ast.If)
                and ast.unparse(node.test) == "__name__ == '__main__'")
    index = next(i for i, node in enumerate(main.body) if isinstance(node, ast.Assign)
                 and any(isinstance(t, ast.Name) and t.id == 'gateway' for t in node.targets))
    wiring = main.body[index + 1]
    assert isinstance(wiring, ast.Assign) and ast.unparse(wiring.targets[0]) == 'qzone_commands'
    gateway = object()
    namespace = dict(gateway=gateway, QzoneCommands=QzoneCommands)
    exec(compile(ast.Module(body=[wiring], type_ignores=[]), '<qzone-init>', 'exec'), namespace)
    assert isinstance(namespace['qzone_commands'], QzoneCommands)
    assert namespace['qzone_commands'].gateway is gateway
