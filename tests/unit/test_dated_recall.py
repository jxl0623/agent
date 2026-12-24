import asyncio
import io
from contextlib import closing
from datetime import datetime, timedelta, timezone

from PIL import Image
import pytest

from src.core.conversation import ConversationService, MAX_HISTORY_CHARS
from src.core.media import MediaStore
from src.core.memory import MemoryStore
from src.core.retrieval import SearchService
from src.storage.db import connect, migrate
from src.tools import ToolContext
from src.tools.search_memory import SearchMemoryArgs, build_spec


# Shanghai 00:01 on the 23rd, still the 22nd in the database.
STAMP = datetime(2026, 12, 22, 16, 1, tzinfo=timezone.utc)
PHOTO_QUERY = '12月23日 烤鱼照片 图片识别 配菜'
REVIEW_QUERY = '12月23日 睡前回顾 引用记录'
PHOTO_ASK = '查一下我 12 月 23 日发的烤鱼照片。根据图片识别记录，锅里除了鱼还有什么？'
REVIEW_ASK = '查一下你 12 月 23 日发给我的睡前回顾。里面引用了哪两条记录？'
CAPTION = '黑色的锅里有麻辣鱼、干辣椒和芹菜段。'
REVIEW = '引用事件 #29（来源：message）：去吃烤鱼。引用事件 #32（来源：media）：菜品特写。'


@pytest.fixture
def records(tmp_path):
    path = tmp_path / 'records.db'
    with closing(connect(path)) as con:
        migrate(con)
        store = MemoryStore(con)
        media = MediaStore(con, tmp_path / 'media')
        for key, color, caption, dt in [('food', 'red', CAPTION, 0), ('sticker', 'blue', '挥手的小猫', 1)]:
            message = store.add_message('owner', 'user', '[图片]', STAMP + timedelta(minutes=dt),
                                        channel_message_id=key)
            image = io.BytesIO()
            Image.new('RGB', (2, 2), color).save(image, format='PNG')
            media_id = media.add('owner', message, 0, image.getvalue(), 'image/png', STAMP, caption=caption)
            if key == 'food':
                duplicate = store.add_message('owner', 'user', '[图片]', STAMP, channel_message_id='resend')
                media.link_message('owner', duplicate, media_id, 0)
        store.add_message('owner', 'assistant', REVIEW, STAMP, meta={'kind': 'bedtime_review'},
                          channel='outbox', channel_message_id='1')
        store.add_turn('owner', REVIEW_QUERY, '没有找到相关记忆。', STAMP + timedelta(minutes=10),
                       channel_message_id='recent-denial')
        store.add_message('owner', 'assistant', '无关' * 2995, STAMP + timedelta(minutes=12))
    return path


def run_tool(path, query, *, limit=5, owner='owner', now=STAMP):
    spec = build_spec(SearchService(path))
    return asyncio.run(spec.handler(ToolContext(owner, True, now),
                                    SearchMemoryArgs(query=query, limit=limit))).content


def test_replay_photo_query_returns_recognized_food_before_newer_sticker(records):
    assert CAPTION in run_tool(records, PHOTO_QUERY, limit=1)
    assert run_tool(records, PHOTO_QUERY).count(CAPTION) == 1


def test_replay_review_query_returns_sent_original_not_later_question(records):
    result = run_tool(records, REVIEW_QUERY, limit=1)
    assert REVIEW in result and 'role=assistant' in result


@pytest.mark.parametrize(('question', 'evidence'), [(PHOTO_ASK, CAPTION), (REVIEW_ASK, REVIEW)])
def test_full_user_question_pins_source_before_recent_history_fills_budget(records, question, evidence):
    history = ConversationService(records, None, 8, clock=lambda: STAMP)._history('owner', question)
    assert any(evidence in entry['content'] for entry in history)
    assert sum(len(entry['content']) for entry in history) <= MAX_HISTORY_CHARS


@pytest.mark.parametrize('query', [PHOTO_QUERY, REVIEW_QUERY])
def test_dated_lookup_respects_day_year_user_and_clear(records, query):
    empty = '没有找到相关记忆。'
    assert run_tool(records, query.replace('12月23日', '2026-12-22')) == empty
    assert run_tool(records, query, owner='other') == empty
    assert run_tool(records, query, now=STAMP.replace(year=2027)) == empty
    assert run_tool(records, query.replace('12月23日', '2026-12-23'), now=STAMP.replace(year=2027)) != empty
    ConversationService(records, None, 0, clock=lambda: STAMP).clear('owner')
    assert run_tool(records, query) == empty


def test_ordinary_keyword_recall_still_preserves_recent_conversation(records):
    with closing(connect(records)) as con:
        MemoryStore(con).add_message('owner', 'assistant', '普通关键词' * 100, STAMP - timedelta(days=1))
    history = ConversationService(records, None, 1, clock=lambda: STAMP)._history('owner', '普通关键词')
    assert any(item['content'] == '无关' * 2995 for item in history)
    assert sum(len(item['content']) for item in history) <= MAX_HISTORY_CHARS
