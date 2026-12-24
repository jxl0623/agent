import asyncio
from datetime import datetime, timezone
from itertools import count
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest

from src.core.conversation import ConversationService
from src.core.media import MediaStore
from src.core.media_ingest import UNREADABLE_IMAGE
from src.providers.vision import VisionError, VisionOutput
from src.core.memory import DuplicateMessage
from src.llm.client import LLMError
from src.storage.db import connect, migrate


_message_ids = count(1)


@pytest.fixture
def db_path(tmp_path):
    path = tmp_path / "conversation.db"
    con = connect(path)
    migrate(con)
    con.close()
    return path


def service(path, llm, turns=2):
    return ConversationService(path, llm, turns)


def reply(service, user_id, text):
    return asyncio.run(service.reply(user_id, text, f"msg-{next(_message_ids)}"))


def test_reply_and_restart_restore_recent_context(db_path):
    llm = AsyncMock()
    llm.chat_with_context.return_value = "reply"
    first = service(db_path, llm)
    assert reply(first, "u1", "hello") == "reply"
    second = service(db_path, llm)
    reply(second, "u1", "again")
    assert llm.chat_with_context.await_args.args[1] == [
        {"role": "user", "content": "hello"},
        {"role": "assistant", "content": "reply"},
    ]


def test_failure_does_not_write_turn(db_path):
    llm = AsyncMock()
    llm.chat_with_context.side_effect = LLMError("failed")
    with pytest.raises(LLMError):
        reply(service(db_path, llm), "u1", "hello")
    con = connect(db_path)
    try:
        assert con.execute("SELECT count(*) FROM messages").fetchone()[0] == 0
    finally:
        con.close()


def test_clear_survives_restart_without_deleting_messages(db_path):
    llm = AsyncMock()
    llm.chat_with_context.return_value = "reply"
    first = service(db_path, llm)
    reply(first, "u1", "old conversation")
    first.clear("u1")
    reply(service(db_path, llm), "u1", "new conversation")
    history = llm.chat_with_context.await_args.args[1]
    assert len(history) == 1
    assert history[0]["role"] == "system"
    assert "[context_reset]" in history[0]["content"]
    assert "old conversation" not in history[0]["content"]
    con = connect(db_path)
    try:
        assert con.execute("SELECT count(*) FROM messages").fetchone()[0] == 4
    finally:
        con.close()


def test_context_is_bounded_and_user_isolated(db_path):
    llm = AsyncMock()
    llm.chat_with_context.return_value = "ok"
    bot = service(db_path, llm, turns=1)
    reply(bot, "u1", "first")
    reply(bot, "u1", "second")
    reply(bot, "u2", "different user")
    assert llm.chat_with_context.await_args.args[1] == []
    reply(bot, "u1", "third")
    history = llm.chat_with_context.await_args.args[1]
    assert [{"role": "user", "content": "second"}, {"role": "assistant", "content": "ok"}] == history


def test_retrieves_older_matching_message(db_path):
    llm = AsyncMock()
    llm.chat_with_context.return_value = "ok"
    bot = service(db_path, llm, turns=1)
    reply(bot, "u1", "我喜欢吃牛肉面")
    reply(bot, "u1", "聊聊别的")
    reply(bot, "u1", "牛肉面")
    history = llm.chat_with_context.await_args.args[1]
    assert any("我喜欢吃牛肉面" in item["content"] for item in history)


def test_input_and_history_character_limits(db_path):
    llm = AsyncMock()
    llm.chat_with_context.return_value = "ok"
    bot = service(db_path, llm)
    with pytest.raises(ValueError, match="length"):
        asyncio.run(bot.reply("u1", "x" * 4001, "too-long"))
    reply(bot, "u1", "x" * 4000)
    reply(bot, "u1", "y" * 4000)
    reply(bot, "u1", "z")
    assert sum(len(item["content"]) for item in llm.chat_with_context.await_args.args[1]) <= 6000


def test_duplicate_message_id_skips_llm_and_storage(db_path):
    llm = AsyncMock()
    llm.chat_with_context.return_value = "reply"
    bot = service(db_path, llm)
    assert asyncio.run(bot.reply("u1", "hello", "dup-1")) == "reply"
    with pytest.raises(DuplicateMessage):
        asyncio.run(bot.reply("u1", "again", "dup-1"))
    assert llm.chat_with_context.await_count == 1
    con = connect(db_path)
    try:
        assert con.execute("SELECT count(*) FROM messages").fetchone()[0] == 2
    finally:
        con.close()


def test_missing_channel_message_id_is_rejected(db_path):
    llm = AsyncMock()
    bot = service(db_path, llm)
    with pytest.raises(ValueError, match="channel_message_id"):
        asyncio.run(bot.reply("u1", "hello", ""))
    llm.chat_with_context.assert_not_awaited()
    con = connect(db_path)
    try:
        assert con.execute("SELECT count(*) FROM messages").fetchone()[0] == 0
    finally:
        con.close()

PNG = b'\x89PNG\r\n\x1a\nsynthetic-png'
NOW = datetime(2026, 12, 1, 3, tzinfo=timezone.utc)


class MessageArray:
    def __init__(self, text='', images=()):
        self.text = text
        self._images = list(images)

    def filter_image(self):
        return self._images


def image(path):
    return SimpleNamespace(file=str(path), url=None, file_id=None, file_size=None)


def media_event(text, images):
    return SimpleNamespace(message=MessageArray(text, images))


class VisionStub:
    def __init__(self, *outputs):
        self.outputs = list(outputs)
        self.calls = []

    async def describe(self, data, mime, prompt):
        self.calls.append((data, mime, prompt))
        output = self.outputs.pop(0)
        if isinstance(output, BaseException):
            raise output
        return output


def vision_output(caption='一只猫', points=('猫在窗边',), ocr='营业时间'):
    return VisionOutput(caption, tuple(points), ocr, 1.0, 2, 3)


def service_with_clock(path, llm):
    return ConversationService(path, llm, 4, clock=lambda: NOW)


def llm_stub(*, result=None, side_effect=None):
    return SimpleNamespace(
        chat_with_context=AsyncMock(return_value=result, side_effect=side_effect),
    )


def test_reply_with_media_keeps_original_text_and_links_after_success(db_path, tmp_path):
    source = tmp_path / 'image.png'
    source.write_bytes(PNG)
    llm = llm_stub(result='收到，我看到了。')
    vision = VisionStub(vision_output())

    reply = asyncio.run(service_with_clock(db_path, llm).reply_with_media(
        media_event(' 看这张图 ', [image(source)]),
        'u1', 'media-1', vision_provider=vision,
        allowed_local_roots=(tmp_path,), media_dir=tmp_path / 'media',
    ))

    assert reply == '收到，我看到了。'
    llm_text = llm.chat_with_context.await_args.args[0]
    assert llm_text.startswith(' 看这张图 ')
    assert '一只猫' in llm_text
    assert '猫在窗边' in llm_text
    assert '营业时间' in llm_text
    con = connect(db_path)
    try:
        rows = con.execute('SELECT role,content FROM messages ORDER BY id').fetchall()
        assert [tuple(row) for row in rows] == [
            ('user', ' 看这张图 '), ('assistant', '收到，我看到了。'),
        ]
        links = con.execute('SELECT message_id,media_id,position FROM message_media').fetchall()
        assert len(links) == 1
        media = con.execute('SELECT caption,ocr_text FROM media').fetchone()
        assert tuple(media) == ('一只猫', '营业时间')
    finally:
        con.close()


def test_pure_multi_image_uses_placeholder_and_preserves_order(db_path, tmp_path):
    paths = []
    for index in range(2):
        path = tmp_path / f'{index}.png'
        path.write_bytes(PNG + bytes([index]))
        paths.append(path)
    llm = llm_stub(result='reply')
    vision = VisionStub(vision_output('第一张'), vision_output('第二张'))

    asyncio.run(service_with_clock(db_path, llm).reply_with_media(
        media_event('', [image(path) for path in paths]),
        'u1', 'media-2', vision_provider=vision,
        allowed_local_roots=(tmp_path,), media_dir=tmp_path / 'media',
    ))

    assert llm.chat_with_context.await_args.args[0].startswith('[图片 x 2]')
    assert llm.chat_with_context.await_args.args[0].index('第一张') < llm.chat_with_context.await_args.args[0].index('第二张')
    con = connect(db_path)
    try:
        assert con.execute("SELECT content FROM messages WHERE role='user'").fetchone()[0] == '[图片 x 2]'
        assert con.execute('SELECT count(*) FROM message_media').fetchone()[0] == 2
    finally:
        con.close()


def test_vision_failure_degrades_one_image_without_blocking_other(db_path, tmp_path):
    paths = []
    for index in range(2):
        path = tmp_path / f'{index}.png'
        path.write_bytes(PNG + bytes([index]))
        paths.append(path)
    llm = llm_stub(result='reply')
    vision = VisionStub(VisionError('bad vision'), vision_output('第二张'))

    asyncio.run(service_with_clock(db_path, llm).reply_with_media(
        media_event('请看看', [image(path) for path in paths]),
        'u1', 'media-3', vision_provider=vision,
        allowed_local_roots=(tmp_path,), media_dir=tmp_path / 'media',
    ))

    text = llm.chat_with_context.await_args.args[0]
    assert UNREADABLE_IMAGE in text
    assert '第二张' in text
    con = connect(db_path)
    try:
        assert con.execute('SELECT count(*) FROM media').fetchone()[0] == 2
        rows = con.execute('SELECT caption FROM media ORDER BY id').fetchall()
        assert rows[0][0] is None
        assert rows[1][0] == '第二张'
    finally:
        con.close()


def test_llm_failure_does_not_write_turn_or_links(db_path, tmp_path):
    source = tmp_path / 'image.png'
    source.write_bytes(PNG)
    llm = llm_stub(side_effect=LLMError('failed'))
    vision = VisionStub(vision_output())

    with pytest.raises(LLMError):
        asyncio.run(service_with_clock(db_path, llm).reply_with_media(
            media_event('', [image(source)]),
            'u1', 'media-4', vision_provider=vision,
            allowed_local_roots=(tmp_path,), media_dir=tmp_path / 'media',
        ))

    con = connect(db_path)
    try:
        assert con.execute('SELECT count(*) FROM messages').fetchone()[0] == 0
        assert con.execute('SELECT count(*) FROM message_media').fetchone()[0] == 0
        assert con.execute('SELECT count(*) FROM media').fetchone()[0] == 1
    finally:
        con.close()


def test_link_failure_does_not_block_reply(db_path, tmp_path, monkeypatch):
    source = tmp_path / 'image.png'
    source.write_bytes(PNG)
    llm = llm_stub(result='reply')
    vision = VisionStub(vision_output())

    def fail_link(self, user_id, message_id, media_id, position):
        raise ValueError('link failed')

    monkeypatch.setattr(MediaStore, 'link_message', fail_link)
    assert asyncio.run(service_with_clock(db_path, llm).reply_with_media(
        media_event('', [image(source)]),
        'u1', 'media-5', vision_provider=vision,
        allowed_local_roots=(tmp_path,), media_dir=tmp_path / 'media',
    )) == 'reply'
    con = connect(db_path)
    try:
        assert con.execute('SELECT count(*) FROM messages').fetchone()[0] == 2
        assert con.execute('SELECT count(*) FROM message_media').fetchone()[0] == 0
    finally:
        con.close()


def test_duplicate_media_message_is_rejected_before_ingest(db_path, tmp_path, monkeypatch):
    llm = llm_stub(result='reply')
    service = service_with_clock(db_path, llm)
    asyncio.run(service.reply('u1', 'first', 'same-id'))
    ingest = AsyncMock(side_effect=AssertionError('duplicate must not ingest'))
    monkeypatch.setattr('src.core.conversation.InboundMediaIngestor.ingest', ingest)

    with pytest.raises(DuplicateMessage):
        asyncio.run(service.reply_with_media(
            media_event('', [image(tmp_path / 'missing.png')]),
            'u1', 'same-id', vision_provider=VisionStub(),
            allowed_local_roots=(tmp_path,), media_dir=tmp_path / 'media',
        ))
    ingest.assert_not_awaited()
    assert llm.chat_with_context.await_count == 1

def test_all_vision_failures_still_send_fallback_context(db_path, tmp_path):
    source = tmp_path / 'image.png'
    source.write_bytes(PNG)
    llm = llm_stub(result='收到图片了。')
    vision = VisionStub(VisionError('vision unavailable'))

    asyncio.run(service_with_clock(db_path, llm).reply_with_media(
        media_event('', [image(source)]),
        'u1', 'media-all-fail', vision_provider=vision,
        allowed_local_roots=(tmp_path,), media_dir=tmp_path / 'media',
    ))

    assert llm.chat_with_context.await_args.args[0].startswith('[图片]')
    assert UNREADABLE_IMAGE in llm.chat_with_context.await_args.args[0]


def test_five_images_uses_only_first_four_and_reports_the_rest(db_path, tmp_path):
    paths = []
    for index in range(5):
        path = tmp_path / f'{index}.png'
        path.write_bytes(PNG + bytes([index]))
        paths.append(path)
    llm = llm_stub(result='reply')
    vision = VisionStub(*(vision_output(f'图{index}') for index in range(4)))

    asyncio.run(service_with_clock(db_path, llm).reply_with_media(
        media_event('', [image(path) for path in paths]),
        'u1', 'media-five', vision_provider=vision,
        allowed_local_roots=(tmp_path,), media_dir=tmp_path / 'media',
    ))

    text = llm.chat_with_context.await_args.args[0]
    assert '[图片 x 5]' in text
    assert '还有 1 张图片未处理' in text
    assert len(vision.calls) == 4
    con = connect(db_path)
    try:
        assert con.execute('SELECT count(*) FROM media').fetchone()[0] == 4
        assert con.execute('SELECT count(*) FROM message_media').fetchone()[0] == 4
    finally:
        con.close()


def test_media_storage_failure_degrades_without_blocking_text(db_path, tmp_path, monkeypatch):
    source = tmp_path / 'image.png'
    source.write_bytes(PNG)
    llm = llm_stub(result='reply')
    vision = VisionStub()

    def fail_add(self, *args, **kwargs):
        raise OSError('disk failure')

    monkeypatch.setattr(MediaStore, 'add', fail_add)
    asyncio.run(service_with_clock(db_path, llm).reply_with_media(
        media_event('原始文本', [image(source)]),
        'u1', 'media-store-fail', vision_provider=vision,
        allowed_local_roots=(tmp_path,), media_dir=tmp_path / 'media',
    ))

    assert llm.chat_with_context.await_args.args[0].startswith('原始文本')
    assert UNREADABLE_IMAGE in llm.chat_with_context.await_args.args[0]
    assert not vision.calls
    con = connect(db_path)
    try:
        assert con.execute("SELECT content FROM messages WHERE role='user'").fetchone()[0] == '原始文本'
        assert con.execute('SELECT count(*) FROM media').fetchone()[0] == 0
    finally:
        con.close()


def test_allowed_roots_reject_external_image_path(db_path, tmp_path):
    allowed = tmp_path / 'allowed'
    allowed.mkdir()
    outside = tmp_path / 'outside.png'
    outside.write_bytes(PNG)
    llm = llm_stub(result='reply')
    vision = VisionStub()

    asyncio.run(service_with_clock(db_path, llm).reply_with_media(
        media_event('', [image(outside)]),
        'u1', 'media-outside-root', vision_provider=vision,
        allowed_local_roots=(allowed,), media_dir=tmp_path / 'media',
    ))

    assert UNREADABLE_IMAGE in llm.chat_with_context.await_args.args[0]
    assert not vision.calls
    con = connect(db_path)
    try:
        assert con.execute('SELECT count(*) FROM media').fetchone()[0] == 0
        assert con.execute("SELECT content FROM messages WHERE role='user'").fetchone()[0] == '[图片]'
    finally:
        con.close()



def _seed_media(path, media_dir, count):
    from io import BytesIO
    from PIL import Image

    con = connect(path)
    try:
        store = MediaStore(con, media_dir)
        for index in range(count):
            image_data = BytesIO()
            Image.new('RGB', (1, 1), (index, 0, 0)).save(image_data, format='PNG')
            store.add('u1', None, index, image_data.getvalue(), 'image/png', NOW)
    finally:
        con.close()


def _write_large_test_image(path):
    from PIL import Image

    image_data = Image.new('RGB', (2000, 1000), 'red')
    image_data.save(path, format='PNG')
    return path.read_bytes()


def test_media_daily_limit_with_room_processes_images(db_path, tmp_path):
    paths = []
    for index in range(2):
        path = tmp_path / f'available-{index}.png'
        path.write_bytes(PNG + bytes([index]))
        paths.append(path)
    llm = llm_stub(result='reply')
    vision = VisionStub(vision_output('第一张'), vision_output('第二张'))

    asyncio.run(service_with_clock(db_path, llm).reply_with_media(
        media_event('看看', [image(path) for path in paths]),
        'u1', 'limit-room', vision_provider=vision,
        allowed_local_roots=(tmp_path,), media_dir=tmp_path / 'media', media_daily_limit=2,
    ))

    assert len(vision.calls) == 2
    assert '第一张' in llm.chat_with_context.await_args.args[0]
    assert '第二张' in llm.chat_with_context.await_args.args[0]
    con = connect(db_path)
    try:
        store = MediaStore(con, tmp_path / 'media')
        assert store.count_created_on('u1', NOW.date()) == 2
    finally:
        con.close()


def test_media_daily_limit_with_one_slot_leaves_rest_unprocessed(db_path, tmp_path, monkeypatch):
    _seed_media(db_path, tmp_path / 'seed-media', 1)
    paths = []
    for index in range(3):
        path = tmp_path / f'one-slot-{index}.png'
        path.write_bytes(PNG + bytes([index]))
        paths.append(path)
    materialized = []
    from src.core.media_ingest import InboundMediaIngestor
    materialize = InboundMediaIngestor._materialize

    async def track_materialize(self, event, segment):
        materialized.append(segment.file)
        return await materialize(self, event, segment)

    monkeypatch.setattr(InboundMediaIngestor, '_materialize', track_materialize)
    llm = llm_stub(result='reply')
    vision = VisionStub(vision_output('本次可处理'))

    asyncio.run(service_with_clock(db_path, llm).reply_with_media(
        media_event('保留文字', [image(path) for path in paths]),
        'u1', 'limit-one-slot', vision_provider=vision,
        allowed_local_roots=(tmp_path,), media_dir=tmp_path / 'media', media_daily_limit=2,
    ))

    prompt = llm.chat_with_context.await_args.args[0]
    assert '保留文字' in prompt
    assert '本次可处理' in prompt
    assert '还有 2 张图片未处理' in prompt
    assert '今日图片额度已用完' in prompt
    assert len(vision.calls) == 1
    assert materialized == [str(paths[0])]
    con = connect(db_path)
    try:
        store = MediaStore(con, tmp_path / 'media')
        assert store.count_created_on('u1', NOW.date()) == 2
    finally:
        con.close()


def test_concurrent_image_messages_cannot_exceed_daily_limit(db_path, tmp_path):
    paths = []
    for index in range(2):
        path = tmp_path / f'concurrent-{index}.png'
        path.write_bytes(PNG + bytes([index]))
        paths.append(path)
    llm = llm_stub(result='reply')
    vision = VisionStub(vision_output())
    service = service_with_clock(db_path, llm)

    async def run_both():
        await asyncio.gather(*(
            service.reply_with_media(
                media_event('', [image(path)]), 'u1', f'concurrent-{index}',
                vision_provider=vision, allowed_local_roots=(tmp_path,),
                media_dir=tmp_path / 'media', media_daily_limit=1,
            )
            for index, path in enumerate(paths)
        ))

    asyncio.run(run_both())

    assert len(vision.calls) == 1
    assert llm.chat_with_context.await_count == 2
    con = connect(db_path)
    try:
        store = MediaStore(con, tmp_path / 'media')
        assert store.count_created_on('u1', NOW.date()) == 1
    finally:
        con.close()


def test_zero_image_quota_keeps_text_without_touching_images(db_path, tmp_path, monkeypatch):
    _seed_media(db_path, tmp_path / 'seed-media', 1)
    llm = llm_stub(result='reply')
    vision = VisionStub()

    async def forbidden_materialize(*_args):
        raise AssertionError('quota exhausted images must not be downloaded')

    monkeypatch.setattr('src.core.media_ingest.InboundMediaIngestor._materialize', forbidden_materialize)
    asyncio.run(service_with_clock(db_path, llm).reply_with_media(
        media_event('这段文字要保留', [image(tmp_path / 'unread.png')]),
        'u1', 'limit-zero-text', vision_provider=vision,
        allowed_local_roots=(tmp_path,), media_dir=tmp_path / 'media', media_daily_limit=1,
    ))

    prompt = llm.chat_with_context.await_args.args[0]
    assert prompt.startswith('这段文字要保留')
    assert '还有 1 张图片未处理' in prompt
    assert '今日图片额度已用完' in prompt
    assert not vision.calls
    con = connect(db_path)
    try:
        assert con.execute('SELECT count(*) FROM media').fetchone()[0] == 1
        assert con.execute("SELECT content FROM messages WHERE role='user'").fetchone()[0] == '这段文字要保留'
    finally:
        con.close()


def test_zero_image_quota_for_pure_image_keeps_placeholder(db_path, tmp_path, monkeypatch):
    _seed_media(db_path, tmp_path / 'seed-media', 1)
    llm = llm_stub(result='reply')
    vision = VisionStub()

    async def forbidden_materialize(*_args):
        raise AssertionError('quota exhausted images must not be downloaded')

    monkeypatch.setattr('src.core.media_ingest.InboundMediaIngestor._materialize', forbidden_materialize)
    asyncio.run(service_with_clock(db_path, llm).reply_with_media(
        media_event('', [image(tmp_path / 'unread.png')]),
        'u1', 'limit-zero-pure', vision_provider=vision,
        allowed_local_roots=(tmp_path,), media_dir=tmp_path / 'media', media_daily_limit=1,
    ))

    prompt = llm.chat_with_context.await_args.args[0]
    assert prompt.startswith('[图片]')
    assert '还有 1 张图片未处理' in prompt
    assert '今日图片额度已用完' in prompt
    assert not vision.calls
    con = connect(db_path)
    try:
        assert con.execute('SELECT count(*) FROM media').fetchone()[0] == 1
        assert con.execute("SELECT content FROM messages WHERE role='user'").fetchone()[0] == '[图片]'
    finally:
        con.close()


def test_duplicate_image_message_does_not_consume_quota_twice(db_path, tmp_path):
    source = tmp_path / 'duplicate-quota.png'
    source.write_bytes(PNG)
    llm = llm_stub(result='reply')
    vision = VisionStub(vision_output())
    service = service_with_clock(db_path, llm)

    asyncio.run(service.reply_with_media(
        media_event('', [image(source)]), 'u1', 'same-media-id',
        vision_provider=vision, allowed_local_roots=(tmp_path,),
        media_dir=tmp_path / 'media', media_daily_limit=1,
    ))
    with pytest.raises(DuplicateMessage):
        asyncio.run(service.reply_with_media(
            media_event('', [image(source)]), 'u1', 'same-media-id',
            vision_provider=vision, allowed_local_roots=(tmp_path,),
            media_dir=tmp_path / 'media', media_daily_limit=1,
        ))

    assert len(vision.calls) == 1
    con = connect(db_path)
    try:
        store = MediaStore(con, tmp_path / 'media')
        assert store.count_created_on('u1', NOW.date()) == 1
    finally:
        con.close()


def test_cached_description_skips_vision_update_and_thumbnail(db_path, tmp_path, monkeypatch):
    from src.core import conversation as conversation_module

    source = tmp_path / 'cached.png'
    original = _write_large_test_image(source)
    llm = llm_stub(result='reply')
    vision = VisionStub(vision_output('已缓存描述', points=('已缓存要点',), ocr='已缓存 OCR'))
    thumbnail_calls = []
    update_calls = []
    thumbnail = conversation_module.thumbnail_for_vision
    update = MediaStore.update_description

    def track_thumbnail(data):
        thumbnail_calls.append(data)
        return thumbnail(data)

    def track_update(self, user_id, media_id, caption, ocr_text):
        update_calls.append(media_id)
        return update(self, user_id, media_id, caption, ocr_text)

    monkeypatch.setattr(conversation_module, 'thumbnail_for_vision', track_thumbnail)
    monkeypatch.setattr(MediaStore, 'update_description', track_update)
    service = service_with_clock(db_path, llm)

    asyncio.run(service.reply_with_media(
        media_event('', [image(source)]), 'u1', 'cache-first', vision_provider=vision,
        allowed_local_roots=(tmp_path,), media_dir=tmp_path / 'media',
    ))
    first_call_count = len(thumbnail_calls)
    asyncio.run(service.reply_with_media(
        media_event('', [image(source)]), 'u1', 'cache-second', vision_provider=vision,
        allowed_local_roots=(tmp_path,), media_dir=tmp_path / 'media',
    ))

    assert len(vision.calls) == 1
    assert first_call_count == 1 and len(thumbnail_calls) == 1
    assert update_calls and len(update_calls) == 1
    assert vision.calls[0][1] == 'image/jpeg'
    assert vision.calls[0][0].startswith(b'\xff\xd8')
    assert '已缓存描述' in llm.chat_with_context.await_args.args[0]
    assert '已缓存 OCR' in llm.chat_with_context.await_args.args[0]
    con = connect(db_path)
    try:
        row = con.execute('SELECT path FROM media').fetchone()
        assert Path(row['path']).read_bytes() == original
        assert MediaStore(con, tmp_path / 'media').count_created_on('u1', NOW.date()) == 1
    finally:
        con.close()


def test_bad_image_thumbnail_falls_back_to_original_bytes(db_path, tmp_path, monkeypatch):
    from src.core import conversation as conversation_module

    logged = []
    monkeypatch.setattr(conversation_module.logger, 'warning', lambda message, *args: logged.append((message, args)))
    source = tmp_path / 'bad-thumbnail.png'
    source.write_bytes(PNG)
    llm = llm_stub(result='reply')
    vision = VisionStub(vision_output())

    asyncio.run(service_with_clock(db_path, llm).reply_with_media(
        media_event('', [image(source)]), 'u1', 'bad-thumbnail', vision_provider=vision,
        allowed_local_roots=(tmp_path,), media_dir=tmp_path / 'media',
    ))

    assert vision.calls[0][:2] == (PNG, 'image/png')
    assert 'OSError' in str(logged)
    assert PNG.decode('latin-1') not in str(logged)
    con = connect(db_path)
    try:
        row = con.execute('SELECT path FROM media').fetchone()
        assert Path(row['path']).read_bytes() == PNG
    finally:
        con.close()


@pytest.mark.parametrize('mode', ['plain', 'tool', 'media'])
def test_self_context_injected_once_and_one_clock_for_entire_turn(db_path, tmp_path, mode):
    from contextlib import closing
    from unittest.mock import Mock
    from PIL import Image
    now = datetime(2026, 12, 24, 3, 35, tzinfo=timezone.utc)
    clock = Mock(return_value=now)
    provider = Mock(return_value='[当前上下文] 固定时间')
    llm = AsyncMock()
    llm.chat_with_context.return_value = '回复'
    loop = SimpleNamespace(run=AsyncMock(return_value='回复')) if mode == 'tool' else None
    service = ConversationService(db_path, llm, 4, clock=clock, context_provider=provider,
                                  tool_loop=loop, tool_system_prompt='基础系统' if loop else None)
    if mode == 'media':
        photo = tmp_path / 'photo.png'
        Image.new('RGB', (3, 3), 'blue').save(photo)
        asyncio.run(service.reply_with_media(media_event('图片测试', [image(photo)]), 'u1', 'self-media',
                    vision_provider=VisionStub(vision_output()), allowed_local_roots=(tmp_path,),
                    media_dir=tmp_path / 'media'))
    else:
        asyncio.run(service.reply('u1', '固定时间测试', 'self-' + mode))
    clock.assert_called_once_with()
    provider.assert_called_once_with('u1', now)
    if loop:
        outgoing, context = loop.run.await_args.args
        assert outgoing[:2] == [{'role': 'system', 'content': '基础系统'},
                                {'role': 'system', 'content': '[当前上下文] 固定时间'}]
        assert context.now == now
        llm.chat_with_context.assert_not_awaited()
    else:
        assert llm.chat_with_context.await_args.args[1][0] == {'role': 'system', 'content': '[当前上下文] 固定时间'}
    with closing(connect(db_path)) as con:
        times = con.execute('SELECT ts FROM messages').fetchall()
        assert len(times) == 2
        assert all(datetime.fromisoformat(row[0]) == now for row in times)


def test_context_provider_failure_does_not_change_reply_or_leak_error(db_path, monkeypatch):
    from src.core import conversation
    logs = []
    monkeypatch.setattr(conversation.logger, 'warning', lambda fmt, name: logs.append((fmt, name)))
    def broken(user_id, now):
        raise RuntimeError('private-fault-marker')
    llm = AsyncMock()
    llm.chat_with_context.return_value = 'ok'
    service = ConversationService(db_path, llm, 4, clock=lambda: NOW, context_provider=broken)
    assert asyncio.run(service.reply('u1', 'hello', 'self-error')) == 'ok'
    assert logs == [('[上下文注入失败] error_type={}', 'RuntimeError')]
    assert llm.chat_with_context.await_args.args[1] == []


def test_context_budget_and_clear_notice_order(db_path):
    llm = AsyncMock()
    llm.chat_with_context.return_value = 'a' * 1800
    service = ConversationService(db_path, llm, 4, clock=lambda: NOW,
                                  context_provider=lambda user, now: 'context:' + 'c' * 592)
    asyncio.run(service.reply('u1', '历史' * 1800, 'self-budget-1'))
    asyncio.run(service.reply('u1', '再次询问', 'self-budget-2'))
    history = llm.chat_with_context.await_args.args[1]
    assert sum(len(m['content']) for m in history) <= 6000
    assert history[0]['content'].startswith('context:')
    service.clear('u1')
    asyncio.run(service.reply('u1', '清空后', 'self-budget-3'))
    history = llm.chat_with_context.await_args.args[1]
    assert history[0]['content'].startswith('context:')
    assert '[context_reset]' in history[1]['content']
    assert sum(len(m['content']) for m in history) <= 6000
