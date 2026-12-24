import io
import json
from datetime import datetime, timedelta, timezone

from PIL import Image
import pytest

from src.core.conversation import ConversationService, MAX_HISTORY_CHARS
from src.core.media import MediaStore
from src.core.memory import MemoryStore
from src.core.retrieval import SearchService
from src.storage.db import MIGRATIONS, connect, load_sqlite_vec, migrate


NOW = datetime(2026, 12, 23, 14, 3, tzinfo=timezone.utc)
CAPTION = "黑色锅里的麻辣烤鱼，鱼肉上铺着干辣椒。"


@pytest.fixture
def evidence(tmp_path):
    path = tmp_path / "evidence.db"
    con = connect(path)
    migrate(con)
    store = MemoryStore(con)
    message_id, _ = store.add_turn("owner", "[图片]", "图片回复", NOW, channel_message_id="photo")
    image = io.BytesIO()
    Image.new("RGB", (2, 2), "red").save(image, format="PNG")
    media = MediaStore(con, tmp_path / "media")
    media_id = media.add("owner", None, 0, image.getvalue(), "image/png", NOW,
                         caption=CAPTION, ocr_text="菜单")
    media.link_message("owner", message_id, media_id, 0)
    con.close()
    return path


def test_restart_keeps_visual_evidence_without_rewriting_original_message(evidence):
    history = ConversationService(evidence, None, 4)._history("owner", "你能看到吗")
    assert CAPTION in history[0]["content"]
    assert "OCR：菜单" in history[0]["content"]
    assert "不是助手猜测" in history[0]["content"]
    con = connect(evidence)
    try:
        assert con.execute("SELECT content FROM messages WHERE role='user'").fetchone()[0] == "[图片]"
    finally:
        con.close()
    assert ConversationService(evidence, None, 4)._history("other", "图片") == []
    assert sum(len(item["content"]) for item in history) <= MAX_HISTORY_CHARS


@pytest.mark.parametrize("query", ["烤鱼", "麻辣烤鱼", "菜单", "[图片]"])
def test_media_caption_and_ocr_are_searchable_after_leaving_recent_window(evidence, query):
    con = connect(evidence)
    try:
        MemoryStore(con).add_turn("owner", "换个话题", "别的话题", NOW + timedelta(minutes=1),
                                  channel_message_id="later")
    finally:
        con.close()
    history = ConversationService(evidence, None, 1)._history("owner", query)
    assert any(CAPTION in item["content"] for item in history)
    hits = SearchService(evidence).search_memory("owner", query, 5)
    assert len(hits) == 1
    assert CAPTION in hits[0].content
    assert SearchService(evidence).search_memory("other", query, 5) == []


def test_clear_does_not_resurface_pre_clear_visual_evidence(evidence):
    bot = ConversationService(evidence, None, 4)
    bot.clear("owner")
    history = bot._history("owner", "麻辣烤鱼")
    assert not any(CAPTION in item["content"] for item in history)
    assert SearchService(evidence).search_memory("owner", "麻辣烤鱼", 5) == []


def test_v14_backfills_only_delivered_messages_after_reset_and_is_repeatable(tmp_path):
    path = tmp_path / "upgrade.db"
    con = connect(path)
    try:
        for version in range(1, 14):
            if version == 9:
                load_sqlite_vec(con)
            con.executescript(MIGRATIONS[version].read_text(encoding="utf-8"))
            con.execute("INSERT INTO schema_version VALUES (?,?)", (version, NOW.isoformat()))
        con.execute("INSERT INTO users(qq,created_at) VALUES ('owner',?)", (NOW.isoformat(),))
        con.execute("INSERT INTO agent_state(user_id,key,value,updated_at) "
                    "VALUES (1,'conversation_clear_after','0',?)", (NOW.isoformat(),))
        for number, (status, timestamp) in enumerate([
            ("sent", NOW - timedelta(minutes=1)),
            ("sent", NOW + timedelta(minutes=1)),
            ("failed", None), ("pending", None), ("sending", None),
        ], 1):
            con.execute(
                "INSERT INTO outbox(user_id,kind,payload,due_at,status,sent_at,idem_key) "
                "VALUES (1,'bedtime_review',?,?,?,?,?)",
                (json.dumps({"text": f"睡前回顾 {number}"}), NOW.isoformat(), status,
                 timestamp.isoformat() if timestamp else None, str(number)),
            )
        con.commit()
        assert migrate(con) == 14
        assert migrate(con) == 14
        saved = con.execute("SELECT content,role,channel_message_id FROM messages").fetchall()
        assert [tuple(row) for row in saved] == [("睡前回顾 2", "assistant", "2")]
        assert con.execute("SELECT bot_messages FROM daily_metrics").fetchone()[0] == 1
        backup, = tmp_path.glob("upgrade.db.*.bak")
        assert backup.is_file()
    finally:
        con.close()
    assert SearchService(path).search_memory("owner", "睡前回顾", 5)[0].content == "睡前回顾 2"
