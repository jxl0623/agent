"""Safe, size-bounded web document fetching."""

from __future__ import annotations

import asyncio
import codecs
import ipaddress
import re
import socket
from collections.abc import Awaitable, Callable, Mapping
from dataclasses import dataclass
from html.parser import HTMLParser
from urllib.parse import urljoin, urlsplit, urlunsplit

import aiohttp


MAX_WEB_BYTES = 2 * 1024 * 1024
WEB_TIMEOUT_SECONDS = 10
MAX_WEB_REDIRECTS = 3
MAX_WEB_TEXT_CHARS = 8000
_ALLOWED_CONTENT_TYPES = frozenset({
    "text/html",
    "application/xhtml+xml",
    "text/plain",
})
_SKIP_TAGS = frozenset({
    "script",
    "style",
    "noscript",
    "nav",
    "header",
    "footer",
    "aside",
    "form",
    "svg",
})
_BLOCK_TAGS = frozenset({
    "article",
    "blockquote",
    "br",
    "dd",
    "div",
    "dl",
    "dt",
    "h1",
    "h2",
    "h3",
    "h4",
    "h5",
    "h6",
    "li",
    "main",
    "ol",
    "p",
    "pre",
    "section",
    "table",
    "td",
    "th",
    "tr",
    "ul",
})
_TRUNCATION_MARKER = "\n[内容已截断]"

HostResolver = Callable[[str, int], Awaitable[tuple[str, ...]]]
FetchOnce = Callable[[str, tuple[str, ...], int], Awaitable["RawWebResponse"]]


@dataclass(frozen=True)
class WebDocument:
    final_url: str
    title: str
    text: str


@dataclass(frozen=True)
class RawWebResponse:
    status: int
    headers: Mapping[str, str]
    body: bytes


class WebFetchError(RuntimeError):
    """A safe web fetch failure identified only by a stable code."""

    def __init__(self, code: str):
        self.code = code
        super().__init__(code)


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
                "hostname": host,
                "host": value,
                "port": port,
                "family": address_family,
                "proto": 0,
                "flags": 0,
            })
        return records

    async def close(self):
        return None


class _DocumentParser(HTMLParser):
    def __init__(self):
        super().__init__(convert_charrefs=True)
        self._skip_depth = 0
        self._title_depth = 0
        self.title_parts: list[str] = []
        self.text_parts: list[str] = []

    def handle_starttag(self, tag: str, attrs) -> None:
        tag = tag.lower()
        if self._skip_depth:
            if tag in _SKIP_TAGS:
                self._skip_depth += 1
            return
        if tag in _SKIP_TAGS:
            self._skip_depth = 1
            return
        if tag == "title":
            self._title_depth += 1
            return
        if tag in _BLOCK_TAGS:
            self.text_parts.append("\n")

    def handle_startendtag(self, tag: str, attrs) -> None:
        if not self._skip_depth and tag.lower() in _BLOCK_TAGS:
            self.text_parts.append("\n")

    def handle_endtag(self, tag: str) -> None:
        tag = tag.lower()
        if self._skip_depth:
            if tag in _SKIP_TAGS:
                self._skip_depth -= 1
            return
        if tag == "title" and self._title_depth:
            self._title_depth -= 1
            return
        if tag in _BLOCK_TAGS:
            self.text_parts.append("\n")

    def handle_data(self, data: str) -> None:
        if self._skip_depth:
            return
        if self._title_depth:
            self.title_parts.append(data)
        else:
            self.text_parts.append(data)


async def _resolve_host(host: str, port: int) -> tuple[str, ...]:
    loop = asyncio.get_running_loop()
    records = await loop.getaddrinfo(host, port, type=socket.SOCK_STREAM)
    return tuple(dict.fromkeys(record[4][0] for record in records))


def _header(headers: Mapping[str, str], name: str) -> str | None:
    target = name.casefold()
    for key, value in headers.items():
        if str(key).casefold() == target:
            return str(value)
    return None


def _content_type(headers: Mapping[str, str]) -> str:
    value = _header(headers, "content-type") or ""
    return value.split(";", 1)[0].strip().lower()


def _collapse_whitespace(value: str) -> str:
    lines = [" ".join(line.split()) for line in value.splitlines()]
    return "\n".join(line for line in lines if line).strip()


def _truncate(value: str, limit: int = MAX_WEB_TEXT_CHARS) -> str:
    if len(value) <= limit:
        return value
    prefix = value[:limit - len(_TRUNCATION_MARKER)].rstrip()
    return prefix + _TRUNCATION_MARKER


def _decode_body(body: bytes, content_type: str) -> str:
    charset = "utf-8"
    match = re.search(r"charset\s*=\s*[\"']?([^;\s\"']+)", content_type, re.I)
    if match:
        candidate = match.group(1)
        try:
            codecs.lookup(candidate)
            charset = candidate
        except LookupError:
            pass
    return body.decode(charset, errors="replace")


def _extract_document(body: bytes, content_type: str) -> tuple[str, str]:
    decoded = _decode_body(body, content_type)
    if content_type.split(";", 1)[0].strip().lower() == "text/plain":
        return "", _truncate(_collapse_whitespace(decoded))

    parser = _DocumentParser()
    try:
        parser.feed(decoded)
        parser.close()
    except Exception:
        raise WebFetchError("invalid_content") from None
    title = _truncate(_collapse_whitespace(" ".join(parser.title_parts)), 500)
    text = _truncate(_collapse_whitespace("".join(parser.text_parts)))
    return title, text


class WebFetcher:
    def __init__(
        self,
        *,
        timeout: float = WEB_TIMEOUT_SECONDS,
        max_bytes: int = MAX_WEB_BYTES,
        max_redirects: int = MAX_WEB_REDIRECTS,
        host_resolver: HostResolver | None = None,
        fetch_once: FetchOnce | None = None,
    ):
        if (
            isinstance(timeout, bool)
            or not isinstance(timeout, (int, float))
            or timeout <= 0
            or type(max_bytes) is not int
            or max_bytes <= 0
        ):
            raise ValueError("invalid web fetch limits")
        if type(max_redirects) is not int or max_redirects < 0:
            raise ValueError("invalid web fetch limits")
        self.timeout = timeout
        self.max_bytes = max_bytes
        self.max_redirects = max_redirects
        self.host_resolver = host_resolver or _resolve_host
        self.fetch_once = fetch_once or self._default_fetch_once

    async def fetch(self, url: str) -> WebDocument:
        try:
            return await asyncio.wait_for(self._fetch(url), timeout=self.timeout)
        except WebFetchError:
            raise
        except TimeoutError:
            raise WebFetchError("timeout") from None

    async def _fetch(self, url: str) -> WebDocument:
        current_url = url
        for redirect_count in range(self.max_redirects + 1):
            current_url, addresses = await self._validated_target(current_url)
            try:
                response = await self.fetch_once(current_url, addresses, self.max_bytes)
            except WebFetchError:
                raise
            except (aiohttp.ClientError, OSError, UnicodeError, ValueError):
                raise WebFetchError("network_error") from None

            if 300 <= response.status < 400:
                location = _header(response.headers, "location")
                if not location:
                    raise WebFetchError("invalid_redirect")
                if redirect_count == self.max_redirects:
                    raise WebFetchError("too_many_redirects")
                current_url = urljoin(current_url, location.strip())
                continue
            if not 200 <= response.status < 300:
                raise WebFetchError("http_error")
            if len(response.body) > self.max_bytes:
                raise WebFetchError("too_large")
            if _content_type(response.headers) not in _ALLOWED_CONTENT_TYPES:
                raise WebFetchError("unsupported_content")

            raw_content_type = _header(response.headers, "content-type") or ""
            title, text = _extract_document(response.body, raw_content_type)
            if not text:
                raise WebFetchError("empty_content")
            return WebDocument(final_url=current_url, title=title, text=text)
        raise WebFetchError("too_many_redirects")

    async def _validated_target(self, url: str) -> tuple[str, tuple[str, ...]]:
        if not isinstance(url, str):
            raise WebFetchError("invalid_url")
        candidate = url.strip()
        if not candidate or any(ord(char) < 32 for char in candidate):
            raise WebFetchError("invalid_url")
        try:
            parsed = urlsplit(candidate)
        except ValueError:
            raise WebFetchError("invalid_url") from None
        scheme = parsed.scheme.lower()
        if scheme not in {"http", "https"} or not parsed.netloc or not parsed.hostname:
            raise WebFetchError("invalid_url")
        if parsed.username is not None or parsed.password is not None:
            raise WebFetchError("invalid_url")
        try:
            port = parsed.port or (443 if scheme == "https" else 80)
        except ValueError:
            raise WebFetchError("invalid_url") from None

        raw_host = parsed.hostname
        host = raw_host.rstrip(".").lower()
        if not host or host == "localhost" or host.endswith(".localhost") or "%" in raw_host:
            raise WebFetchError("blocked_address")
        try:
            literal = ipaddress.ip_address(host)
        except ValueError:
            try:
                resolver_host = host.encode("idna").decode("ascii")
                candidates = await self.host_resolver(resolver_host, port)
            except WebFetchError:
                raise
            except (OSError, UnicodeError, ValueError):
                raise WebFetchError("dns_error") from None
        else:
            candidates = (str(literal),)

        if not candidates:
            raise WebFetchError("dns_error")
        addresses: list[str] = []
        for candidate_address in candidates:
            try:
                address = ipaddress.ip_address(candidate_address)
            except ValueError:
                raise WebFetchError("dns_error") from None
            if isinstance(address, ipaddress.IPv6Address) and address.ipv4_mapped:
                address = address.ipv4_mapped
            if not address.is_global:
                raise WebFetchError("blocked_address")
            addresses.append(str(address))

        normalized = urlunsplit((scheme, parsed.netloc, parsed.path or "/", parsed.query, ""))
        return normalized, tuple(dict.fromkeys(addresses))

    async def _default_fetch_once(
        self, url: str, addresses: tuple[str, ...], max_bytes: int,
    ) -> RawWebResponse:
        connector = aiohttp.TCPConnector(
            resolver=_PinnedResolver(addresses),
            use_dns_cache=False,
        )
        timeout = aiohttp.ClientTimeout(total=None)
        async with aiohttp.ClientSession(
            timeout=timeout,
            connector=connector,
            headers={"User-Agent": "ai-agent-web-summary/1.0"},
        ) as session:
            async with session.get(url, allow_redirects=False) as response:
                headers = {str(key): str(value) for key, value in response.headers.items()}
                if not 200 <= response.status < 300:
                    return RawWebResponse(response.status, headers, b"")
                if _content_type(headers) not in _ALLOWED_CONTENT_TYPES:
                    raise WebFetchError("unsupported_content")
                content_length = _header(headers, "content-length")
                if content_length:
                    try:
                        if int(content_length) > max_bytes:
                            raise WebFetchError("too_large")
                    except ValueError:
                        pass
                body = bytearray()
                async for chunk in response.content.iter_chunked(64 * 1024):
                    if len(body) + len(chunk) > max_bytes:
                        raise WebFetchError("too_large")
                    body.extend(chunk)
                return RawWebResponse(response.status, headers, bytes(body))
