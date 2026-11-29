"""M2.5-1 offline spike: NcatBot image segments and OpenAI-compatible vision input.

This file is deliberately standalone. It never starts NcatBot, opens QQ, writes the
project database, or persists images outside a temporary directory.
"""

from __future__ import annotations

import argparse
import asyncio
import base64
import hashlib
import json
import mimetypes
import os
import re
import tempfile
import time
import urllib.request
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Awaitable, Callable

from ncatbot.types import Image, MessageArray

MAX_IMAGES = 4
REMOTE_VISION_IMAGE_URL = "https://httpbin.org/image/png"
SYNTHETIC_PNG = base64.b64decode(
    "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mNk"
    "YAAAAAYAAjCB0C8AAAAASUVORK5CYII="
)


@dataclass(frozen=True)
class ImageProbe:
    index: int
    file: str
    url: str | None
    file_id: str | None
    file_size: int | None
    file_name: str | None


@dataclass(frozen=True)
class ImageMaterial:
    index: int
    data: bytes
    mime: str
    source: str
    sha256: str


@dataclass(frozen=True)
class VisionResult:
    mode: str
    supported: bool
    latency_ms: float
    description: str | None
    error_type: str | None = None
    error_message: str | None = None


class MockEvent:
    """Small event-shaped object to verify the async event API without a bot."""

    def __init__(self, message: MessageArray) -> None:
        self.message = message

    async def get_attachments(self) -> Any:
        return self.message.get_attachments()


def load_dotenv(path: Path = Path(".env")) -> None:
    """Load only unset process variables so the real spike can run from the worktree."""
    if not path.is_file():
        return
    for raw_line in path.read_text(encoding="utf-8").splitlines():
        line = raw_line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        name, value = line.split("=", 1)
        name = name.strip()
        value = value.strip()
        if not re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]*", name) or name in os.environ:
            continue
        if len(value) >= 2 and value[0] == value[-1] and value[0] in "\"'":
            value = value[1:-1]
        os.environ[name] = value


def probe_message(message: MessageArray) -> tuple[str, list[ImageProbe], int]:
    """Extract text and raw image fields without downloading anything."""
    images = message.filter_image()
    probes = [
        ImageProbe(
            index=index,
            file=image.file,
            url=image.url,
            file_id=image.file_id,
            file_size=image.file_size,
            file_name=image.file_name,
        )
        for index, image in enumerate(images)
    ]
    accepted = min(len(probes), MAX_IMAGES)
    return message.text, probes, accepted


def _mime_for(name: str | None, data: bytes) -> str:
    if data.startswith(b"\x89PNG\r\n\x1a\n"):
        return "image/png"
    if data.startswith(b"\xff\xd8\xff"):
        return "image/jpeg"
    if data.startswith((b"GIF87a", b"GIF89a")):
        return "image/gif"
    if data.startswith(b"RIFF") and data[8:12] == b"WEBP":
        return "image/webp"
    guessed, _ = mimetypes.guess_type(name or "")
    if guessed and guessed.startswith("image/"):
        return guessed
    return "application/octet-stream"


def _safe_name(probe: ImageProbe) -> str:
    raw = probe.file_name or Path(probe.file).name or f"image-{probe.index + 1}"
    return re.sub(r"[^A-Za-z0-9._-]", "_", raw) or f"image-{probe.index + 1}"


async def _download_url(url: str, timeout: float = 10.0) -> bytes:
    def fetch() -> bytes:
        request = urllib.request.Request(url, headers={"User-Agent": "m2-5-vision-spike/1"})
        with urllib.request.urlopen(request, timeout=timeout) as response:
            return response.read()

    return await asyncio.to_thread(fetch)


async def materialize_image(
    probe: ImageProbe,
    dest_dir: Path,
    *,
    url_downloader: Callable[[str], Awaitable[bytes]] = _download_url,
) -> ImageMaterial:
    """Resolve a local file or URL into bytes; file_id alone is intentionally unresolved."""
    local_path = Path(probe.file) if probe.file else None
    if local_path and local_path.is_file():
        data = await asyncio.to_thread(local_path.read_bytes)
        source = "file"
    else:
        candidate = probe.url or (probe.file if probe.file.startswith(("http://", "https://")) else None)
        if not candidate:
            raise ValueError("image has no local file or URL; file_id alone needs the event API")
        data = await url_downloader(candidate)
        source = "url"

    if not data:
        raise ValueError("image download returned empty bytes")
    if probe.file_size is not None and probe.file_size != len(data):
        raise ValueError("image file_size does not match downloaded bytes")

    dest_dir.mkdir(parents=True, exist_ok=True)
    target = dest_dir / _safe_name(probe)
    await asyncio.to_thread(target.write_bytes, data)
    return ImageMaterial(
        index=probe.index,
        data=data,
        mime=_mime_for(probe.file_name or probe.file, data),
        source=source,
        sha256=hashlib.sha256(data).hexdigest(),
    )


def data_url(material: ImageMaterial) -> str:
    encoded = base64.b64encode(material.data).decode("ascii")
    return f"data:{material.mime};base64,{encoded}"


def _safe_error(error: BaseException) -> str:
    status_code = getattr(error, "status_code", None)
    return f"HTTP {status_code}" if isinstance(status_code, int) else "request failed"


async def mock_vision(material: ImageMaterial, prompt: str) -> VisionResult:
    started = time.perf_counter()
    await asyncio.sleep(0)
    description = "这是一张合成的 1×1 像素 PNG 图片；当前仅用于验证图片字节、MIME 和 data URL 编码链路。"
    return VisionResult(
        mode="mock",
        supported=True,
        latency_ms=(time.perf_counter() - started) * 1000,
        description=description,
    )


async def real_vision(
    material: ImageMaterial,
    prompt: str,
    *,
    image_url: str | None = None,
) -> VisionResult:
    """Call an OpenAI-compatible endpoint with either data URL or remote image URL."""
    from openai import AsyncOpenAI

    api_key = os.getenv("OPENAI_API_KEY") or os.getenv("YYAPI_API_KEY")
    if not api_key:
        raise RuntimeError("missing OPENAI_API_KEY or YYAPI_API_KEY")
    base_url = os.getenv("OPENAI_BASE_URL", "https://www.yyapi.cloud/v1")
    model = os.getenv("OPENAI_MODEL", "claude-sonnet-5")
    started = time.perf_counter()
    client = AsyncOpenAI(api_key=api_key, base_url=base_url)
    try:
        response = await client.chat.completions.create(
            model=model,
            temperature=0,
            max_tokens=300,
            messages=[
                {
                    "role": "user",
                    "content": [
                        {"type": "text", "text": prompt},
                        {"type": "image_url", "image_url": {"url": image_url or data_url(material)}},
                    ],
                }
            ],
        )
        content = response.choices[0].message.content or ""
        return VisionResult(
            mode="real",
            supported=True,
            latency_ms=(time.perf_counter() - started) * 1000,
            description=content,
        )
    except Exception as error:
        return VisionResult(
            mode="real",
            supported=False,
            latency_ms=(time.perf_counter() - started) * 1000,
            description=None,
            error_type=type(error).__name__,
            error_message=_safe_error(error),
        )
    finally:
        await client.close()


def build_cases(temp_dir: Path) -> dict[str, MessageArray]:
    local_path = temp_dir / "synthetic.png"
    local_path.write_bytes(SYNTHETIC_PNG)
    return {
        "pure_image": MessageArray.from_list(
            [{"type": "image", "data": {"file": str(local_path), "file_name": "synthetic.png", "file_size": len(SYNTHETIC_PNG)}}]
        ),
        "mixed_text_image": MessageArray.from_list(
            [
                {"type": "text", "data": {"text": "请看这张图"}},
                {"type": "image", "data": {"file": str(local_path), "file_name": "synthetic.png", "file_size": len(SYNTHETIC_PNG)}},
            ]
        ),
        "five_images": MessageArray.from_list(
            [{"type": "image", "data": {"file": str(local_path), "file_name": f"synthetic-{index}.png"}} for index in range(5)]
        ),
        "url_image": MessageArray.from_list(
            [{"type": "image", "data": {"file": "remote.png", "url": "https://example.invalid/synthetic.png", "file_name": "remote.png"}}]
        ),
        "empty_fields": MessageArray.from_list(
            [{"type": "image", "data": {"file": "", "file_id": "mock-file-id", "file_name": None}}]
        ),
    }


async def run(real: bool) -> int:
    with tempfile.TemporaryDirectory(prefix="m2_5_vision_spike_") as raw_dir:
        temp_dir = Path(raw_dir)
        cases = build_cases(temp_dir)
        results: list[dict[str, Any]] = []

        for name, message in cases.items():
            text, probes, accepted = probe_message(message)
            event = MockEvent(message)
            attachments = await event.get_attachments()
            results.append(
                {
                    "case": name,
                    "text": text,
                    "image_count": len(probes),
                    "accepted_under_limit": accepted,
                    "attachment_count": len(attachments),
                    "fields": [probe.__dict__ for probe in probes],
                }
            )

        async def mock_url_downloader(url: str) -> bytes:
            assert url == "https://example.invalid/synthetic.png"
            return SYNTHETIC_PNG

        url_probe = probe_message(cases["url_image"])[1][0]
        url_material = await materialize_image(
            url_probe, temp_dir / "url-materialized", url_downloader=mock_url_downloader
        )
        pure_probe = probe_message(cases["pure_image"])[1][0]
        material = await materialize_image(pure_probe, temp_dir / "materialized")
        mock_result = await mock_vision(material, "请用中文描述图片，并说明不确定之处。")
        results.append(
            {
                "case": "url_materialize",
                "source": url_material.source,
                "mime": url_material.mime,
                "bytes": len(url_material.data),
                "sha256_prefix": url_material.sha256[:12],
            }
        )
        results.append(
            {
                "case": "materialize_and_mock_vision",
                "source": material.source,
                "mime": material.mime,
                "bytes": len(material.data),
                "sha256_prefix": material.sha256[:12],
                "mock": {
                    "supported": mock_result.supported,
                    "latency_ms": round(mock_result.latency_ms, 2),
                    "description_chars": len(mock_result.description or ""),
                },
            }
        )

        real_results: dict[str, VisionResult] = {}
        if real:
            prompt = "请用中文描述图片，并说明不确定之处。"
            for case, url in (
                ("real_vision_data_url", None),
                ("real_vision_remote_url", REMOTE_VISION_IMAGE_URL),
            ):
                result = await real_vision(material, prompt, image_url=url)
                real_results[case] = result
                results.append(
                    {
                        "case": case,
                        "supported": result.supported,
                        "latency_ms": round(result.latency_ms, 2),
                        "description_chars": len(result.description or ""),
                        "has_chinese": bool(re.search(r"[\u4e00-\u9fff]", result.description or "")),
                        "error_type": result.error_type,
                        "error_message": result.error_message,
                    }
                )

        assert results[0]["image_count"] == 1
        assert results[1]["text"] == "请看这张图"
        assert results[2]["image_count"] == 5 and results[2]["accepted_under_limit"] == MAX_IMAGES
        assert results[3]["attachment_count"] == 1
        assert results[4]["attachment_count"] == 0
        assert url_material.source == "url"
        assert material.data == SYNTHETIC_PNG
        assert mock_result.supported and mock_result.description and "合成" in mock_result.description
        print(json.dumps({"status": "pass", "results": results}, ensure_ascii=False, indent=2))
        if not real_results:
            print("real_vision: skipped (use --real with OPENAI_API_KEY or YYAPI_API_KEY)")
        elif not all(result.supported for result in real_results.values()):
            print("real_vision: one or more image_url forms failed; use text-only/degraded response")
        return 0


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--real", action="store_true", help="call the configured OpenAI-compatible vision endpoint")
    args = parser.parse_args()
    load_dotenv()
    return asyncio.run(run(args.real))


if __name__ == "__main__":
    raise SystemExit(main())


