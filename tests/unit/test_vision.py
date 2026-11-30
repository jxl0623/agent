import asyncio
import base64
import json
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock

import pytest
from openai import APIError, AsyncOpenAI

from src.providers.vision import VisionError, VisionOutput, VisionProvider


VALID = {
    "caption": "一只猫坐在窗边。",
    "key_points": ["猫坐在窗台", "窗外有树"],
    "ocr_text": None,
}
IMAGE = b"synthetic-image-bytes"


def response(content, *, prompt_tokens=31, completion_tokens=17):
    usage = None
    if prompt_tokens is not None or completion_tokens is not None:
        usage = SimpleNamespace(
            prompt_tokens=prompt_tokens,
            completion_tokens=completion_tokens,
        )
    return SimpleNamespace(
        choices=[SimpleNamespace(message=SimpleNamespace(content=content))],
        usage=usage,
    )


def make_provider(*responses, timeout=30, temperature=0.2, max_tokens=800):
    client = MagicMock(spec=AsyncOpenAI)
    client.with_options.return_value = client
    client.chat.completions.create = AsyncMock(side_effect=responses)
    provider = VisionProvider(
        client,
        "test-vision-model",
        timeout=timeout,
        temperature=temperature,
        max_tokens=max_tokens,
    )
    return provider, client


def test_describe_sends_data_url_and_returns_structured_output(monkeypatch):
    async def run():
        payload = dict(VALID, ocr_text="营业时间：09:00")
        provider, client = make_provider(
            response(json.dumps(payload, ensure_ascii=False)),
            timeout=12,
            temperature=0.4,
            max_tokens=600,
        )
        times = iter([10.0, 10.025])
        monkeypatch.setattr("src.providers.vision.time.perf_counter", lambda: next(times))

        result = await provider.describe(IMAGE, "image/png", "请描述图片")

        assert isinstance(result, VisionOutput)
        assert result.caption == "一只猫坐在窗边。"
        assert result.key_points == ("猫坐在窗台", "窗外有树")
        assert result.ocr_text == "营业时间：09:00"
        assert result.latency_ms == pytest.approx(25.0)
        assert result.prompt_tokens == 31
        assert result.completion_tokens == 17
        client.with_options.assert_called_once_with(timeout=12, max_retries=0)
        request = client.chat.completions.create.await_args.kwargs
        assert request["model"] == "test-vision-model"
        assert request["temperature"] == 0.4
        assert request["max_tokens"] == 600
        assert request["response_format"] == {"type": "json_object"}
        assert request["messages"][1]["content"][0] == {
            "type": "text", "text": "请描述图片"
        }
        image_part = request["messages"][1]["content"][1]
        assert image_part["type"] == "image_url"
        assert image_part["image_url"]["url"] == "data:image/png;base64," + base64.b64encode(IMAGE).decode()

    asyncio.run(run())


def test_strips_markdown_json_fence_and_normalizes_empty_ocr():
    async def run():
        payload = dict(VALID, ocr_text="   ")
        provider, _ = make_provider(response("```json\n" + json.dumps(payload, ensure_ascii=False) + "\n```"))
        result = await provider.describe(IMAGE, "image/webp", "提取图像信息")
        assert result.ocr_text is None
        assert result.key_points == tuple(VALID["key_points"])

    asyncio.run(run())


def test_omitted_ocr_text_defaults_to_none():
    async def run():
        payload = {
            "caption": VALID["caption"],
            "key_points": VALID["key_points"],
        }
        provider, _ = make_provider(response(json.dumps(payload, ensure_ascii=False)))
        result = await provider.describe(IMAGE, "image/png", "描述图片")
        assert result.ocr_text is None

    asyncio.run(run())


@pytest.mark.parametrize("invalid", [
    dict(VALID, key_points=[]),
    dict(VALID, key_points=["要点"] * 6),
    dict(VALID, extra_field="forbidden"),
    dict(VALID, caption="An English caption."),
    dict(VALID, caption="一" * 501),
])
def test_repairs_invalid_schema_once_and_includes_both_usage_records(invalid):
    async def run():
        provider, client = make_provider(
            response(json.dumps(invalid, ensure_ascii=False), prompt_tokens=20, completion_tokens=4),
            response(json.dumps(VALID, ensure_ascii=False), prompt_tokens=25, completion_tokens=7),
        )
        result = await provider.describe(IMAGE, "image/jpeg", "描述并识别文字")
        requests = client.chat.completions.create.await_args_list
        assert len(requests) == 2
        assert requests[1].kwargs["messages"][-2] == {
            "role": "assistant", "content": json.dumps(invalid, ensure_ascii=False)
        }
        assert "修正" in requests[1].kwargs["messages"][-1]["content"]
        assert result.prompt_tokens == 45
        assert result.completion_tokens == 11

    asyncio.run(run())


def test_two_invalid_responses_raise_vision_error_without_logging_model_text(caplog):
    async def run():
        model_text = "MODEL_PRIVATE_BODY"
        provider, client = make_provider(response(model_text), response("still invalid"))
        with pytest.raises(VisionError, match="response is invalid"):
            await provider.describe(IMAGE, "image/png", "描述图片")
        assert client.chat.completions.create.await_count == 2
        assert model_text not in caplog.text

    asyncio.run(run())


def test_timeout_is_converted_to_vision_error():
    async def run():
        provider, client = make_provider(TimeoutError("private timeout detail"))
        with pytest.raises(VisionError, match="timed out") as error:
            await provider.describe(IMAGE, "image/png", "描述图片")
        assert error.value.__cause__ is None
        assert client.chat.completions.create.await_count == 1

    asyncio.run(run())


def test_api_error_is_converted_without_exposing_error_body(caplog):
    async def run():
        api_error = APIError(
            "private API detail",
            request=MagicMock(),
            body=None,
        )
        provider, client = make_provider(api_error)
        with pytest.raises(VisionError, match="API request failed"):
            await provider.describe(IMAGE, "image/png", "描述图片")
        assert client.chat.completions.create.await_count == 1
        assert "private API detail" not in caplog.text

    asyncio.run(run())


@pytest.mark.parametrize("image,mime", [(b"", "image/png"), (IMAGE, "image/bmp")])
def test_invalid_input_fails_before_api_call(image, mime):
    async def run():
        provider, client = make_provider()
        with pytest.raises(VisionError):
            await provider.describe(image, mime, "描述图片")
        client.chat.completions.create.assert_not_awaited()

    asyncio.run(run())


@pytest.mark.parametrize("mime", ["image/png", "image/jpeg", "image/webp", "image/gif"])
def test_supported_mime_types_are_accepted(mime):
    async def run():
        provider, client = make_provider(response(json.dumps(VALID, ensure_ascii=False)))
        assert await provider.describe(IMAGE, mime, "描述图片")
        request = client.chat.completions.create.await_args.kwargs
        assert request["temperature"] == 0.2
        assert request["max_tokens"] == 800

    asyncio.run(run())


def test_missing_usage_is_reported_as_none():
    async def run():
        provider, _ = make_provider(response(json.dumps(VALID, ensure_ascii=False), prompt_tokens=None, completion_tokens=None))
        result = await provider.describe(IMAGE, "image/png", "描述图片")
        assert result.prompt_tokens is None
        assert result.completion_tokens is None

    asyncio.run(run())