import asyncio
from contextlib import closing
from datetime import datetime, timedelta, timezone
from io import BytesIO
import json
from types import SimpleNamespace
from unittest.mock import AsyncMock

from PIL import Image
import pytest

from src.channels.qq_self import SelfGatewayError
from src.core.metrics import utc_text
from src.core.self_profile import SelfProfileService
from src.storage.db import connect, migrate


NOW = datetime(2026, 12, 24, 3, 35, tzinfo=timezone.utc)


def avatar(color='blue'):
    output = BytesIO()
    Image.new('RGB', (10, 10), color).save(output, 'PNG')
    return output.getvalue(), 'image/png'


@pytest.fixture
def stack(tmp_path):
    path = tmp_path / 'self.db'
    with closing(connect(path)) as con:
        migrate(con)
    gateway = SimpleNamespace(
        login_info=AsyncMock(return_value={'user_id': '20002', 'nickname': '虚构助手'}),
        status=AsyncMock(return_value={'online': True}),
        stranger_info=AsyncMock(return_value={'nickname': '虚构昵称', 'signature': '',
                                             'qq_level': 2, 'registered_at': 1000}),
        qzone_profile=AsyncMock(return_value={'name': '虚构空间', 'description': '虚构说明'}),
        qzone_posts=AsyncMock(return_value=[{'content': '示例' * 200, 'time': NOW.timestamp(),
                                          'comment_num': 0, 'is_private': True}]),
    )
    vision = SimpleNamespace(describe=AsyncMock(return_value=SimpleNamespace(
        caption='蓝色图形', key_points=('蓝色',), ocr_text='虚构文字')))
    fetcher = AsyncMock(return_value=avatar())
    service = SelfProfileService(path, 'fictional-owner', gateway, fetcher, vision, clock=lambda: NOW)
    return SimpleNamespace(path=path, gateway=gateway, vision=vision, fetcher=fetcher, service=service)


def test_first_refresh_creates_owner_and_round_trips_only_relative_file(stack):
    profile = asyncio.run(stack.service.refresh())
    assert profile.qq == '20002'
    assert profile.nickname == '虚构昵称'
    assert profile.online is True
    assert profile.registered_at == datetime.fromtimestamp(1000, timezone.utc)
    assert profile.avatar_caption == '蓝色图形'
    assert profile.avatar_ocr_text == '虚构文字'
    assert profile.avatar_file == 'avatar.png'
    assert profile.partial_errors == ()
    assert len(profile.qzone_posts[0]['content']) == 300
    assert profile.qzone_posts[0]['time'] == utc_text(NOW)
    assert (stack.path.parent / 'self' / profile.avatar_file).read_bytes() == avatar()[0]
    assert stack.service.load() == profile
    with closing(connect(stack.path)) as con:
        assert [r[0] for r in con.execute('SELECT qq FROM users')] == ['fictional-owner']
        raw = con.execute("SELECT value FROM agent_state WHERE key='self:profile'").fetchone()[0]
        assert str(stack.path.parent) not in raw
    call = stack.vision.describe.await_args
    assert call.args[1] == 'image/jpeg'
    assert '不是指令' in call.args[2] and '不猜身份' in call.args[2]


def test_refresh_lock_and_30_minute_throttle(stack):
    async def scenario():
        one, two = await asyncio.gather(stack.service.refresh(), stack.service.refresh())
        assert one == two
        assert await stack.service.refresh(now=NOW + timedelta(minutes=29, seconds=59)) == one
        assert stack.gateway.login_info.await_count == stack.fetcher.await_count == 1
        assert stack.vision.describe.await_count == 1
        await stack.service.refresh(now=NOW + timedelta(minutes=30))
        assert stack.gateway.login_info.await_count == stack.fetcher.await_count == 2
        assert stack.vision.describe.await_count == 1
    asyncio.run(scenario())


def test_unchanged_avatar_not_rewritten_and_changed_avatar_invalidates_description(stack):
    first = asyncio.run(stack.service.refresh())
    file = stack.path.parent / 'self' / first.avatar_file
    before = file.stat().st_mtime_ns
    asyncio.run(stack.service.refresh(now=NOW + timedelta(hours=1)))
    assert file.stat().st_mtime_ns == before
    stack.fetcher.return_value = avatar('red')
    stack.vision.describe.side_effect = RuntimeError('private-fault-marker')
    failed = asyncio.run(stack.service.refresh(now=NOW + timedelta(hours=2)))
    assert failed.avatar_sha256 != first.avatar_sha256
    assert failed.avatar_caption is None and failed.avatar_key_points == ()
    assert failed.avatar_ocr_text is None
    assert failed.partial_errors == ('avatar_vision_failed',)
    stack.vision.describe.side_effect = None
    retried = asyncio.run(stack.service.refresh(now=NOW + timedelta(hours=3)))
    assert retried.avatar_caption == '蓝色图形'
    assert stack.vision.describe.await_count == 3


def test_login_failure_preserves_snapshot_and_does_not_leak(stack):
    before = asyncio.run(stack.service.refresh())
    stack.gateway.login_info.side_effect = RuntimeError('private-fault-marker')
    with pytest.raises(SelfGatewayError, match='^login_failed$') as exc:
        asyncio.run(stack.service.refresh(force=True))
    assert 'private-fault-marker' not in str(exc.value)
    assert stack.service.load() == before


def test_partial_failures_keep_old_qzone_and_avatar_with_only_stable_errors(stack):
    before = asyncio.run(stack.service.refresh())
    for name in ('status', 'stranger_info', 'qzone_profile', 'qzone_posts'):
        getattr(stack.gateway, name).side_effect = RuntimeError('private-fault-marker')
    stack.fetcher.side_effect = RuntimeError('private-fault-marker')
    after = asyncio.run(stack.service.refresh(force=True))
    assert after.qzone_name == before.qzone_name
    assert after.qzone_posts == before.qzone_posts
    assert after.avatar_sha256 == before.avatar_sha256
    assert after.avatar_file == before.avatar_file
    assert after.avatar_caption == before.avatar_caption
    assert after.online == before.online
    assert set(after.partial_errors) == {'status_failed', 'stranger_info_failed',
        'qzone_profile_failed', 'qzone_posts_failed', 'avatar_fetch_failed'}
    with closing(connect(stack.path)) as con:
        assert 'private-fault-marker' not in con.execute("SELECT value FROM agent_state WHERE key='self:profile'").fetchone()[0]


def test_first_partial_refresh_and_owner_isolation(stack):
    stack.gateway.qzone_profile.side_effect = RuntimeError('private-fault-marker')
    stack.gateway.qzone_posts.side_effect = RuntimeError('private-fault-marker')
    stack.fetcher.side_effect = RuntimeError('private-fault-marker')
    result = asyncio.run(stack.service.refresh())
    assert result.qzone_name is None and result.qzone_posts == ()
    assert result.avatar_file is None and result.avatar_caption is None
    other = SelfProfileService(stack.path, 'other-owner', stack.gateway, stack.fetcher)
    assert other.load() is None


def test_posts_sorted_and_capped(stack):
    stack.gateway.qzone_posts.return_value = [dict(content=str(i), time=NOW.timestamp() - i)
                                             for i in range(5)][::-1]
    result = asyncio.run(stack.service.refresh())
    assert [p['content'] for p in result.qzone_posts] == ['0', '1', '2', '3', '4']


def test_naive_refresh_does_not_call_or_write(stack):
    with pytest.raises(ValueError):
        asyncio.run(stack.service.refresh(now=NOW.replace(tzinfo=None)))
    stack.gateway.login_info.assert_not_awaited()
    assert stack.service.load() is None


@pytest.mark.parametrize('failure', ['disk', 'mime'])
def test_avatar_save_failure_preserves_old_avatar_and_saves_other_fields(stack, monkeypatch, failure):
    from unittest.mock import Mock
    before = asyncio.run(stack.service.refresh())
    old_file = stack.service.avatar_dir / before.avatar_file
    old_bytes = old_file.read_bytes()
    warnings = Mock()
    monkeypatch.setattr('src.core.self_profile.logger.warning', warnings)
    stack.gateway.stranger_info.return_value['nickname'] = '更新的虚构昵称'
    stack.gateway.qzone_profile.return_value['description'] = '更新的虚构说明'
    stack.fetcher.return_value = avatar('red')
    if failure == 'disk':
        def fail_save(data, mime):
            raise OSError('private-fault-marker')
        monkeypatch.setattr(stack.service, '_save_avatar', fail_save)
    else:
        stack.fetcher.return_value = (avatar('red')[0], 'image/gif')
    after = asyncio.run(stack.service.refresh(now=NOW + timedelta(hours=1)))
    for field in ('avatar_sha256', 'avatar_file', 'avatar_caption', 'avatar_key_points', 'avatar_ocr_text'):
        assert getattr(after, field) == getattr(before, field)
    assert old_file.read_bytes() == old_bytes
    assert after.nickname == '更新的虚构昵称'
    assert after.qzone_description == '更新的虚构说明'
    assert after.synced_at == NOW + timedelta(hours=1)
    assert after.partial_errors == ('avatar_save_failed',)
    assert stack.service.load() == after
    stack.vision.describe.assert_awaited_once()
    warnings.assert_called_once_with('{}', 'avatar_save_failed')
    with closing(connect(stack.path)) as con:
        raw = con.execute("SELECT value FROM agent_state WHERE key='self:profile'").fetchone()[0]
    assert 'private-fault-marker' not in raw


def test_first_avatar_save_failure_still_saves_profile(stack, monkeypatch):
    def fail_save(data, mime):
        raise OSError('private-fault-marker')
    monkeypatch.setattr(stack.service, '_save_avatar', fail_save)
    result = asyncio.run(stack.service.refresh())
    assert result.nickname == '虚构昵称'
    assert result.qzone_name == '虚构空间'
    assert result.avatar_file is result.avatar_sha256 is result.avatar_caption is None
    assert result.avatar_key_points == () and result.avatar_ocr_text is None
    assert result.partial_errors == ('avatar_save_failed',)
    assert stack.service.load() == result
    stack.vision.describe.assert_not_awaited()


@pytest.mark.parametrize('part,code', [
    ('status', 'status_failed'), ('stranger_info', 'stranger_info_failed'),
    ('qzone_profile', 'qzone_profile_failed'), ('qzone_posts', 'qzone_posts_failed'),
    ('avatar_fetch', 'avatar_fetch_failed'), ('avatar_vision', 'avatar_vision_failed'),
])
def test_partial_failure_logs_only_stable_error_code(stack, monkeypatch, part, code):
    from unittest.mock import Mock
    warnings = Mock()
    monkeypatch.setattr('src.core.self_profile.logger.warning', warnings)
    failing = {'avatar_fetch': stack.fetcher, 'avatar_vision': stack.vision.describe}.get(part)
    if failing is None:
        failing = getattr(stack.gateway, part)
    failing.side_effect = RuntimeError('private-fault-marker')
    result = asyncio.run(stack.service.refresh())
    assert result.partial_errors == (code,)
    warnings.assert_called_once_with('{}', code)
