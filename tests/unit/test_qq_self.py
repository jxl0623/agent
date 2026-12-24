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
