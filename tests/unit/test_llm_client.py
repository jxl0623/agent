import asyncio

import pytest

from src.llm.client import LLMClient, LLMError


class _Message:
    def __init__(self, content):
        self.content = content


class _Choice:
    def __init__(self, content):
        self.message = _Message(content)


class _Response:
    def __init__(self, content):
        self.choices = [_Choice(content)]


class _Completions:
    def __init__(self, *, response=None, error=None):
        self.response = response
        self.error = error
        self.last_kwargs = None

    async def create(self, **kwargs):
        self.last_kwargs = kwargs
        if self.error:
            raise self.error
        return self.response


class _Chat:
    def __init__(self, completions):
        self.completions = completions


class _FakeOpenAI:
    def __init__(self, completions):
        self.chat = _Chat(completions)


def _client_with(completions):
    client = LLMClient()
    client.client = _FakeOpenAI(completions)
    return client


def test_chat_returns_content():
    completions = _Completions(response=_Response("你好"))
    client = _client_with(completions)

    reply = asyncio.run(client.chat([{"role": "user", "content": "hi"}]))

    assert reply == "你好"
    assert completions.last_kwargs["model"] == client.model


def test_chat_with_context_builds_system_and_history():
    completions = _Completions(response=_Response("ok"))
    client = _client_with(completions)

    reply = asyncio.run(
        client.chat_with_context("现在", [{"role": "user", "content": "之前"}])
    )

    messages = completions.last_kwargs["messages"]
    assert reply == "ok"
    assert messages[0]["role"] == "system"
    assert messages[1] == {"role": "user", "content": "之前"}
    assert messages[-1] == {"role": "user", "content": "现在"}


def test_chat_raises_llm_error_on_failure():
    client = _client_with(_Completions(error=RuntimeError("boom")))

    with pytest.raises(LLMError) as exc:
        asyncio.run(client.chat([{"role": "user", "content": "hi"}]))

    # 原始异常保留在异常链里，便于排查（日志含完整堆栈）
    assert isinstance(exc.value.__cause__, RuntimeError)
