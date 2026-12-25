import asyncio
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock

import pytest

from src.channels.qq_self import SelfGatewayError
from src.core.qzone_commands import QZONE_MAX_CONTENT_CHARS, QZONE_USAGE, QzoneCommands, is_qzone_command


@pytest.fixture
def gateway():
    return SimpleNamespace(send_qzone_msg=AsyncMock(return_value={'tid': 'fictional-tid', 'time': 0}))


@pytest.mark.parametrize('flag,right,label', [('', 64, '仅自己可见'), ('--private', 64, '仅自己可见'),
                                             ('--friends', 4, '好友可见'), ('--public', 1, '所有人可见')])
def test_visibility_and_success_receipt(gateway, flag, right, label):
    result = asyncio.run(QzoneCommands(gateway).execute(f'/qzone post {flag} 虚构正文'))
    gateway.send_qzone_msg.assert_awaited_once_with('虚构正文', ugc_right=right)
    assert label in result and 'tid：fictional-tid' in result


def test_post_preserves_newlines_and_internal_spaces(gateway):
    body = '第一行  两个空格\n第二行\n\n第三行\t保留制表'
    asyncio.run(QzoneCommands(gateway).execute(' \t/qzone \npost  --friends \n  ' + body + '  \n'))
    gateway.send_qzone_msg.assert_awaited_once_with(body, ugc_right=4)


@pytest.mark.parametrize('flags,label', [('--dry-run', '仅自己可见'), ('--dry-run --friends', '好友可见'),
    ('--public --dry-run', '所有人可见'), ('--dry-run --private', '仅自己可见'), ('--private --dry-run', '仅自己可见')])
def test_preview_does_not_publish(gateway, flags, label):
    body = '虚构  正文\n下一行'
    result = asyncio.run(QzoneCommands(gateway).execute(f'/qzone post {flags} {body}'))
    assert label in result and str(len(body)) in result and body in result and '未实际发送' in result
    gateway.send_qzone_msg.assert_not_called()


@pytest.mark.parametrize('suffix', ['', 'post', 'post  \n', 'delete 内容', 'POST 内容',
    'post --all 内容', 'post --dryrun 内容', 'post --friends --all 内容',
    'post --friends --public 内容', 'post --private --friends 内容', 'post --public --public 内容',
    'post --dry-run --dry-run 内容', 'post --dry-run --friends --private 内容',
    'post --dry-run', 'post --friends', 'post --publicly 内容', 'post --dry-run --unknown 内容'])
def test_invalid_usage_has_no_side_effect(gateway, suffix):
    assert asyncio.run(QzoneCommands(gateway).execute('/qzone ' + suffix)) == QZONE_USAGE
    gateway.send_qzone_msg.assert_not_called()


@pytest.mark.parametrize('prefix', ['', '--dry-run '])
def test_length_limit(gateway, prefix):
    command = '/qzone post ' + prefix
    assert QZONE_MAX_CONTENT_CHARS == 2000
    assert asyncio.run(QzoneCommands(gateway).execute(command + '字' * 2001)) == '说说正文太长了，请控制在 2000 字以内。'
    gateway.send_qzone_msg.assert_not_called()
    result = asyncio.run(QzoneCommands(gateway).execute(command + '字' * 2000))
    if prefix:
        assert '2000' in result
        gateway.send_qzone_msg.assert_not_called()
    else:
        gateway.send_qzone_msg.assert_awaited_once_with('字' * 2000, ugc_right=64)


@pytest.mark.parametrize('command', ['', ' ', 'hello', '/qzonex post 内容', '/QZONE post 内容', '/diary'])
def test_non_command_rejected(gateway, command):
    assert not is_qzone_command(command)
    with pytest.raises(ValueError, match='^unsupported qzone command$'):
        asyncio.run(QzoneCommands(gateway).execute(command))
    gateway.send_qzone_msg.assert_not_called()


def test_body_flags_are_literal_after_body_has_started(gateway):
    body = '虚构正文 --public\n--dry-run 这些不是选项'
    asyncio.run(QzoneCommands(gateway).execute('/qzone post ' + body))
    gateway.send_qzone_msg.assert_awaited_once_with(body, ugc_right=64)


@pytest.mark.parametrize('tid', ['', None])
def test_missing_tid_is_reported(gateway, tid):
    gateway.send_qzone_msg.return_value = {'tid': tid, 'time': 0}
    result = asyncio.run(QzoneCommands(gateway).execute('/qzone post 虚构正文'))
    assert 'tid：未返回' in result and '仅自己可见' in result
    gateway.send_qzone_msg.assert_awaited_once()


def test_failure_has_no_retry_and_only_logs_exception_type(gateway, monkeypatch):
    warning = Mock()
    monkeypatch.setattr('src.core.qzone_commands.logger.warning', warning)
    gateway.send_qzone_msg.side_effect = SelfGatewayError('private-response-detail')
    result = asyncio.run(QzoneCommands(gateway).execute('/qzone post private-content'))
    assert result == '发表 QQ 空间说说失败（或请求超时，结果未知），系统不会自动重试。请先手动检查空间是否已发出，确认未发出后再重发。'
    gateway.send_qzone_msg.assert_awaited_once_with('private-content', ugc_right=64)
    warning.assert_called_once_with('[QQ空间发表失败] error_type={}', 'SelfGatewayError')


@pytest.mark.parametrize('error', [RuntimeError('unexpected'), asyncio.CancelledError()])
def test_other_errors_and_cancellation_propagate(gateway, error):
    gateway.send_qzone_msg.side_effect = error
    with pytest.raises(type(error)):
        asyncio.run(QzoneCommands(gateway).execute('/qzone post 虚构正文'))
    gateway.send_qzone_msg.assert_awaited_once()
