import asyncio

import pytest

from src.providers import web as web_module
from src.providers.web import (
    MAX_WEB_BYTES,
    MAX_WEB_REDIRECTS,
    MAX_WEB_TEXT_CHARS,
    WEB_TIMEOUT_SECONDS,
    RawWebResponse,
    WebFetchError,
    WebFetcher,
)

PUBLIC_V4 = "8.8.8.8"
PUBLIC_V6 = "2001:4860:4860::8888"


def run(coro):
    return asyncio.run(coro)


def response(body=b"page text", *, status=200, content_type="text/plain; charset=utf-8", headers=None):
    values = {"Content-Type": content_type}
    values.update(headers or {})
    return RawWebResponse(status=status, headers=values, body=body)


async def public_resolver(_host, _port):
    return (PUBLIC_V4,)


def assert_code(fetcher, url, code):
    with pytest.raises(WebFetchError) as error:
        run(fetcher.fetch(url))
    assert error.value.code == code
    assert str(error.value) == code


def test_constants_match_security_limits():
    assert MAX_WEB_BYTES == 2 * 1024 * 1024
    assert WEB_TIMEOUT_SECONDS == 10
    assert MAX_WEB_REDIRECTS == 3


def test_html_fetch_strips_fragment_pins_addresses_and_extracts_visible_text():
    calls = []

    async def fetch_once(url, addresses, max_bytes):
        calls.append((url, addresses, max_bytes))
        return response(b"""
            <html><head><title>  Example   Title </title><style>hidden css</style></head>
            <body><header>hidden header</header><main><h1>Heading</h1>
            <p>First paragraph.</p><nav>hidden nav</nav><ul><li>Point one</li></ul>
            <script>steal secrets</script></main><footer>hidden footer</footer></body></html>
        """, content_type="text/html; charset=utf-8")

    fetcher = WebFetcher(host_resolver=public_resolver, fetch_once=fetch_once)
    document = run(fetcher.fetch("https://example.com/article?q=kept#section"))

    assert document.final_url == "https://example.com/article?q=kept"
    assert document.title == "Example Title"
    assert "Heading" in document.text
    assert "First paragraph." in document.text
    assert "Point one" in document.text
    assert "hidden" not in document.text
    assert "steal secrets" not in document.text
    assert calls == [("https://example.com/article?q=kept", (PUBLIC_V4,), MAX_WEB_BYTES)]


def test_plain_text_honors_declared_charset_and_collapses_whitespace():
    async def fetch_once(_url, _addresses, _max_bytes):
        return response("第一段  内容\n\n 第二段".encode("gb18030"), content_type="text/plain; charset=gb18030")

    document = run(WebFetcher(
        host_resolver=public_resolver, fetch_once=fetch_once,
    ).fetch("http://example.com"))

    assert document.title == ""
    assert document.text == "第一段 内容\n第二段"


@pytest.mark.parametrize("url", [
    "", "file:///etc/passwd", "ftp://example.com/file", "data:text/plain,hi",
    "https://user:pass@example.com/", "https://example.com:bad/", "https://[::1",
])
def test_invalid_urls_are_rejected_before_fetch(url):
    calls = []

    async def fetch_once(*args):
        calls.append(args)
        return response()

    assert_code(WebFetcher(host_resolver=public_resolver, fetch_once=fetch_once), url, "invalid_url")
    assert calls == []


@pytest.mark.parametrize("url", [
    "http://localhost/", "http://api.localhost/", "http://127.0.0.1/",
    "http://10.0.0.1/", "http://169.254.169.254/latest", "http://[::1]/",
    "http://[fe80::1%25eth0]/",
])
def test_local_or_non_global_hosts_are_blocked(url):
    assert_code(WebFetcher(host_resolver=public_resolver, fetch_once=lambda *_: None), url, "blocked_address")


def test_all_resolved_addresses_must_be_global_and_mapped_ipv6_is_normalized():
    fetched = []

    async def mixed_resolver(_host, _port):
        return (PUBLIC_V4, "10.0.0.2")

    async def mapped_resolver(_host, _port):
        return ("::ffff:8.8.8.8", PUBLIC_V6)

    async def fetch_once(_url, addresses, _max_bytes):
        fetched.append(addresses)
        return response()

    assert_code(WebFetcher(host_resolver=mixed_resolver, fetch_once=fetch_once), "https://example.com", "blocked_address")
    document = run(WebFetcher(host_resolver=mapped_resolver, fetch_once=fetch_once).fetch("https://example.com"))

    assert document.text == "page text"
    assert fetched == [(PUBLIC_V4, PUBLIC_V6)]


def test_relative_redirect_is_followed_and_each_host_is_resolved_again():
    resolved = []
    fetched = []

    async def resolver(host, port):
        resolved.append((host, port))
        return (PUBLIC_V4,)

    async def fetch_once(url, addresses, _max_bytes):
        fetched.append((url, addresses))
        if len(fetched) == 1:
            return response(b"", status=302, headers={"Location": "/final#part"})
        return response(b"done")

    document = run(WebFetcher(host_resolver=resolver, fetch_once=fetch_once).fetch(
        "https://example.com/start",
    ))

    assert document.final_url == "https://example.com/final"
    assert resolved == [("example.com", 443), ("example.com", 443)]
    assert [item[0] for item in fetched] == [
        "https://example.com/start", "https://example.com/final",
    ]


def test_redirect_to_private_address_is_blocked_before_second_request():
    calls = []

    async def fetch_once(url, _addresses, _max_bytes):
        calls.append(url)
        return response(b"", status=302, headers={"Location": "http://192.168.1.20/private"})

    fetcher = WebFetcher(host_resolver=public_resolver, fetch_once=fetch_once)
    assert_code(fetcher, "https://example.com/start", "blocked_address")
    assert calls == ["https://example.com/start"]


def test_fourth_redirect_is_rejected():
    calls = []

    async def fetch_once(url, _addresses, _max_bytes):
        calls.append(url)
        return response(b"", status=302, headers={"Location": f"/hop-{len(calls)}"})

    fetcher = WebFetcher(host_resolver=public_resolver, fetch_once=fetch_once)
    assert_code(fetcher, "https://example.com/start", "too_many_redirects")
    assert len(calls) == 4


def test_redirect_without_location_is_rejected():
    async def fetch_once(_url, _addresses, _max_bytes):
        return response(b"", status=302)

    assert_code(WebFetcher(host_resolver=public_resolver, fetch_once=fetch_once), "https://example.com", "invalid_redirect")


def test_total_timeout_is_mapped_to_safe_error():
    async def slow_resolver(_host, _port):
        await asyncio.sleep(0.05)
        return (PUBLIC_V4,)

    fetcher = WebFetcher(timeout=0.001, host_resolver=slow_resolver, fetch_once=lambda *_: None)
    assert_code(fetcher, "https://example.com", "timeout")


@pytest.mark.parametrize("raw_response,code", [
    (response(status=404), "http_error"),
    (response(content_type="application/pdf"), "unsupported_content"),
    (response(body=b"x" * 101), "too_large"),
    (response(body=b"   ", content_type="text/plain"), "empty_content"),
    (response(body=b"<html><script>only hidden</script></html>", content_type="text/html"), "empty_content"),
])
def test_response_failures_have_stable_safe_codes(raw_response, code):
    async def fetch_once(_url, _addresses, _max_bytes):
        return raw_response

    fetcher = WebFetcher(max_bytes=100, host_resolver=public_resolver, fetch_once=fetch_once)
    assert_code(fetcher, "https://example.com/path?secret=value", code)


def test_extracted_text_is_bounded_and_marked_when_truncated():
    async def fetch_once(_url, _addresses, _max_bytes):
        return response(("正文" * 5000).encode(), content_type="text/html")

    document = run(WebFetcher(host_resolver=public_resolver, fetch_once=fetch_once).fetch("https://example.com"))

    assert len(document.text) <= MAX_WEB_TEXT_CHARS
    assert document.text.endswith("[内容已截断]")


def test_default_fetch_once_streams_with_pinned_resolver(monkeypatch):
    captured = {}

    class FakeContent:
        async def iter_chunked(self, size):
            captured["chunk_size"] = size
            yield b"hello "
            yield b"world"

    class FakeResponse:
        status = 200
        headers = {"Content-Type": "text/plain", "Content-Length": "11"}
        content = FakeContent()

        async def __aenter__(self):
            return self

        async def __aexit__(self, *_args):
            return None

    class FakeSession:
        def __init__(self, **kwargs):
            captured["session"] = kwargs

        async def __aenter__(self):
            return self

        async def __aexit__(self, *_args):
            return None

        def get(self, url, *, allow_redirects):
            captured["request"] = (url, allow_redirects)
            return FakeResponse()

    class FakeConnector:
        def __init__(self, **kwargs):
            captured["connector"] = kwargs

    monkeypatch.setattr(web_module.aiohttp, "TCPConnector", FakeConnector)
    monkeypatch.setattr(web_module.aiohttp, "ClientSession", FakeSession)
    fetcher = WebFetcher(host_resolver=public_resolver)

    raw = run(fetcher._default_fetch_once(
        "https://example.com/page", (PUBLIC_V4,), MAX_WEB_BYTES,
    ))

    resolver = captured["connector"]["resolver"]
    assert resolver.addresses == (PUBLIC_V4,)
    assert captured["connector"]["use_dns_cache"] is False
    assert captured["request"] == ("https://example.com/page", False)
    assert captured["chunk_size"] == 64 * 1024
    assert raw.body == b"hello world"


def test_constructor_rejects_invalid_limits():
    for kwargs in (
        {"timeout": 0}, {"timeout": True}, {"timeout": "10"},
        {"max_bytes": 0}, {"max_redirects": -1},
        {"max_bytes": True}, {"max_redirects": True},
    ):
        with pytest.raises(ValueError):
            WebFetcher(**kwargs)


