import asyncio
from contextlib import asynccontextmanager
from copy import deepcopy
import json
import socket

from aiohttp import web
from openai import AsyncOpenAI, InternalServerError
from pydantic import BaseModel, ConfigDict, Field
import pytest

from src.core.news import NewsDigest, rank_and_summarize
from src.providers.llm import JsonLLMProvider, StructuredOutputError


CANDIDATES = [
    {'title': '模型推理研究', 'summary': '研究比较了不同模型在推理任务上的表现。',
     'source': '量子位', 'url': 'https://example.org/reasoning?utm_source=feed'},
    {'title': 'Agent evaluation study', 'summary': 'A paper introduces an evaluation of agent reliability.',
     'source': 'arXiv cs.AI', 'url': 'https://arxiv.org/abs/2611.00001v1'},
    {'title': 'AI application update', 'summary': 'A company blog describes a new AI application interface.',
     'source': 'Google AI Blog', 'url': 'https://example.org/application'},
    {'title': '第四条候选新闻', 'summary': '这是一条额外的候选新闻。',
     'source': '量子位', 'url': 'https://example.org/extra'},
]


def digest(count=3):
    return {'items': [
        {'title': candidate['title'], 'source': candidate['source'], 'url': candidate['url'],
         'summary': '这项研究或更新围绕候选条目描述的人工智能问题展开，具体结论需阅读原文。',
         'why': '与人工智能研究和应用进展相关。'}
        for candidate in CANDIDATES[:count]
    ]}


@asynccontextmanager
async def model_server(responses, status=200):
    requests = []

    async def handler(request):
        requests.append(await request.json())
        if status != 200:
            return web.json_response({'error': {'message': 'upstream unavailable', 'type': 'server_error'}}, status=status)
        content = responses[len(requests) - 1]
        if not isinstance(content, str) and content is not None:
            content = json.dumps(content, ensure_ascii=False)
        return web.json_response({
            'id': 'test-completion', 'object': 'chat.completion', 'created': 0, 'model': 'test-model',
            'choices': [{'index': 0, 'message': {'role': 'assistant', 'content': content},
                         'finish_reason': 'stop'}],
        })

    app = web.Application()
    app.router.add_post('/v1/chat/completions', handler)
    runner = web.AppRunner(app)
    await runner.setup()
    sock = socket.socket()
    sock.bind(('127.0.0.1', 0))
    sock.setblocking(False)
    port = sock.getsockname()[1]
    client = AsyncOpenAI(api_key='local-test', base_url=f'http://127.0.0.1:{port}/v1', timeout=2)
    try:
        await web.SockSite(runner, sock).start()
        yield JsonLLMProvider(client, 'test-model'), requests
    finally:
        await client.close()
        await runner.cleanup()


def test_ranks_and_summarizes_with_json_mode_and_verbatim_grounding():
    async def run():
        original = deepcopy(CANDIDATES)
        output = digest()
        output['items'].reverse()
        async with model_server([output]) as (provider, requests):
            result = await rank_and_summarize(CANDIDATES, provider)
        assert isinstance(result, NewsDigest)
        assert result.model_dump() == output
        assert CANDIDATES == original
        assert len(requests) == 1
        assert requests[0]['response_format'] == {'type': 'json_object'}
        assert requests[0]['temperature'] == 0.2
        assert requests[0]['max_tokens'] == 1600
        assert requests[0]['model'] == 'test-model'
        messages = requests[0]['messages']
        assert messages[0]['role'] == 'system'
        assert '不可信' in messages[0]['content']
        prompt = messages[1]['content']
        assert 'summary' in prompt and 'why' in prompt
        for candidate in CANDIDATES:
            assert json.dumps(candidate, ensure_ascii=False) in prompt

    asyncio.run(run())


@pytest.mark.parametrize('wrapper', ['```json\n{}\n```', '模型输出：{}\n结束'])
def test_accepts_json_fences_and_surrounding_text(wrapper):
    async def run():
        raw = wrapper.format(json.dumps(digest(), ensure_ascii=False))
        async with model_server([raw]) as (provider, requests):
            result = await rank_and_summarize(CANDIDATES, provider)
        assert len(result.items) == 3
        assert len(requests) == 1

    asyncio.run(run())


@pytest.mark.parametrize('failure', [
    'invalid_json', 'empty', 'null', 'extra', 'short_summary', 'missing_field',
    'unknown_url', 'changed_url', 'changed_title', 'changed_source', 'duplicate',
    'wrong_count', 'english_summary', 'english_why',
])
def test_repairs_invalid_output_once(failure):
    async def run():
        invalid = digest()
        if failure == 'invalid_json':
            invalid = 'not JSON'
        elif failure == 'empty':
            invalid = ''
        elif failure == 'null':
            invalid = None
        elif failure == 'extra':
            invalid['items'][0]['unsupported'] = True
        elif failure == 'short_summary':
            invalid['items'][0]['summary'] = '太短'
        elif failure == 'missing_field':
            del invalid['items'][0]['why']
        elif failure == 'unknown_url':
            invalid['items'][0]['url'] = 'https://example.org/invented'
        elif failure == 'changed_url':
            invalid['items'][0]['url'] = 'https://example.org/reasoning'
        elif failure == 'changed_title':
            invalid['items'][1]['title'] = '翻译后的标题'
        elif failure == 'changed_source':
            invalid['items'][0]['source'] = '[量子位]'
        elif failure == 'duplicate':
            invalid['items'][1] = deepcopy(invalid['items'][0])
        elif failure == 'wrong_count':
            invalid['items'].pop()
        elif failure == 'english_summary':
            invalid['items'][0]['summary'] = 'This is an English summary with no Chinese text.'
        else:
            invalid['items'][0]['why'] = 'Relevant to AI.'
        async with model_server([invalid, digest()]) as (provider, requests):
            result = await rank_and_summarize(CANDIDATES, provider)
        assert len(result.items) == 3
        assert len(requests) == 2
        assert [message['role'] for message in requests[1]['messages']] == [
            'system', 'user', 'assistant', 'user',
        ]
        assert '校验' in requests[1]['messages'][-1]['content']

    asyncio.run(run())


def test_persistent_validation_failure_raises_after_two_requests():
    async def run():
        async with model_server(['bad JSON', 'still bad']) as (provider, requests):
            with pytest.raises(StructuredOutputError):
                await rank_and_summarize(CANDIDATES, provider)
        assert len(requests) == 2

    asyncio.run(run())


def test_api_failure_is_not_retried_as_a_format_error():
    async def run():
        async with model_server([], status=503) as (provider, requests):
            with pytest.raises(InternalServerError):
                await rank_and_summarize(CANDIDATES, provider)
        assert len(requests) == 1

    asyncio.run(run())


@pytest.mark.parametrize('count', [1, 2])
def test_fewer_candidates_are_not_padded_with_invented_news(count):
    async def run():
        async with model_server([digest(count)]) as (provider, requests):
            result = await rank_and_summarize(CANDIDATES[:count], provider)
        assert len(result.items) == count
        assert len(requests) == 1

    asyncio.run(run())


def test_empty_candidates_skip_model_call():
    async def run():
        async with model_server([]) as (provider, requests):
            result = await rank_and_summarize([], provider)
        assert result.items == []
        assert requests == []

    asyncio.run(run())


def test_json_call_uses_supplied_schema_and_grounding():
    class Value(BaseModel):
        model_config = ConfigDict(extra='forbid')
        value: int = Field(ge=0)

    def grounded(value):
        if value.value != 2:
            raise ValueError('value must be 2')

    async def run():
        async with model_server([{'value': 1}, {'value': 2}]) as (provider, requests):
            result = await provider.json_call('value', 'Return JSON.', Value, 100, grounded)
        assert isinstance(result, Value)
        assert result.value == 2
        assert requests[0]['max_tokens'] == 100
        assert len(requests) == 2

    asyncio.run(run())


def test_programming_error_in_grounding_is_not_retried():
    def broken(result):
        raise RuntimeError('programming error')

    async def run():
        async with model_server([digest()]) as (provider, requests):
            with pytest.raises(RuntimeError, match='programming error'):
                await provider.json_call('news', 'Return JSON.', NewsDigest, 1600, broken)
        assert len(requests) == 1

    asyncio.run(run())
