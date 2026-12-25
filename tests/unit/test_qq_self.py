import asyncio
from unittest.mock import AsyncMock

import pytest

from src.channels.qq_self import NapCatSelfGateway, SelfGatewayError


def test_gateway_actions_fields_defaults_and_numeric_parameter():
    calls = []
    async def call(action, params):
        calls.append((action, params))
        data = {
            'get_login_info': {'user_id': 20002, 'nickname': '虚构助手'},
            'get_status': {'online': True, 'status': 0},
            'get_stranger_info': {'nick': '虚构昵称', 'long_nick': '虚构签名', 'qqLevel': 2, 'reg_time': 1000},
            'get_qzone_profile': {'name': '虚构空间', 'description': '说明'},
            'get_qzone_msg_list': {'msglist': [{'content': str(i), 'time': i, 'is_private': True,
                                            'comment_num': 0, 'images': []} for i in range(8)]},
        }[action]
        return {'retcode': 0, 'data': data}
    async def scenario():
        gateway = NapCatSelfGateway(call)
        assert await gateway.login_info() == {'user_id': '20002', 'nickname': '虚构助手'}
        assert await gateway.status() == {'online': True}
        assert await gateway.stranger_info('20002') == dict(nickname='虚构昵称', signature='虚构签名',
                                                          qq_level=2, registered_at=1000)
        assert (await gateway.qzone_profile())['name'] == '虚构空间'
        posts = await gateway.qzone_posts()
        assert len(posts) == 5
        assert set(posts[0]) == {'content', 'time', 'is_private', 'comment_num'}
    asyncio.run(scenario())
    assert calls == [('get_login_info', {}), ('get_status', {}),
                     ('get_stranger_info', {'user_id': 20002}), ('get_qzone_profile', {}),
                     ('get_qzone_msg_list', {'pos': 0, 'num': 5})]


@pytest.mark.parametrize('values', [dict(longNick='签', regTime=100), dict(long_nick='签', reg_time=100)])
def test_gateway_camel_and_snake(values):
    gateway = NapCatSelfGateway(AsyncMock(return_value={'data': values}))
    result = asyncio.run(gateway.stranger_info('20002'))
    assert result['signature'] == '签' and result['registered_at'] == 100


def test_gateway_missing_fields_and_status_never_uses_numeric_status():
    gateway = NapCatSelfGateway(AsyncMock(return_value={'data': {'status': 10}}))
    assert asyncio.run(gateway.status()) == {'online': None}
    assert asyncio.run(gateway.qzone_posts()) == []
    assert asyncio.run(gateway.stranger_info('20002'))['signature'] == ''


@pytest.mark.parametrize('fault', [RuntimeError('private-fault-marker'), TimeoutError('private-fault-marker')])
def test_gateway_failure_sanitized(fault):
    gateway = NapCatSelfGateway(AsyncMock(side_effect=fault))
    with pytest.raises(SelfGatewayError, match='^get_login_info_failed$') as error:
        asyncio.run(gateway.login_info())
    assert 'private-fault-marker' not in str(error.value)


@pytest.mark.parametrize('response', [{'retcode': 1, 'data': {'private': 'private-fault-marker'}}, {'data': []}, {}])
def test_gateway_invalid_response(response):
    with pytest.raises(SelfGatewayError):
        asyncio.run(NapCatSelfGateway(AsyncMock(return_value=response)).qzone_profile())


def test_gateway_all_calls_have_eight_second_deadline(monkeypatch):
    deadlines = []
    async def wait_for(awaitable, timeout):
        deadlines.append(timeout)
        return await awaitable
    monkeypatch.setattr('src.channels.qq_self.asyncio.wait_for', wait_for)
    gateway = NapCatSelfGateway(AsyncMock(return_value={'data': {}}))
    async def scenario():
        await gateway.login_info()
        await gateway.status()
        await gateway.stranger_info('20002')
        await gateway.qzone_profile()
        await gateway.qzone_posts()
    asyncio.run(scenario())
    assert deadlines == [8] * 5


@pytest.mark.parametrize('right', [None, 1, 4, 64])
def test_send_qzone_payload_visibility_and_deadline(monkeypatch, right):
    deadlines = []
    async def wait_for(awaitable, timeout):
        deadlines.append(timeout)
        return await awaitable
    monkeypatch.setattr('src.channels.qq_self.asyncio.wait_for', wait_for)
    call = AsyncMock(return_value={'retcode': 0, 'data': {'tid': 'fictional-tid', 'time': 123}})
    kwargs = {} if right is None else {'ugc_right': right}
    result = asyncio.run(NapCatSelfGateway(call).send_qzone_msg('  虚构正文\n第二行  ', **kwargs))
    assert result == {'tid': 'fictional-tid', 'time': 123}
    call.assert_awaited_once_with('send_qzone_msg', {'content': '虚构正文\n第二行',
                                                  'ugc_right': 64 if right is None else right})
    assert deadlines == [8]


@pytest.mark.parametrize('data,expected', [({}, {'tid': '', 'time': 0}),
    ({'tid': 42, 'time': True}, {'tid': '42', 'time': 0}),
    ({'tid': None, 'time': '123'}, {'tid': '', 'time': 0}),
    ({'tid': False, 'time': None}, {'tid': '', 'time': 0}),
    ({'tid': 'id', 'time': 0}, {'tid': 'id', 'time': 0})])
def test_send_qzone_normalizes_result(data, expected):
    call = AsyncMock(return_value={'data': data})
    assert asyncio.run(NapCatSelfGateway(call).send_qzone_msg('虚构')) == expected
    call.assert_awaited_once()


@pytest.mark.parametrize('content,right', [(None, 64), (1, 64), ('', 64), (' \n\t', 64), ('字' * 2001, 64),
    ('正文', 16), ('正文', 128), ('正文', 99), ('正文', True), ('正文', False), ('正文', '64'), ('正文', 64.0)])
def test_send_qzone_invalid_parameters_never_call_transport(content, right):
    call = AsyncMock()
    with pytest.raises(ValueError):
        asyncio.run(NapCatSelfGateway(call).send_qzone_msg(content, ugc_right=right))
    call.assert_not_called()


def test_send_qzone_accepts_exact_limit_after_strip():
    call = AsyncMock(return_value={'data': {}})
    asyncio.run(NapCatSelfGateway(call).send_qzone_msg('  ' + '字' * 2000 + '\n'))
    assert call.await_args.args[1] == {'content': '字' * 2000, 'ugc_right': 64}
    call.assert_awaited_once()


@pytest.mark.parametrize('fault', [RuntimeError('private-response'), TimeoutError('private-response'),
                                   {'retcode': 1, 'data': {'detail': 'private-response'}}, {'data': []}, {}])
def test_send_qzone_failure_is_sanitized_and_never_retried(fault):
    call = AsyncMock(**({'side_effect': fault} if isinstance(fault, Exception) else {'return_value': fault}))
    with pytest.raises(SelfGatewayError) as caught:
        asyncio.run(NapCatSelfGateway(call).send_qzone_msg('private-content'))
    assert str(caught.value) == 'send_qzone_msg_failed'
    assert caught.value.__cause__ is None
    call.assert_awaited_once_with('send_qzone_msg', {'content': 'private-content', 'ugc_right': 64})


def test_send_qzone_timeout_does_not_resubmit(monkeypatch):
    deadlines = []
    async def timeout(awaitable, timeout):
        deadlines.append(timeout)
        await awaitable
        raise TimeoutError('private-timeout-detail')
    monkeypatch.setattr('src.channels.qq_self.asyncio.wait_for', timeout)
    call = AsyncMock(return_value={'data': {}})
    with pytest.raises(SelfGatewayError, match='^send_qzone_msg_failed$'):
        asyncio.run(NapCatSelfGateway(call).send_qzone_msg('private-content'))
    assert deadlines == [8]
    call.assert_awaited_once()
