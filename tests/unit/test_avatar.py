import asyncio
from io import BytesIO
from types import SimpleNamespace

from PIL import Image
import pytest
from yarl import URL

from src.providers.avatar import AvatarFetchError, fetch_qq_avatar


class Response:
    def __init__(self, data=b'', mime='image/png', status=200, location=None):
        self.status = status
        self.headers = {'Content-Type': mime}
        if location:
            self.headers['Location'] = location
        self.url = URL('https://q1.qlogo.cn/g')
        async def chunks(size):
            for start in range(0, len(data), size):
                yield data[start:start+size]
        self.content = SimpleNamespace(iter_chunked=chunks)

    async def __aenter__(self):
        return self

    async def __aexit__(self, *args):
        pass


def session(monkeypatch, responses):
    calls = []
    class Session:
        def __init__(self, *, timeout):
            assert timeout.total == 8
        async def __aenter__(self):
            return self
        async def __aexit__(self, *args):
            pass
        def get(self, url, *, allow_redirects):
            calls.append((url, allow_redirects))
            response = responses.pop(0)
            if isinstance(response, Exception):
                raise response
            return response
    monkeypatch.setattr('src.providers.avatar.aiohttp.ClientSession', Session)
    return calls


def image_bytes(format):
    output = BytesIO()
    Image.new('RGB', (3, 3), 'blue').save(output, format)
    return output.getvalue()


@pytest.mark.parametrize(('format', 'mime'), [('JPEG','image/jpeg'), ('PNG','image/png'), ('WEBP','image/webp')])
def test_valid_avatar_uses_fixed_url_and_verified_image(monkeypatch, format, mime):
    data = image_bytes(format)
    calls = session(monkeypatch, [Response(data, mime)])
    assert asyncio.run(fetch_qq_avatar('20002')) == (data, mime)
    assert calls == [('https://q1.qlogo.cn/g?b=qq&nk=20002&s=640', False)]


@pytest.mark.parametrize('user', ['', 'owner', '１２３', '20002&x=1', None])
def test_non_numeric_user_never_opens_session(monkeypatch, user):
    calls = session(monkeypatch, [])
    with pytest.raises(ValueError):
        asyncio.run(fetch_qq_avatar(user))
    assert calls == []


@pytest.mark.parametrize('response', [Response(b'x', 'text/html'), Response(b'not-an-image'),
                                     Response(status=503), RuntimeError('private-fault-marker')])
def test_fetch_failure_has_stable_type_and_no_content(monkeypatch, response):
    session(monkeypatch, [response])
    with pytest.raises(AvatarFetchError) as error:
        asyncio.run(fetch_qq_avatar('20002'))
    assert 'private-fault-marker' not in str(error.value)
    assert '20002' not in str(error.value)


def test_avatar_byte_limit(monkeypatch):
    session(monkeypatch, [Response(image_bytes('PNG'))])
    with pytest.raises(AvatarFetchError, match='avatar_too_large'):
        asyncio.run(fetch_qq_avatar('20002', max_bytes=5))


def test_two_redirects_allowed_third_rejected(monkeypatch):
    data = image_bytes('PNG')
    calls = session(monkeypatch, [Response(status=302, location='/one'),
                                  Response(status=302, location='/two'), Response(data)])
    assert asyncio.run(fetch_qq_avatar('20002')) == (data, 'image/png')
    assert len(calls) == 3
    calls = session(monkeypatch, [Response(status=302, location='/one') for _ in range(3)])
    with pytest.raises(AvatarFetchError, match='avatar_redirect_limit'):
        asyncio.run(fetch_qq_avatar('20002'))
    assert len(calls) == 3


@pytest.mark.parametrize('location', [
    'http://q1.qlogo.cn/avatar.png',
    'https://other.example/avatar.png',
    'https://q1.qlogo.cn.other.example/avatar.png',
    'https://127.0.0.1/avatar.png',
    'https://[::1]/avatar.png',
    '//localhost/avatar.png',
    'https://q1.qlogo.cn@localhost/avatar.png',
    'https://unexpected@q1.qlogo.cn/avatar.png',
    'https://q1.qlogo.cn:8443/avatar.png',
])
def test_redirect_rejects_unsafe_target_before_request(monkeypatch, location):
    calls = session(monkeypatch, [Response(status=302, location=location)])
    with pytest.raises(AvatarFetchError, match='^avatar_invalid_url$'):
        asyncio.run(fetch_qq_avatar('20002'))
    assert len(calls) == 1


@pytest.mark.parametrize('location', [
    'https://q.qlogo.cn/avatar.png', '//q1.qlogo.cn/avatar.png',
])
def test_redirect_accepts_only_allowed_https_hosts(monkeypatch, location):
    data = image_bytes('PNG')
    calls = session(monkeypatch, [Response(status=302, location=location), Response(data)])
    assert asyncio.run(fetch_qq_avatar('20002')) == (data, 'image/png')
    assert calls[1] == (location if location.startswith('https:') else 'https:' + location, False)


def test_every_redirect_target_is_checked(monkeypatch):
    calls = session(monkeypatch, [Response(status=302, location='https://q.qlogo.cn/one'),
                                  Response(status=302, location='https://127.0.0.1/two')])
    with pytest.raises(AvatarFetchError, match='^avatar_invalid_url$'):
        asyncio.run(fetch_qq_avatar('20002'))
    assert len(calls) == 2
