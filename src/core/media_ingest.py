"""Offline-first extraction and storage for inbound QQ images."""

from __future__ import annotations

import asyncio
import ipaddress
import socket
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
from typing import Any, Awaitable, Callable
from urllib.parse import urljoin, urlsplit

import aiohttp

from src.core.media import MediaStore


MAX_IMAGES = 4
MAX_IMAGE_BYTES = 10 * 1024 * 1024
DOWNLOAD_TIMEOUT_SECONDS = 10
MAX_REDIRECTS = 5
ALLOWED_MIME = frozenset({'image/png', 'image/jpeg', 'image/webp', 'image/gif'})
UNREADABLE_IMAGE = '收到图片但暂时无法读取'

UrlDownloader = Callable[[str, int], Awaitable[tuple[bytes, str | None]]]
HostResolver = Callable[[str, int], Awaitable[tuple[str, ...]]]


@dataclass(frozen=True)
class ImageIngestResult:
    position: int
    media_id: int | None
    fallback: str | None = None
    data: bytes | None = field(default=None, repr=False)
    mime: str | None = None


@dataclass(frozen=True)
class InboundMediaResult:
    text: str
    images: tuple[ImageIngestResult, ...]
    unprocessed_count: int

    @property
    def notices(self) -> tuple[str, ...]:
        failures = tuple(image.fallback for image in self.images if image.fallback)
        if self.unprocessed_count:
            return failures + (f'还有 {self.unprocessed_count} 张图片未处理',)
        return failures


def _field(segment: Any, name: str) -> Any:
    if isinstance(segment, dict):
        return segment.get(name)
    return getattr(segment, name, None)


def _mime_from_bytes(data: bytes) -> str | None:
    if data.startswith(b'\x89PNG\r\n\x1a\n'):
        return 'image/png'
    if data.startswith(b'\xff\xd8\xff'):
        return 'image/jpeg'
    if data.startswith((b'GIF87a', b'GIF89a')):
        return 'image/gif'
    if data.startswith(b'RIFF') and data[8:12] == b'WEBP':
        return 'image/webp'
    return None


def _http_url(value: Any) -> str | None:
    if not isinstance(value, str):
        return None
    candidate = value.strip()
    parsed = urlsplit(candidate)
    return candidate if parsed.scheme.lower() in {'http', 'https'} and parsed.netloc else None


async def _resolve_host(host: str, port: int) -> tuple[str, ...]:
    loop = asyncio.get_running_loop()
    records = await loop.getaddrinfo(host, port, type=socket.SOCK_STREAM)
    return tuple(dict.fromkeys(record[4][0] for record in records))


async def _public_addresses(url: str, resolver: HostResolver) -> tuple[str, ...]:
    parsed = urlsplit(url)
    if parsed.scheme.lower() not in {'http', 'https'} or not parsed.hostname:
        raise ValueError('image URL must use http or https')
    if parsed.username is not None or parsed.password is not None:
        raise ValueError('image URL must not contain credentials')
    try:
        port = parsed.port or (443 if parsed.scheme.lower() == 'https' else 80)
    except ValueError as exc:
        raise ValueError('image URL has an invalid port') from exc

    host = parsed.hostname.rstrip('.').lower()
    if not host or host == 'localhost' or host.endswith('.localhost') or '%' in host:
        raise ValueError('image URL host is not public')
    try:
        literal = ipaddress.ip_address(host)
        candidates = (str(literal),)
    except ValueError:
        try:
            candidates = await resolver(host.encode('idna').decode('ascii'), port)
        except (OSError, UnicodeError) as exc:
            raise ValueError('image URL host could not be resolved') from exc
    if not candidates:
        raise ValueError('image URL host has no addresses')

    addresses = []
    for candidate in candidates:
        try:
            address = ipaddress.ip_address(candidate)
        except ValueError as exc:
            raise ValueError('image URL resolved to an invalid address') from exc
        if isinstance(address, ipaddress.IPv6Address) and address.ipv4_mapped:
            address = address.ipv4_mapped
        if not address.is_global:
            raise ValueError('image URL host resolves to a non-global address')
        addresses.append(str(address))
    return tuple(dict.fromkeys(addresses))


class _PinnedResolver(aiohttp.abc.AbstractResolver):
    def __init__(self, addresses: tuple[str, ...]):
        self.addresses = addresses

    async def resolve(self, host, port=0, family=socket.AF_INET):
        records = []
        for value in self.addresses:
            address = ipaddress.ip_address(value)
            address_family = socket.AF_INET if address.version == 4 else socket.AF_INET6
            if family not in (socket.AF_UNSPEC, address_family):
                continue
            records.append({
                'hostname': host,
                'host': value,
                'port': port,
                'family': address_family,
                'proto': 0,
                'flags': socket.AI_NUMERICHOST,
            })
        if not records:
            raise OSError('no validated address matches the requested family')
        return records

    async def close(self):
        return None


def _response_values(response: Any) -> tuple[Any, Any, Any]:
    payload = getattr(response, 'data', response)
    if isinstance(payload, dict) and 'data' in payload:
        payload = payload['data']
    if isinstance(payload, dict):
        return payload.get('file'), payload.get('url'), payload.get('file_size')
    return getattr(payload, 'file', None), getattr(payload, 'url', None), getattr(payload, 'file_size', None)


class InboundMediaIngestor:
    def __init__(
        self,
        store: MediaStore,
        *,
        url_downloader: UrlDownloader | None = None,
        host_resolver: HostResolver | None = None,
        allowed_local_roots: tuple[str | Path, ...] = (),
    ):
        self.store = store
        self.url_downloader = url_downloader or self._download_url
        self.host_resolver = host_resolver or _resolve_host
        self.allowed_local_roots = tuple(Path(root).resolve() for root in allowed_local_roots)

    async def ingest(
        self, event: Any, user_id: str, occurred_at: datetime, *, max_images: int = MAX_IMAGES,
    ) -> InboundMediaResult:
        if not isinstance(max_images, int) or isinstance(max_images, bool) or not 0 <= max_images <= MAX_IMAGES:
            raise ValueError(f'max_images must be between 0 and {MAX_IMAGES}')
        message = getattr(event, 'message', None)
        text = getattr(message, 'text', None)
        if not isinstance(text, str):
            text = getattr(event, 'raw_message', '') or ''
        segments = message.filter_image() if message is not None else []
        accepted = segments[:max_images]
        results = []
        for position, segment in enumerate(accepted):
            try:
                data, response_mime, expected_size = await self._materialize(event, segment)
                if not data or len(data) > MAX_IMAGE_BYTES:
                    raise ValueError('image size is invalid')
                if expected_size is not None and int(expected_size) != len(data):
                    raise ValueError('image size does not match metadata')
                mime = _mime_from_bytes(data)
                if mime not in ALLOWED_MIME:
                    raise ValueError('unsupported image content')
                if response_mime is not None:
                    response_mime = response_mime.split(';', 1)[0].strip().lower()
                    if response_mime not in ALLOWED_MIME or response_mime != mime:
                        raise ValueError('unsupported image MIME')
                media_id = self.store.add(
                    user_id, None, position, data, mime, occurred_at,
                )
                results.append(ImageIngestResult(
                    position, media_id, data=data, mime=mime,
                ))
            except Exception:
                results.append(ImageIngestResult(position, None, UNREADABLE_IMAGE))
        return InboundMediaResult(
            text=text,
            images=tuple(results),
            unprocessed_count=max(0, len(segments) - len(accepted)),
        )

    async def _materialize(self, event: Any, segment: Any) -> tuple[bytes, str | None, Any]:
        file_value = _field(segment, 'file')
        url_value = _field(segment, 'url')
        expected_size = _field(segment, 'file_size')
        if expected_size is not None and int(expected_size) > MAX_IMAGE_BYTES:
            raise ValueError('image exceeds size limit')

        local = await self._read_local(file_value)
        if local is not None:
            return local, None, expected_size

        url = _http_url(url_value) or _http_url(file_value)
        if url is not None:
            data, mime = await self._fetch_url(url)
            return data, mime, expected_size

        file_id = _field(segment, 'file_id')
        if not file_id:
            raise ValueError('image has no readable source')
        api = getattr(event, 'api', None)
        response = await asyncio.wait_for(
            api.get_file(str(file_id)), timeout=DOWNLOAD_TIMEOUT_SECONDS,
        )
        resolved_file, resolved_url, resolved_size = _response_values(response)
        if expected_size is None:
            expected_size = resolved_size
        local = await self._read_local(resolved_file)
        if local is not None:
            return local, None, expected_size
        url = _http_url(resolved_url) or _http_url(resolved_file)
        if url is None:
            raise ValueError('platform image response has no usable file')
        data, mime = await self._fetch_url(url)
        return data, mime, expected_size

    async def _read_local(self, value: Any) -> bytes | None:
        if not isinstance(value, str) or not value:
            return None
        path = Path(value)
        if not path.is_file():
            return None
        path = path.resolve()
        if not any(path.is_relative_to(root) for root in self.allowed_local_roots):
            raise ValueError('local image path is outside allowed roots')
        if path.stat().st_size > MAX_IMAGE_BYTES:
            raise ValueError('image exceeds size limit')
        return await asyncio.to_thread(path.read_bytes)

    async def _fetch_url(self, url: str) -> tuple[bytes, str | None]:
        await _public_addresses(url, self.host_resolver)
        return await asyncio.wait_for(
            self.url_downloader(url, MAX_IMAGE_BYTES),
            timeout=DOWNLOAD_TIMEOUT_SECONDS,
        )

    async def _download_url(self, url: str, max_bytes: int) -> tuple[bytes, str | None]:
        timeout = aiohttp.ClientTimeout(total=DOWNLOAD_TIMEOUT_SECONDS)
        current_url = url
        for redirect_count in range(MAX_REDIRECTS + 1):
            addresses = await _public_addresses(current_url, self.host_resolver)
            connector = aiohttp.TCPConnector(
                resolver=_PinnedResolver(addresses), use_dns_cache=False,
            )
            async with aiohttp.ClientSession(timeout=timeout, connector=connector) as session:
                async with session.get(current_url, allow_redirects=False) as response:
                    if 300 <= response.status < 400:
                        location = response.headers.get('Location')
                        if not location or redirect_count == MAX_REDIRECTS:
                            raise ValueError('image URL exceeded redirect limit')
                        current_url = urljoin(current_url, location)
                        continue
                    response.raise_for_status()
                    content_length = response.headers.get('Content-Length')
                    if content_length and int(content_length) > max_bytes:
                        raise ValueError('image exceeds size limit')
                    data = bytearray()
                    async for chunk in response.content.iter_chunked(64 * 1024):
                        if len(data) + len(chunk) > max_bytes:
                            raise ValueError('image exceeds size limit')
                        data.extend(chunk)
                    return bytes(data), response.headers.get('Content-Type')
        raise ValueError('image URL exceeded redirect limit')
