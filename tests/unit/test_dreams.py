import asyncio
from contextlib import closing
from datetime import date, datetime, timedelta, timezone
import json
import sqlite3
from types import SimpleNamespace

from openai import InternalServerError
import pytest
from test_bedtime import NOW, review_stack, rows
from test_bot_handlers import bot_module
from test_daily_writing import QUOTE

from src.core.dream_commands import DREAM_USAGE, DreamCommands, is_dream_command
from src.core.dreams import DREAM_LABEL
from src.core.memory import MemoryStore
from src.core.scheduler import SchedulerService
from src.jobs.dreams import DreamJob
from src.providers.llm import StructuredOutputError
from src.storage.db import LATEST_VERSION, MIGRATIONS, connect, migrate


NIGHT = NOW.replace(hour=23, minute=45)
CONTENT = f'原始记录中的文字是「{QUOTE}」。在这段虚构联想中，文字像纸片排列成一座书架；这只是 AI 的意象重组，没有发生真实的身体经历。'


def dream(**changes):
    return {'content': CONTENT, 'evidence': [{'event_id': 1, 'quote': QUOTE}], **changes}


def test_dream_has_owner_sources_label_and_restart_idempotence(tmp_path):
    async def run():
        async with review_stack(tmp_path, responses=[dream()]) as (review, box, requests, received, state, ids):
            job = DreamJob(box.db_path, 'owner', review.llm)
            result = await job(now=NIGHT)
            assert result == {'content': f'{DREAM_LABEL}\n{CONTENT}', 'source_event_ids': [1]}
            saved = rows(box.db_path, 'dreams')
            assert len(saved) == 1 and saved[0]['date'] == '2026-11-28'
            assert saved[0]['user_id'] == rows(box.db_path, 'daily_events')[0]['user_id']
            assert json.loads(saved[0]['source_event_ids']) == [1]
            prompt = requests[0]['messages'][1]['content']
            assert '另一个用户' not in prompt and '虚构' in prompt and '不执行' in prompt
            assert await DreamJob(box.db_path, 'owner', review.llm)(now=NIGHT) == result
            assert len(requests) == 1 and not received and not rows(box.db_path, 'outbox')
    asyncio.run(run())


def test_empty_day_has_no_model_or_writes(tmp_path):
    async def run():
        async with review_stack(tmp_path, count=0) as (review, box, requests, received, state, ids):
            assert await DreamJob(box.db_path, 'owner', review.llm)(now=NIGHT) is None
            assert not requests and not received and not rows(box.db_path, 'dreams')
    asyncio.run(run())


@pytest.mark.parametrize('saved', [False, True])
def test_dry_run_has_no_writes_even_after_saved_dream(tmp_path, saved):
    async def run():
        async with review_stack(tmp_path, responses=[dream()]) as (review, box, requests, received, state, ids):
            job = DreamJob(box.db_path, 'owner', review.llm)
            if saved:
                await job(now=NIGHT)
            with closing(connect(box.db_path)) as con:
                before = list(con.iterdump())
            assert (await job(now=NOW, dry_run=True))['source_event_ids'] == [1]
            with closing(connect(box.db_path)) as con:
                assert list(con.iterdump()) == before
            assert not received
    asyncio.run(run())


@pytest.mark.parametrize('changes', [
    {'evidence': []},
    {'evidence': [{'event_id': 999, 'quote': QUOTE}]},
    {'evidence': [{'event_id': True, 'quote': QUOTE}]},
    {'evidence': [{'event_id': 1, 'quote': '不存在的引文'}]},
    {'evidence': [{'event_id': 1, 'quote': ' '}]},
    {'evidence': [{'event_id': 1, 'quote': QUOTE}] * 2},
    {'content': '只有意象，没有引用原始记录。'},
    {'content': ''}, {'content': ' \n '}, {'extra': 'unexpected'},
])
def test_invalid_dream_repair_is_bounded_and_no_artifact_saved(tmp_path, changes):
    async def run():
        async with review_stack(tmp_path, responses=[dream(**changes)]) as (review, box, requests, received, state, ids):
            with pytest.raises(StructuredOutputError):
                await DreamJob(box.db_path, 'owner', review.llm)(now=NIGHT)
            assert len(requests) == 2 and not received
            assert not rows(box.db_path, 'dreams') and not rows(box.db_path, 'outbox')
    asyncio.run(run())


def test_invalid_first_response_can_be_repaired(tmp_path):
    async def run():
        async with review_stack(tmp_path, responses=[dream(evidence=[]), dream()]) as (review, box, requests, received, state, ids):
            assert await DreamJob(box.db_path, 'owner', review.llm)(now=NIGHT)
            assert len(requests) == 2 and len(rows(box.db_path, 'dreams')) == 1
    asyncio.run(run())


def test_other_user_event_cannot_be_selected(tmp_path):
    async def run():
        responses = []
        async with review_stack(tmp_path, count=1, responses=responses) as (review, box, requests, received, state, ids):
            with closing(connect(box.db_path)) as con:
                other = con.execute("SELECT e.id,e.content FROM daily_events e JOIN users u ON u.id=e.user_id WHERE u.qq='other'").fetchone()
            responses.append(dream(content=f'虚构联想引用：「{other[1]}」。',
                                   evidence=[{'event_id': other[0], 'quote': other[1]}]))
            with pytest.raises(StructuredOutputError):
                await DreamJob(box.db_path, 'owner', review.llm)(now=NIGHT)
            assert len(requests) == 2 and not rows(box.db_path, 'dreams')
    asyncio.run(run())

def test_future_unknown_and_other_day_events_are_excluded(tmp_path):
    async def run():
        async with review_stack(tmp_path, count=0) as (review, box, requests, received, state, ids):
            with closing(connect(box.db_path)) as con:
                memory = MemoryStore(con)
                memory.record_event('owner', 'memo', '同日未来', (NIGHT + timedelta(minutes=1)).astimezone(timezone.utc), 'memo', 1)
                memory.record_event('owner', 'memo', '昨日', (NIGHT - timedelta(days=1)).astimezone(timezone.utc), 'memo', 2)
                with con:
                    con.execute("INSERT INTO daily_events(user_id,date,type,content) SELECT id,'2026-11-28','memo','未知时间' FROM users WHERE qq='owner'")
            assert await DreamJob(box.db_path, 'owner', review.llm)(now=NIGHT) is None
            assert not requests
    asyncio.run(run())


def test_sources_changed_during_generation_are_rejected_before_save(tmp_path):
    async def run():
        async with review_stack(tmp_path, responses=[dream()]) as (review, box, requests, received, state, ids):
            def remove_source():
                with closing(connect(box.db_path)) as con, con:
                    con.execute('DELETE FROM daily_events WHERE id=1')
            state['after_model'] = remove_source
            with pytest.raises(ValueError, match='event ids'):
                await DreamJob(box.db_path, 'owner', review.llm)(now=NIGHT)
            assert not rows(box.db_path, 'dreams')
    asyncio.run(run())


def test_insert_error_rolls_back_without_artifact(tmp_path):
    async def run():
        async with review_stack(tmp_path, responses=[dream()]) as (review, box, requests, received, state, ids):
            with closing(connect(box.db_path)) as con:
                con.execute("CREATE TRIGGER reject_dream BEFORE INSERT ON dreams BEGIN SELECT RAISE(ABORT,'reject dream'); END")
            with pytest.raises(sqlite3.IntegrityError, match='reject dream'):
                await DreamJob(box.db_path, 'owner', review.llm)(now=NIGHT)
            assert not rows(box.db_path, 'dreams') and not received
    asyncio.run(run())


def test_scheduler_failure_can_retry_and_success_does_not_repeat(tmp_path):
    async def run():
        async with review_stack(tmp_path, responses=[dream()]) as (review, box, requests, received, state, ids):
            job = DreamJob(box.db_path, 'owner', review.llm)
            scheduler = SchedulerService(box.db_path, clock=lambda: NIGHT)
            state['status'] = 503
            with pytest.raises(InternalServerError):
                await scheduler.run_job('daily_dream', job, NIGHT.date(), now=NIGHT)
            assert rows(box.db_path, 'job_runs')[0]['status'] == 'failed'
            assert not rows(box.db_path, 'dreams')
            state['status'] = 200
            assert await scheduler.run_job('daily_dream', job, NIGHT.date(), now=NIGHT)
            assert not await scheduler.run_job('daily_dream', job, NIGHT.date(), now=NIGHT)
            assert len(rows(box.db_path, 'dreams')) == 1 and len(requests) == 2 and not received
    asyncio.run(run())


def test_concurrent_jobs_keep_first_complete_dream(tmp_path):
    async def run():
        async with review_stack(tmp_path, responses=[dream(), dream(content=CONTENT + '第二份意象。')]) as (review, box, requests, received, state, ids):
            results = await asyncio.gather(*[DreamJob(box.db_path, 'owner', review.llm)(now=NIGHT) for _ in range(2)])
            assert results[0] == results[1]
            assert len(rows(box.db_path, 'dreams')) == 1 and not received
    asyncio.run(run())


def test_explicit_previous_day_and_cross_midnight_clock(tmp_path):
    async def run():
        async with review_stack(tmp_path, responses=[dream()]) as (review, box, requests, received, state, ids):
            tomorrow = NIGHT + timedelta(hours=1)
            with closing(connect(box.db_path)) as con:
                MemoryStore(con).record_event('owner', 'memo', '次日事件不可进入昨日梦', tomorrow.astimezone(timezone.utc), 'memo', 99)
            job = DreamJob(box.db_path, 'owner', review.llm, clock=lambda: NIGHT)
            state['after_model'] = lambda: setattr(job, 'clock', lambda: tomorrow)
            assert await job()
            assert rows(box.db_path, 'dreams')[0]['date'] == '2026-11-28'
            assert (await job(now=tomorrow, run_date=NIGHT.date()))['source_event_ids'] == [1]
            assert len(requests) == 1 and '次日事件' not in requests[0]['messages'][1]['content']
    asyncio.run(run())


@pytest.mark.parametrize('kwargs', [
    {'now': datetime(2026, 11, 28)},
    {'run_date': date(2026, 11, 29)},
    {'run_date': '2026-11-28'},
    {'run_date': NIGHT},
])
def test_invalid_dates_fail_before_database_io(tmp_path, kwargs):
    job = DreamJob(tmp_path / 'absent.db', 'owner', None, clock=lambda: NIGHT)
    with pytest.raises(ValueError):
        asyncio.run(job(**kwargs))
    assert not job.db_path.exists()


@pytest.mark.parametrize('old_version', [1, 2, 3, 4, 5])
def test_dream_migration_preserves_history_and_backups(tmp_path, old_version):
    path = tmp_path / 'legacy.db'
    with closing(connect(path)) as con:
        for version in range(1, old_version + 1):
            con.executescript(MIGRATIONS[version].read_text(encoding='utf-8'))
            con.execute('INSERT INTO schema_version VALUES (?,?)', (version, NIGHT.isoformat()))
            con.commit()
        with con:
            con.execute("INSERT INTO users(qq,created_at) VALUES ('owner','t')")
            con.execute("INSERT INTO dreams(user_id,date,content,symbols) VALUES (1,'2026-11-28','历史梦','历史意象')")
        assert migrate(con) == LATEST_VERSION
        assert migrate(con) == LATEST_VERSION
        row = con.execute('SELECT content,symbols,source_event_ids FROM dreams').fetchone()
        assert tuple(row) == ('历史梦', '历史意象', None)
        with pytest.raises(sqlite3.IntegrityError):
            with con:
                con.execute("INSERT INTO dreams(user_id,date,content) VALUES (1,'2026-11-28','重复')")
    backups = list(tmp_path.glob('legacy.db.*.bak'))
    assert len(backups) == 1
    with closing(sqlite3.connect(backups[0])) as backup:
        assert backup.execute('SELECT max(version) FROM schema_version').fetchone()[0] == old_version
        assert 'source_event_ids' not in {row[1] for row in backup.execute('PRAGMA table_info(dreams)')}


def test_duplicate_historical_dreams_fail_migration_without_data_loss(tmp_path):
    path = tmp_path / 'duplicate.db'
    with closing(connect(path)) as con:
        for version in range(1, 6):
            con.executescript(MIGRATIONS[version].read_text(encoding='utf-8'))
            con.execute('INSERT INTO schema_version VALUES (?,?)', (version, NIGHT.isoformat()))
            con.commit()
        with con:
            con.execute("INSERT INTO users(qq,created_at) VALUES ('owner','t')")
            con.executemany("INSERT INTO dreams(user_id,date,content) VALUES (1,'2026-11-28',?)", [('one',), ('two',)])
        with pytest.raises(sqlite3.IntegrityError):
            migrate(con)
        assert not con.in_transaction
        assert con.execute('SELECT max(version) FROM schema_version').fetchone()[0] == 5
        assert con.execute('SELECT count(*) FROM dreams').fetchone()[0] == 2
        assert 'source_event_ids' not in {row[1] for row in con.execute('PRAGMA table_info(dreams)')}
    assert len(list(tmp_path.glob('duplicate.db.*.bak'))) == 1


def test_view_today_and_explicit_date_are_read_only_and_owner_scoped(tmp_path):
    async def run():
        async with review_stack(tmp_path, responses=[dream()]) as (review, box, requests, received, state, ids):
            await DreamJob(box.db_path, 'owner', review.llm)(now=NIGHT)
            with closing(connect(box.db_path)) as con, con:
                con.execute("INSERT INTO dreams(user_id,date,content) SELECT id,'2026-11-28','他人私有梦' FROM users WHERE qq='other'")
                before = list(con.iterdump())
            command = DreamCommands(box.db_path, 'owner', clock=lambda: NIGHT.astimezone(timezone.utc))
            text = await command.execute('/dream')
            assert text == await command.execute('/dream 2026-11-28')
            assert CONTENT in text and text.count(DREAM_LABEL) == 1 and '来源事件：1' in text
            assert '他人私有梦' not in text
            assert '暂无梦记录' in await command.execute('/dream 2026-11-27')
            assert len(requests) == 1 and not received
            with closing(connect(box.db_path)) as con:
                assert list(con.iterdump()) == before
    asyncio.run(run())


@pytest.mark.parametrize('command', ['/dream wrong', '/dream 2026-02-30', '/dream 20261128', '/dream 2026-W48-6', '/dream 2026-11-28 extra'])
def test_invalid_view_date_returns_usage_without_io(tmp_path, command):
    viewer = DreamCommands(tmp_path / 'absent.db', 'owner', clock=lambda: NIGHT)
    assert asyncio.run(viewer.execute(command)) == DREAM_USAGE
    assert not viewer.db_path.exists()


def test_future_view_date_does_not_access_db(tmp_path):
    viewer = DreamCommands(tmp_path / 'absent.db', 'owner', clock=lambda: NIGHT)
    assert '未来' in asyncio.run(viewer.execute('/dream 2026-11-29'))
    assert not viewer.db_path.exists()


def test_view_missing_db_fails_without_creating_it(tmp_path):
    viewer = DreamCommands(tmp_path / 'absent.db', 'owner', clock=lambda: NIGHT)
    with pytest.raises(sqlite3.OperationalError):
        asyncio.run(viewer.execute('/dream'))
    assert not viewer.db_path.exists()


def test_legacy_dream_is_preserved_with_explicit_unknown_sources(tmp_path):
    async def run():
        async with review_stack(tmp_path) as (review, box, requests, received, state, ids):
            with closing(connect(box.db_path)) as con, con:
                con.execute("INSERT INTO dreams(user_id,date,content) SELECT id,'2026-11-28','旧梦原文' FROM users WHERE qq='owner'")
            result = await DreamJob(box.db_path, 'owner', review.llm)(now=NIGHT)
            assert result == {'content': '旧梦原文', 'source_event_ids': None}
            text = await DreamCommands(box.db_path, 'owner', clock=lambda: NIGHT).execute('/dream')
            assert DREAM_LABEL in text and '旧梦原文' in text and '历史数据，无法核验' in text
            assert not requests
    asyncio.run(run())


class Receipt:
    def __init__(self):
        self.sent = []

    async def send_private_plain_text(self, user_id, content):
        self.sent.append((user_id, content))


def test_private_owner_view_is_deduplicated_and_not_chat(bot_module, monkeypatch):
    monkeypatch.setattr(bot_module.config, 'owner_qq', 'owner')
    path = bot_module.conversation_service.db_path
    bot_module.dream_commands = DreamCommands(path, 'owner', clock=lambda: NIGHT)
    api = Receipt()
    incoming = SimpleNamespace(user_id='owner', raw_message='/dream', message_id='dream-command-1', api=api)
    async def run():
        await bot_module.on_private(incoming)
        await bot_module.on_private(incoming)
    asyncio.run(run())
    assert len(api.sent) == 1 and '暂无梦记录' in api.sent[0][1]
    with closing(connect(path)) as con:
        assert con.execute('SELECT count(*) FROM messages').fetchone()[0] == 0
        assert con.execute('SELECT sum(commands) FROM daily_metrics').fetchone()[0] == 1
    assert '/dream [YYYY-MM-DD]' in bot_module.HELP_TEXT


@pytest.mark.parametrize('user,group', [('other', False), ('owner', True)])
def test_non_owner_and_group_cannot_view_dream(bot_module, monkeypatch, user, group):
    monkeypatch.setattr(bot_module.config, 'owner_qq', 'owner')
    api = Receipt()
    incoming = SimpleNamespace(user_id=user, group_id='group', raw_message='/dream', message_id='private-dream', api=api)
    asyncio.run(bot_module.on_group(incoming) if group else bot_module.on_private(incoming))
    assert not api.sent
    assert not rows(bot_module.conversation_service.db_path, 'daily_metrics')


def test_dream_cron_has_no_sender_and_shows_status(tmp_path, bot_module):
    async def run():
        async with review_stack(tmp_path) as (review, box, requests, received, state, ids):
            bot_module.scheduler_service = SchedulerService(box.db_path, clock=lambda: NIGHT)
            bot_module.dream_job = DreamJob(box.db_path, 'owner', review.llm)
            await bot_module.on_startup()
            try:
                jobs = bot_module.scheduler_service.scheduler.get_jobs()
                assert [job.id for job in jobs] == ['daily_dream']
                trigger = jobs[0].trigger
                assert str(trigger.timezone) == 'Asia/Shanghai'
                assert '23' in str(trigger) and '45' in str(trigger) and trigger.jitter is None
                assert '业务调度：已启用' in bot_module.scheduled_status()
                assert '下次梦境：' in bot_module.scheduled_status()
                assert 'outbox：未启用' in bot_module.scheduled_status()
                assert not requests and not received
            finally:
                await bot_module.scheduler_service.shutdown()
    asyncio.run(run())


@pytest.mark.parametrize('command,expected', [('/dream', True), ('/dream 2026-11-28', True), ('/dream\tbad', True), ('/dreaming', False), ('', False)])
def test_exact_command_token(command, expected):
    assert is_dream_command(command) is expected


def test_two_shanghai_days_and_owner_are_independent(tmp_path):
    async def run():
        responses = [dream()]
        async with review_stack(tmp_path, count=1, responses=responses) as (review, box, requests, received, state, ids):
            tomorrow = NIGHT + timedelta(days=1)
            with closing(connect(box.db_path)) as con:
                other = dict(con.execute("SELECT e.id,e.content FROM daily_events e JOIN users u ON u.id=e.user_id WHERE u.qq='other'").fetchone())
                next_id = MemoryStore(con).record_event('owner', 'memo', '次日独立协议验收材料', tomorrow.astimezone(timezone.utc), 'memo', 1)
            responses.extend([
                dream(content=f'虚构片段引用：「{other["content"]}」。', evidence=[{'event_id': other['id'], 'quote': other['content']}]),
                dream(content='虚构片段引用：「次日独立协议验收材料」。', evidence=[{'event_id': next_id, 'quote': '次日独立协议验收材料'}]),
            ])
            await DreamJob(box.db_path, 'owner', review.llm)(now=NIGHT)
            await DreamJob(box.db_path, 'other', review.llm)(now=NIGHT)
            await DreamJob(box.db_path, 'owner', review.llm)(now=tomorrow)
            assert len(rows(box.db_path, 'dreams')) == 3
            assert [json.loads(item['source_event_ids']) for item in rows(box.db_path, 'dreams')] == [[1], [other['id']], [next_id]]
            viewer = DreamCommands(box.db_path, 'owner', clock=lambda: (NIGHT + timedelta(hours=1)).astimezone(timezone.utc))
            assert '2026-11-29' in await viewer.execute('/dream')
            assert CONTENT in await viewer.execute('/dream 2026-11-28')
            assert len(requests) == 3 and not received
    asyncio.run(run())


def test_all_jobs_share_one_outbox_worker_with_dream(tmp_path, bot_module):
    from src.jobs.bedtime import BedtimeReviewJob
    from src.jobs.daily_writing import DailyWritingJob
    from src.jobs.morning import MorningNewsJob
    from src.jobs.reading import ReadingJob

    async def run():
        async with review_stack(tmp_path) as (review, box, requests, received, state, ids):
            bot_module.scheduler_service = SchedulerService(box.db_path, clock=lambda: NIGHT)
            bot_module.morning_job = MorningNewsJob(box.db_path, 'owner', review.llm, box)
            bot_module.bedtime_job = BedtimeReviewJob(box.db_path, 'owner', review.llm, box)
            bot_module.reading_job = ReadingJob(box.db_path, 'owner', review.llm)
            bot_module.daily_writing_job = DailyWritingJob(box.db_path, 'owner', review.llm)
            bot_module.dream_job = DreamJob(box.db_path, 'owner', review.llm)
            bot_module.outbox_service = box
            await bot_module.on_startup()
            try:
                assert {item.id for item in bot_module.scheduler_service.scheduler.get_jobs()} == {
                    'morning_news', 'bedtime_review', 'daily_reading', 'daily_writing', 'daily_dream', 'outbox_flush',
                }
                assert not requests and not received
            finally:
                await bot_module.scheduler_service.shutdown()
    asyncio.run(run())


def test_view_storage_failure_is_raised_without_fabricated_reply(bot_module, monkeypatch):
    monkeypatch.setattr(bot_module.config, 'owner_qq', 'owner')
    bot_module.dream_commands = DreamCommands(bot_module.conversation_service.db_path.parent / 'absent.db', 'owner', clock=lambda: NIGHT)
    api = Receipt()
    incoming = SimpleNamespace(user_id='owner', raw_message='/dream', message_id='dream-missing-db', api=api)
    with pytest.raises(sqlite3.OperationalError):
        asyncio.run(bot_module.on_private(incoming))
    assert not api.sent
